import asyncio
import pytest

import live_scenarios as sc
from live_activity import FEED


class Fake:
    """Executor with fixed latency per call, mimicking a protocol path (no network)."""
    def __init__(self, delay=0.0, fail_on=None):
        self.delay, self.fail_on, self.calls = delay, fail_on, []

    async def get_tools(self):
        from live_orchestrator import POLICIES
        await asyncio.sleep(self.delay)
        return [{'name': n} for n in POLICIES]

    async def call(self, name, args):
        self.calls.append(name)
        await asyncio.sleep(self.delay)
        if name == self.fail_on:
            return {'status': 'error', 'error': 'timeout'}
        data = {
            'github_get_repo': {'full_name': 'Owner/Repo'},
            'github_get_issue': {'number': args.get('number'), 'state': 'closed'},
            'github_create_issue': {'number': 99},
            'github_add_comment': {'id': 5},
            'github_close_issue': {'number': args.get('number'), 'state': 'closed'},
            'github_get_readme': {'name': 'README.md', 'size': 3},
        }.get(name, {'count': 0, 'items': []})
        if name == 'github_get_issue' and args.get('number') == 2147483647:
            return {'status': 'error', 'error': 'not_found'}
        return {'status': 'ok', 'result': data}

    async def close(self):
        pass


def factory_with(mcp=None, utcp=None):
    def make(variant):
        m, u = mcp or Fake(), utcp or Fake()
        return {**({'mcp': m} if variant in ('mcp', 'hybrid') else {}), **({'utcp': u} if variant in ('utcp', 'hybrid') else {})}
    return make


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY', 'owner/repo')
    monkeypatch.setenv('GITHUB_TOKEN', 'x')
    FEED.begin_run('test')


def summary(report, scenario, variant):
    return report['summary'][scenario][variant]


@pytest.mark.asyncio
async def test_read_chain_and_errors_are_identical_across_variants():
    report = await sc.evaluate_scenarios(2, factory=factory_with(), reference_issue=7)
    assert report['method']['registry']['tool_count'] == 12
    assert report['method']['hypotheses_written_before_run']
    for variant in sc.VARIANTS:
        chain = summary(report, 'read_chain', variant)
        assert (chain['runs'], chain['runs_ok'], chain['steps_executed']) == (2, 2, 18)
        errs = summary(report, 'errors', variant)
        assert errs['runs_ok'] == 2 and errs['errors'] == {'not_found': 2, 'invalid_parameters': 2, 'not_authorized': 2}
    assert set(summary(report, 'read_chain', 'hybrid')['paths']) == {'utcp'}
    assert set(summary(report, 'read_chain', 'mcp')['paths']) == {'mcp'}
    assert not report['created_issues']


@pytest.mark.asyncio
async def test_outage_hybrid_falls_back_only_variant_without_alternative_fails():
    report = await sc.evaluate_scenarios(1, factory=factory_with(), reference_issue=7)
    # UTCP down: utcp-only cannot run, hybrid succeeds via MCP, mcp-only unaffected
    assert summary(report, 'outage_utcp', 'utcp')['runs_ok'] == 0
    assert summary(report, 'outage_utcp', 'utcp')['errors'] == {'path_unavailable': 1}
    assert summary(report, 'outage_utcp', 'hybrid')['runs_ok'] == 1
    assert set(summary(report, 'outage_utcp', 'hybrid')['paths']) == {'mcp'}
    assert summary(report, 'outage_utcp', 'mcp')['runs_ok'] == 1
    # MCP down
    assert summary(report, 'outage_mcp', 'mcp')['runs_ok'] == 0
    assert summary(report, 'outage_mcp', 'hybrid')['runs_ok'] == 1
    assert 'simuliert' in report['method']['simulated']


@pytest.mark.asyncio
async def test_writes_need_explicit_permission_and_are_never_retried():
    with pytest.raises(ValueError):
        await sc.evaluate_scenarios(1, write_repetitions=1, allow_writes=False, factory=factory_with(), reference_issue=7)
    mcp = Fake(fail_on='github_add_comment')
    report = await sc.evaluate_scenarios(1, write_repetitions=1, allow_writes=True, factory=factory_with(mcp=mcp), reference_issue=7)
    flow = summary(report, 'write_flow', 'mcp')
    assert flow['runs_ok'] == 0 and flow['steps_executed'] == 2  # create ok, comment failed, aborted
    trial = [t for t in report['trials'] if t['scenario'] == 'write_flow' and t['variant'] == 'mcp'][0]
    assert trial['aborted_at_step'] == 2 and trial['created_issue'] == 99
    assert [r['tool'] for r in trial['steps']].count('github_add_comment') == 1  # no retry inside the run
    # the shared fake MCP is used by mcp-only and hybrid: exactly one failed comment each, never a close afterwards
    assert mcp.calls.count('github_add_comment') == 2
    assert 'github_close_issue' not in mcp.calls  # no continuation or cleanup after the failure
    assert report['created_issues'] == [99]
    utcp_only = summary(report, 'write_flow', 'utcp')
    assert utcp_only['runs_ok'] == 1 and utcp_only['paths'] == {'utcp': 4}  # unaffected variant completes


@pytest.mark.asyncio
async def test_hybrid_uses_mcp_for_writes_and_utcp_for_reads():
    report = await sc.evaluate_scenarios(1, write_repetitions=1, allow_writes=True, factory=factory_with(), reference_issue=7)
    trial = [t for t in report['trials'] if t['scenario'] == 'write_flow' and t['variant'] == 'hybrid'][0]
    assert [r['path'] for r in trial['steps']] == ['mcp', 'mcp', 'mcp', 'utcp']
    assert trial['ok']


@pytest.mark.asyncio
async def test_validation_and_precondition():
    for bad in (0, 11, True):
        with pytest.raises(ValueError):
            await sc.evaluate_scenarios(bad, factory=factory_with(), reference_issue=7)
    with pytest.raises(ValueError):
        await sc.evaluate_scenarios(1, write_repetitions=6, allow_writes=True, factory=factory_with(), reference_issue=7)
