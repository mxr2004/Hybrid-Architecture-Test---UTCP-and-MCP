"""Repeatable, read-only live comparison of MCP, UTCP and Hybrid on GitHub.

No LLM is called and no issue is written. This measures this implementation,
not universal protocol performance. Fresh adapters are constructed per trial.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
import hashlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

from live_orchestrator import LiveOrchestrator

VARIANTS = ('mcp', 'utcp', 'hybrid')
ROOT = Path(__file__).resolve().parent


def source_metadata():
    try:
        revision = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=3, check=True).stdout.strip()
        dirty = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain', '--', '.'], capture_output=True, text=True, timeout=3, check=True).stdout != ''
    except (OSError, subprocess.SubprocessError):
        revision, dirty = None, None
    try:
        requirements_hash = hashlib.sha256((ROOT / 'requirements.txt').read_bytes()).hexdigest()
    except OSError:
        requirements_hash = None
    hashes = {}
    for name in ('live_github.py', 'live_github_mcp.py', 'live_orchestrator.py', 'live_evaluate.py'):
        try:
            hashes[name] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
        except OSError:
            hashes[name] = None
    return {'git_revision': revision, 'project_dirty': dirty, 'requirements_sha256': requirements_hash,
            'source_sha256': hashes}


def package_version(name):
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def percentile(values, p):
    """Linear interpolation between ordered samples."""
    values = sorted(values)
    if not values:
        return None
    pos = (len(values) - 1) * p
    lower = int(pos)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (pos - lower)


async def evaluate(repetitions: int, *, seed: int = 42, factory=None):
    if type(repetitions) is not int or not 1 <= repetitions <= 20:
        raise ValueError('repetitions must be 1..20')
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if not repo or not os.environ.get('GITHUB_TOKEN'):
        raise ValueError('GITHUB_REPOSITORY and GITHUB_TOKEN required')
    if factory is None:
        from live_github import make_executors
        factory = make_executors
    rng = random.Random(seed)
    trials = []
    for repetition in range(repetitions):
        order = list(VARIANTS)
        rng.shuffle(order)
        for variant in order:
            executors = factory(variant)
            orch = LiveOrchestrator(executors, variant)
            start = time.perf_counter_ns()
            try:
                await orch.discover()
                result = await orch.invoke('github_get_repo', {})
                duration = (time.perf_counter_ns() - start) / 1e6
                value = result.get('result')
                semantic_ok = (result.get('status') == 'ok' and isinstance(value, dict)
                               and str(value.get('full_name', '')).lower() == repo.lower())
                events = list(orch.events)
                discovery = [x for x in events if x['event'] == 'discovery']
                invokes = [x for x in events if x['event'] == 'invoke']
                expected_path = 'utcp' if variant == 'hybrid' else variant
                trials.append({'repetition': repetition + 1, 'variant': variant,
                               'status': result['status'], 'error': result.get('error'),
                               'path': result.get('path'), 'expected_path': expected_path,
                               'path_expected': result.get('path') == expected_path, 'semantic_ok': semantic_ok,
                               'total_ms': duration, 'discovery': discovery,
                               'invoke_ms': invokes[-1]['duration_ms'] if invokes else None})
            finally:
                await orch.close()
    summary = {}
    for variant in VARIANTS:
        subset = [t for t in trials if t['variant'] == variant]
        successes = [t for t in subset if t['semantic_ok']]
        invocations = [t['invoke_ms'] for t in successes if t['invoke_ms'] is not None]
        summary[variant] = {'trials': len(subset), 'semantic_successes': len(successes),
                            'success_rate': len(successes) / len(subset),
                            'expected_path_count': sum(t['path_expected'] for t in subset),
                            'invoke_ms': {'median': statistics.median(invocations) if invocations else None,
                                          'p95': percentile(invocations, .95), 'samples': len(invocations)}}
    return {
        'schema_version': 1, 'timestamp_utc': datetime.now(timezone.utc).isoformat(),
        'method': {'operation': 'github_get_repo', 'mode': 'read-only', 'repetitions_per_variant': repetitions,
                   'order': 'seeded shuffle within each repetition', 'seed': seed,
                   'oracle': 'full_name matches configured repository (case-insensitive)',
                   'connection_lifecycle': 'fresh executors per trial; implementation-dependent protocol startup',
                   'latency': 'monotonic clock, discovery and invocation separately; total includes discovery',
                   'excludes': ['LLM', 'write workflows', 'load tests', 'security certification'],
                   'interpretation': 'p95 uses linear interpolation; small samples do not support reliable tail estimates; failures excluded from latency but included in success rate'}, 
        'environment': {'python': platform.python_version(), 'platform': platform.platform(),
                        'mcp': package_version('mcp'), 'utcp': package_version('utcp'),
                        'utcp-http': package_version('utcp-http'), 'httpx': package_version('httpx'),
                        'repository': repo, 'github_api_version': '2022-11-28',
                        'source': source_metadata()}, 
        'summary': summary, 'trials': trials,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repetitions', type=int, default=3, help='1–20 pro Variante, nur lesend')
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--output', type=Path, help='Neuen JSON-Bericht erstellen (überschreibt keine Datei)')
    args = parser.parse_args()
    try:
        report = asyncio.run(evaluate(args.repetitions, seed=args.seed))
        text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
        if args.output:
            with args.output.open('x', encoding='utf-8') as f:
                f.write(text)
            print(f'Bericht gespeichert: {args.output}')
        else:
            print(text, end='')
    except (ValueError, OSError) as exc:
        print(f'Evaluation fehlgeschlagen: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
