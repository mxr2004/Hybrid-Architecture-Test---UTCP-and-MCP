"""Agent -> real orchestrator -> real SDK paths, with HTTP mocked in both processes."""
import json
import httpx
import pytest
from test_live_github import environment, mocked_http, mock_mcp_child  # noqa: F401

from live_agent import initialize, advance
from live_github import make_executors
from live_orchestrator import LiveOrchestrator


def proposal(name, args, call_id):
    return {'choices': [{'finish_reason': 'tool_calls', 'message': {'content': None,
        'tool_calls': [{'id': call_id, 'type': 'function',
                        'function': {'name': name, 'arguments': json.dumps(args)}}]}}]}


@pytest.mark.asyncio
async def test_mixed_live_agent_pause_and_explicit_approval(mocked_http, mock_mcp_child):
    answers = [proposal('github_get_repo', {}, 'read-1'),
               proposal('github_create_issue', {'title': 'Example', 'body': 'content'}, 'write-1'),
               {'choices': [{'finish_reason': 'stop', 'message': {'content': 'Fertig'}}]}]
    class ModelClient:
        async def post(self, url, *, json, headers, follow_redirects):
            assert url == 'https://aihub.example.invalid/v1/chat/completions'
            assert headers['Authorization'] == 'Bearer aihub-test-secret'
            assert 'github-test-secret' not in str(json)
            assert follow_redirects is False
            return httpx.Response(200, json=answers.pop(0), request=httpx.Request('POST', url))
    orch = LiveOrchestrator(make_executors('hybrid'), 'hybrid')
    state = initialize('Lies das Repository und schlage ein Test-Issue vor.')
    try:
        await advance(state, orch, client=ModelClient())
        assert state['status'] == 'pending'
        assert state['pending']['arguments'] == {'title': 'Example', 'body': 'content'}
        invokes = [e for e in orch.events if e['event'] == 'invoke']
        assert len(invokes) == 1 and invokes[0]['path'] == 'utcp'
        assert [(method, url) for method, url, _ in mocked_http[0]] == [
            ('GET', 'https://api.github.com/repos/test-owner/test.repo')]
        # No confirmation means the pending write never gets dispatched.
        await advance(state, orch, client=ModelClient())
        assert len([e for e in orch.events if e['event'] == 'invoke']) == 1
        await advance(state, orch, approve_pending=True, client=ModelClient())
        invokes = [e for e in orch.events if e['event'] == 'invoke']
        assert state['status'] == 'completed' and state['answer'] == 'Fertig'
        assert len(invokes) == 2 and invokes[-1]['path'] == 'mcp' and invokes[-1]['status'] == 'ok'
        assert len(state['llm_metrics']) == 3
    finally:
        await orch.close()

@pytest.mark.asyncio
async def test_live_benchmark_with_real_sdk_paths_and_mock_http(mocked_http, mock_mcp_child):
    from live_evaluate import evaluate
    report = await evaluate(1, seed=42)
    assert all(report['summary'][name]['semantic_successes'] == 1 for name in ('mcp', 'utcp', 'hybrid'))
    assert all(trial['path_expected'] for trial in report['trials'])
    assert len(report['trials']) == 3
    assert 'github-test-secret' not in json.dumps(report)
    assert 'aihub-test-secret' not in json.dumps(report)
    assert all(method == 'GET' for method, _, _ in mocked_http[0])

def test_ui_setup_to_approved_real_sdk_flow(monkeypatch, mocked_http, mock_mcp_child):
    import live_agent
    import live_ui
    monkeypatch.delenv('AIHUB_BASE_URL', raising=False)
    monkeypatch.delenv('AIHUB_MODEL', raising=False)
    live_ui._sessions.clear()
    status, configuration = live_ui.handle('/api/live/config', {
        'repository': 'test-owner/test.repo', 'github_token': 'github-test-secret',
        'aihub_api_key': 'aihub-test-secret', 'aihub_base_url': '', 'aihub_model': ''})
    assert status == 200 and configuration['status'] == 'saved'
    answers = [proposal('github_get_repo', {}, 'read-ui'),
               proposal('github_create_issue', {'title': 'Example', 'body': 'content'}, 'write-ui'),
               {'choices': [{'finish_reason': 'stop', 'message': {'content': 'Erledigt'}}]}]
    class ModelClient:
        async def post(self, url, *, json, headers, follow_redirects):
            assert headers['Authorization'] == 'Bearer aihub-test-secret'
            assert 'github-test-secret' not in str(json)
            return httpx.Response(200, json=answers.pop(0), request=httpx.Request('POST', url))
    original = live_agent.advance
    async def advance_with_mock(state, orchestrator, *, approve_pending=False, known_secrets=()):
        return await original(state, orchestrator, approve_pending=approve_pending, client=ModelClient(), known_secrets=known_secrets)
    monkeypatch.setattr(live_agent, 'advance', advance_with_mock)
    try:
        status, data = live_ui.handle('/api/live/start', {'variant': 'hybrid', 'prompt': 'Lies und erstelle ein Test-Issue'})
        assert status == 200 and data['status'] == 'pending'
        assert data['pending'] == {'repository': 'test-owner/test.repo', 'title': 'Example', 'body': 'content'}
        assert len(mocked_http[0]) == 1 and mocked_http[0][0][0] == 'GET'
        sid = data['session_id']
        status, result = live_ui.handle('/api/live/approve', {'session_id': sid})
        assert status == 200 and result['status'] == 'completed'
        assert result['results'][0]['path'] == 'mcp'
        assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
        assert 'github-test-secret' not in json.dumps(result)
        assert 'aihub-test-secret' not in json.dumps(result)
    finally:
        live_ui._sessions.clear()
