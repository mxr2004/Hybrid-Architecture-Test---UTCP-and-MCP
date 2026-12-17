import asyncio
import json

import pytest

import live_ui
from live_activity import FEED
from live_orchestrator import LiveOrchestrator


class Gated:
    """Executor whose call blocks until released, to observe the running state."""
    def __init__(self):
        self.started, self.release = asyncio.Event(), asyncio.Event()

    async def get_tools(self):
        return [{'name': 'github_get_repo'}]

    async def call(self, name, args):
        self.started.set()
        await self.release.wait()
        return {'status': 'ok', 'result': {'secret-looking': 'sk-LEAK'}}


@pytest.fixture(autouse=True)
def fresh_feed():
    FEED.begin_run('test')


@pytest.mark.asyncio
async def test_call_is_running_then_finished_with_duration_and_path():
    ex = Gated()
    orch = LiveOrchestrator({'mcp': ex}, 'mcp')
    await orch.discover()
    task = asyncio.create_task(orch.invoke('github_get_repo', {}))
    await ex.started.wait()
    invoke = [e for e in FEED.snapshot()['entries'] if e['kind'] == 'invoke'][0]
    assert (invoke['state'], invoke['path'], invoke['variant']) == ('running', 'mcp', 'mcp')
    assert invoke['duration_ms'] is None and invoke['elapsed_ms'] >= 0
    assert FEED.snapshot()['running'] is True
    ex.release.set()
    await task
    invoke = [e for e in FEED.snapshot()['entries'] if e['kind'] == 'invoke'][0]
    assert invoke['state'] == 'ok' and invoke['duration_ms'] >= 0 and 'elapsed_ms' not in invoke
    assert invoke['duration_ms'] == orch.events[-1]['duration_ms']  # same value as the orchestrator event
    assert FEED.snapshot()['running'] is False


@pytest.mark.asyncio
async def test_discovery_and_rejected_calls_are_listed_without_payload():
    ex = Gated()
    orch = LiveOrchestrator({'mcp': ex}, 'mcp')
    await orch.discover()
    await orch.invoke('github_get_issue', {'number': True})  # invalid parameters, never dispatched
    entries = FEED.snapshot()['entries']
    assert [(e['kind'], e['state']) for e in entries] == [('discovery', 'ok'), ('invoke', 'error')]
    assert entries[1]['error'] == 'invalid_parameters' and entries[1]['path'] is None
    assert 'LEAK' not in json.dumps(FEED.snapshot())
    assert set(entries[1]) <= {'seq', 'kind', 'tool_id', 'path', 'variant', 'state', 'error',
                               'started_at', 'duration_ms'}


@pytest.mark.asyncio
async def test_close_never_leaves_an_entry_running():
    ex = Gated()
    orch = LiveOrchestrator({'mcp': ex}, 'mcp')
    await orch.discover()
    task = asyncio.create_task(orch.invoke('github_get_repo', {}))
    await ex.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await orch.close()
    last = FEED.snapshot()['entries'][-1]
    assert (last['state'], last['error']) == ('error', 'aborted')


def test_runs_reset_or_continue_by_source():
    FEED.record('invoke', 'github_get_repo', 'utcp', 'hybrid', 'ok', None, 1.0)
    FEED.begin_run('agent', reset=False)  # source changed -> cleared
    assert FEED.snapshot()['entries'] == []
    FEED.record('invoke', 'github_get_repo', 'utcp', 'hybrid', 'ok', None, 1.0)
    FEED.begin_run('agent', reset=False)  # same source, continued session
    assert len(FEED.snapshot()['entries']) == 1
    FEED.begin_run('agent')  # new session
    assert FEED.snapshot()['entries'] == []


def test_activity_endpoint_returns_snapshot():
    FEED.record('invoke', 'github_get_repo', 'mcp', 'mcp', 'ok', None, 2.5)
    status, data = live_ui.activity()
    assert status == 200 and data['source'] == 'test' and data['entries'][0]['duration_ms'] == 2.5
