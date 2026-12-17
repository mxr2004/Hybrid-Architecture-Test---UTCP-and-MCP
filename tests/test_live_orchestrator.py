import pytest
from live_orchestrator import LiveOrchestrator

class Executor:
    def __init__(self): self.calls = []
    async def get_tools(self):
        return [{'name': n} for n in ('github_get_repo','github_get_issue','github_create_issue')]
    async def call(self, name, args):
        self.calls.append((name, args))
        return {'status': 'ok', 'result': {'ok': True}}

@pytest.mark.asyncio
async def test_policy_paths_and_approval():
    m, u = Executor(), Executor()
    agent = LiveOrchestrator({'mcp': m, 'utcp': u}, 'hybrid')
    await agent.discover()
    assert (await agent.invoke('github_get_repo', {}))['path'] == 'utcp'
    assert (await agent.invoke('github_get_issue', {'number': True}))['error'] == 'invalid_parameters'
    data = {'title': 'test', 'body': 'body'}
    assert (await agent.invoke('github_create_issue', data))['error'] == 'not_authorized'
    assert not m.calls
    assert (await agent.invoke('github_create_issue', data, approved=True))['path'] == 'mcp'
    assert len(m.calls) == 1
    assert 'body' not in repr(agent.events)

@pytest.mark.asyncio
async def test_fails_closed_without_discovery_and_no_retry_after_failure():
    class Broken(Executor):
        async def call(self, name, args):
            self.calls.append((name, args))
            return {'status': 'error', 'error': 'timeout'}
    m, u = Broken(), Executor()
    agent = LiveOrchestrator({'mcp': m, 'utcp': u}, 'hybrid')
    assert (await agent.invoke('github_get_repo', {}))['error'] == 'path_unavailable'
    await agent.discover()
    result = await agent.invoke('github_create_issue', {'title':'test','body':''}, approved=True)
    assert (result['path'], result['error']) == ('mcp', 'timeout')
    assert len(m.calls) == 1 and not u.calls
