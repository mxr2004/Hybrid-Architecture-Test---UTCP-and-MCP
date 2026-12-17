"""Multi-step scenario benchmark for MCP-only, UTCP-only and Hybrid on GitHub.

Extends the single-call benchmark in live_evaluate.py with a 12-tool registry,
multi-step workflows, expected error cases, a write workflow and simulated
single-path outages. No LLM is called. It measures this implementation, not
protocol performance in general.

Design rules (to keep the comparison honest):
* All three variants run the identical steps, in the identical order of
  arguments, against the identical repository state (one reference issue).
* Both protocol paths call the same request function; only the transport differs.
* The hypotheses are written down here, before any run, and are not adjusted
  afterwards. A result that contradicts them is reported as is.
* Failures count in success rates and are excluded only from timing statistics.
* Write steps run only with explicit permission, are never retried and are
  never cleaned up automatically; created issue numbers are listed in the report.
"""
from __future__ import annotations

from datetime import datetime, timezone
import os
import platform
import random
import statistics
import time
from collections import Counter

from live_evaluate import VARIANTS, package_version, percentile, source_metadata
from live_orchestrator import LiveOrchestrator, POLICIES

MAX_REPETITIONS = 10
MAX_WRITE_REPETITIONS = 5

HYPOTHESES = [
    'H1: Bei lesenden Schritten ist der Aufruf über UTCP schneller als über MCP, weil der MCP-Adapter pro Aufruf einen neuen Serverprozess startet.',
    'H2: Je mehr Schritte ein Ablauf hat, desto größer wird der absolute Abstand zwischen MCP-only und UTCP-only (ein Prozessstart je Schritt).',
    'H3: Hybrid ist im Lese-Ablauf nicht schneller als UTCP-only, weil zusätzlich die MCP-Discovery ausgeführt wird. Erwartet wird eine höhere Gesamtzeit als bei UTCP-only.',
    'H4: Bei Schreibschritten nutzt Hybrid MCP; deren Aufrufzeit entspricht etwa MCP-only.',
    'H5: Bei simuliertem Ausfall genau eines Pfades schließt Hybrid die lesenden Schritte ab, die Variante ohne Ausweichpfad nicht. Das folgt aus dem Entwurf (Ausweichen vor dem Aufruf) und zeigt Verhalten, nicht gemessene Ausfallsicherheit.',
]


class ScenarioError(Exception):
    """Fixed, safe category (no remote data)."""


class _Down:
    """Simulated unavailable protocol path."""
    async def get_tools(self):
        raise ConnectionError('simulated outage')

    async def call(self, name, arguments):
        raise ConnectionError('simulated outage')

    async def close(self):
        pass


def _is_dict(v):
    return isinstance(v, dict)


def _issue_ref(local, ctx):
    return {'number': ctx['reference_issue']}


def _read_chain():
    items = lambda v: _is_dict(v) and isinstance(v.get('items'), list)
    return [
        {'tool': 'github_get_repo', 'args': {}, 'check': lambda v, l, c: _is_dict(v) and str(v.get('full_name', '')).lower() == c['repo'].lower()},
        {'tool': 'github_list_issues', 'args': {'state': 'all', 'limit': 10}, 'check': lambda v, l, c: items(v)},
        {'tool': 'github_get_issue', 'args': _issue_ref, 'check': lambda v, l, c: _is_dict(v) and v.get('number') == c['reference_issue']},
        {'tool': 'github_get_issue_comments', 'args': _issue_ref, 'check': lambda v, l, c: items(v)},
        {'tool': 'github_list_branches', 'args': {}, 'check': lambda v, l, c: items(v)},
        {'tool': 'github_list_commits', 'args': {'limit': 5}, 'check': lambda v, l, c: items(v)},
        {'tool': 'github_get_readme', 'args': {}, 'check': lambda v, l, c: _is_dict(v) and isinstance(v.get('name'), str)},
        {'tool': 'github_list_labels', 'args': {}, 'check': lambda v, l, c: items(v)},
        {'tool': 'github_list_pulls', 'args': {'state': 'all'}, 'check': lambda v, l, c: items(v)},
    ]


def _outage_steps():
    return _read_chain()[:3]


def _errors():
    return [
        {'tool': 'github_get_issue', 'args': {'number': 2147483647}, 'expect': 'not_found'},
        {'tool': 'github_get_issue', 'args': {'number': 0}, 'expect': 'invalid_parameters'},
        {'tool': 'github_add_comment', 'args': lambda l, c: {'number': c['reference_issue'], 'body': 'nicht freigegeben'},
         'expect': 'not_authorized', 'approved': False},
    ]


def _write_flow(token):
    def number(local, ctx):
        return {'number': local['issue']}
    def store(v, l, c):
        if _is_dict(v) and isinstance(v.get('number'), int):
            l['issue'] = v['number']
            return True
        return False
    return [
        {'tool': 'github_create_issue',
         'args': lambda l, c: {'title': f'Benchmark {token}', 'body': 'Automatisch vom Benchmark erzeugt und direkt wieder geschlossen.'},
         'check': store, 'created': True},
        {'tool': 'github_add_comment', 'args': lambda l, c: {'number': l['issue'], 'body': 'Benchmark-Kommentar'},
         'check': lambda v, l, c: _is_dict(v) and isinstance(v.get('id'), int)},
        {'tool': 'github_close_issue', 'args': number, 'check': lambda v, l, c: _is_dict(v) and v.get('state') == 'closed'},
        {'tool': 'github_get_issue', 'args': number, 'check': lambda v, l, c: _is_dict(v) and v.get('state') == 'closed'},
    ]


SCENARIOS = {
    'read_chain': {'label': '9-stufiger Lese-Ablauf (9 Tools)', 'down': None, 'writes': False, 'steps': _read_chain},
    'errors': {'label': 'Erwartete Fehlerfälle', 'down': None, 'writes': False, 'steps': _errors},
    'outage_utcp': {'label': '3 Lese-Schritte, UTCP-Pfad ausgefallen (simuliert)', 'down': 'utcp', 'writes': False, 'steps': _outage_steps},
    'outage_mcp': {'label': '3 Lese-Schritte, MCP-Pfad ausgefallen (simuliert)', 'down': 'mcp', 'writes': False, 'steps': _outage_steps},
    'write_flow': {'label': 'Schreib-Ablauf: Issue anlegen, kommentieren, schließen, prüfen', 'down': None, 'writes': True, 'steps': None},
}


async def _run_once(scenario_id, variant, factory, ctx, steps, allow_writes):
    spec = SCENARIOS[scenario_id]
    executors = factory(variant)
    if spec['down'] in executors:
        executors[spec['down']] = _Down()
    orch = LiveOrchestrator(executors, variant, extended=True)
    local, step_rows, created, aborted = {}, [], None, None
    started = time.perf_counter_ns()
    try:
        await orch.discover()
        for index, step in enumerate(steps):
            args = step['args'](local, ctx) if callable(step['args']) else dict(step['args'])
            is_write = POLICIES[step['tool']]['write']
            approved = step.get('approved', allow_writes and is_write)
            result = await orch.invoke(step['tool'], args, approved=approved)
            event = next((e for e in reversed(orch.events) if e['event'] == 'invoke'), {})
            expect = step.get('expect', 'ok')
            if expect == 'ok':
                matched = result.get('status') == 'ok'
                semantic = matched and (bool(step['check'](result.get('result'), local, ctx)) if 'check' in step else True)
            else:
                matched = result.get('status') == 'error' and result.get('error') == expect
                semantic = matched
            if step.get('created') and semantic:
                created = local.get('issue')
            step_rows.append({'step': index + 1, 'tool': step['tool'], 'path': result.get('path'), 'expected': expect,
                              'status': result.get('status'), 'error': result.get('error'), 'matched': matched,
                              'semantic_ok': semantic, 'invoke_ms': event.get('duration_ms')})
            if not semantic:
                aborted = index + 1  # never continue or retry after an unexpected result
                break
        total = (time.perf_counter_ns() - started) / 1e6
        discovery = [e for e in orch.events if e['event'] == 'discovery']
        return {'scenario': scenario_id, 'variant': variant, 'steps': step_rows, 'steps_planned': len(steps),
                'ok': aborted is None and len(step_rows) == len(steps), 'aborted_at_step': aborted,
                'total_ms': total, 'discovery_ms': sum(e['duration_ms'] for e in discovery),
                'discovery': [{'path': e['path'], 'ok': e['ok'], 'duration_ms': e['duration_ms']} for e in discovery],
                'invoke_ms_sum': sum(r['invoke_ms'] or 0 for r in step_rows), 'created_issue': created}
    finally:
        await orch.close()


def _source():
    import hashlib
    from pathlib import Path
    info = source_metadata()
    try:
        info['source_sha256']['live_scenarios.py'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    except OSError:
        info['source_sha256']['live_scenarios.py'] = None
    return info


def _stats(values):
    return {'median': statistics.median(values) if values else None, 'p95': percentile(values, .95), 'samples': len(values)}


def _summarize(trials):
    summary = {}
    for scenario_id in SCENARIOS:
        for variant in VARIANTS:
            subset = [t for t in trials if t['scenario'] == scenario_id and t['variant'] == variant]
            if not subset:
                continue
            good = [t for t in subset if t['ok']]
            rows = [r for t in subset for r in t['steps']]
            summary.setdefault(scenario_id, {})[variant] = {
                'runs': len(subset), 'runs_ok': len(good), 'success_rate': len(good) / len(subset),
                'steps_executed': len(rows), 'steps_ok': sum(r['semantic_ok'] for r in rows),
                'errors': dict(Counter(r['error'] for r in rows if r['error'])),
                'paths': dict(Counter(r['path'] or 'kein Pfad' for r in rows)),
                'total_ms': _stats([t['total_ms'] for t in good]),
                'discovery_ms': _stats([t['discovery_ms'] for t in good]),
                'invoke_ms_sum': _stats([t['invoke_ms_sum'] for t in good])}
    return summary


async def evaluate_scenarios(repetitions: int, *, write_repetitions: int = 0, allow_writes: bool = False,
                             seed: int = 42, factory=None, reference_issue=None):
    if type(repetitions) is not int or not 1 <= repetitions <= MAX_REPETITIONS:
        raise ValueError(f'repetitions must be 1..{MAX_REPETITIONS}')
    if type(write_repetitions) is not int or not 0 <= write_repetitions <= MAX_WRITE_REPETITIONS:
        raise ValueError(f'write_repetitions must be 0..{MAX_WRITE_REPETITIONS}')
    if write_repetitions and allow_writes is not True:
        raise ValueError('writes require explicit permission')
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if not repo or not os.environ.get('GITHUB_TOKEN'):
        raise ValueError('GITHUB_REPOSITORY and GITHUB_TOKEN required')
    if factory is None:
        from live_github import make_executors
        factory = make_executors
    if reference_issue is None:
        # Unmeasured precondition: one fixed issue for every variant, outside of any protocol path.
        from live_github import _request
        try:
            found = (await _request('github_list_issues', {'state': 'all', 'limit': 1}))['items']
        except Exception:
            raise ScenarioError('precondition_failed') from None
        if not found or not isinstance(found[0].get('number'), int):
            raise ScenarioError('no_reference_issue')
        reference_issue = found[0]['number']
    ctx = {'repo': repo, 'reference_issue': reference_issue}
    rng = random.Random(seed)
    trials = []
    read_ids = [s for s, v in SCENARIOS.items() if not v['writes']]
    for repetition in range(repetitions):
        pairs = [(s, v) for s in read_ids for v in VARIANTS]
        rng.shuffle(pairs)
        for scenario_id, variant in pairs:
            trial = await _run_once(scenario_id, variant, factory, ctx, SCENARIOS[scenario_id]['steps'](), False)
            trials.append({'repetition': repetition + 1, **trial})
    token_base = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    for repetition in range(write_repetitions):
        order = list(VARIANTS)
        rng.shuffle(order)
        for variant in order:
            steps = _write_flow(f'{token_base} {variant} #{repetition + 1}')
            trial = await _run_once('write_flow', variant, factory, ctx, steps, True)
            trials.append({'repetition': repetition + 1, **trial})
    return {
        'schema_version': 2, 'kind': 'scenario-benchmark', 'timestamp_utc': datetime.now(timezone.utc).isoformat(),
        'method': {'repetitions_per_variant': repetitions, 'write_repetitions_per_variant': write_repetitions,
                   'writes_allowed': allow_writes, 'seed': seed,
                   'order': 'seeded shuffle of (scenario, variant) per repetition; write workflows afterwards',
                   'registry': {'tool_count': len(POLICIES), 'tools': sorted(POLICIES)},
                   'preconditions': {'reference_issue': reference_issue, 'note': 'identical for all variants; determined once, outside any protocol path and not timed'},
                   'scenarios': {k: v['label'] for k, v in SCENARIOS.items()},
                   'hypotheses_written_before_run': HYPOTHESES,
                   'oracle': 'Schritt zählt, wenn Status und erwartete Fehlerkategorie passen und das Ergebnis inhaltlich plausibel ist (z. B. Repo-Name, Issue-Nummer, Status closed).',
                   'timing': 'monotonic clock; total_ms contains discovery and all steps; timing statistics use fully successful runs only; failures count in success rate',
                   'lifecycle': 'fresh executors per run; one discovery per run; MCP starts a new stdio process per discovery and per call',
                   'failure_policy': 'abort the run at the first unexpected step; no retry, no protocol switch after a started call, no automatic cleanup of created issues',
                   'simulated': 'Pfadausfälle sind simuliert (Executor wirft Fehler); sie messen Entwurfsverhalten, keine reale Ausfallsicherheit',
                   'excludes': ['LLM', 'load tests', 'parallel calls', 'security certification'],
                   'interpretation': 'Kleine Stichproben erlauben keine belastbaren p95-Werte; Zeiten enthalten Prozessstart und Netzwerk dieser Implementierung'},
        'environment': {'python': platform.python_version(), 'platform': platform.platform(),
                        'mcp': package_version('mcp'), 'utcp': package_version('utcp'),
                        'utcp-http': package_version('utcp-http'), 'httpx': package_version('httpx'),
                        'repository': repo, 'github_api_version': '2022-11-28', 'source': _source()},
        'summary': _summarize(trials), 'trials': trials,
        'created_issues': sorted({t['created_issue'] for t in trials if t.get('created_issue')}),
    }
