"""Offline tests: no GitHub, AI Hub, subprocess or external writes."""
import asyncio
import json
import threading
from http.server import ThreadingHTTPServer

import httpx
import pytest

import admin_ui
import live_ui
import live_agent
import live_github
import live_evaluate


@pytest.fixture
def fake(monkeypatch):
    live_ui._sessions.clear()
    monkeypatch.setenv('GITHUB_REPOSITORY', 'test-owner/test-repo')
    monkeypatch.setenv('GITHUB_TOKEN', 'secret-github-value')
    monkeypatch.setenv('AIHUB_API_KEY', 'secret-hub-value')
    calls = []

    class Executor:
        async def get_tools(self):
            return [{'name': 'github_get_repo'}, {'name': 'github_create_issue'}]
        async def call(self, name, args):
            calls.append((name, dict(args)))
            return {'status': 'ok', 'result': {'url': '<img onerror=alert(1)>', 'text': 'secret-github-value'}}
        async def close(self):
            pass

    def factory(_variant):
        return {'mcp': Executor(), 'utcp': Executor()}

    def initialize(prompt):
        return {'status': 'ready', 'pending': None, 'prompt': prompt,
                'llm_metrics': [{'duration_ms': 12.3, 'http_status': 200, 'content': 'secret-hub-value'}]}

    async def advance(state, orch, *, approve_pending=False, known_secrets=()):
        assert 'github_create_issue' in await orch.discover()
        if approve_pending:
            pending = state['pending']
            state['pending'] = None
            await orch.invoke(pending['name'], pending['arguments'], approved=True)
            state['status'] = 'completed'
            state['answer'] = 'done'
        else:
            state['status'] = 'pending'
            state['pending'] = {'id': 'call-1', 'name': 'github_create_issue',
                                'arguments': {'title': '<script>alert(1)</script>', 'body': 'exact\nbody'}}
        return state

    monkeypatch.setattr(live_agent, 'initialize', initialize)
    monkeypatch.setattr(live_agent, 'advance', advance)
    monkeypatch.setattr(live_github, 'make_executors', factory)
    yield calls
    live_ui._sessions.clear()


def start():
    status, data = live_ui.handle('/api/live/start', {'variant': 'hybrid', 'prompt': 'hello'})
    assert status == 200
    return data


def test_exact_proposal_one_shot_and_redaction(fake):
    data = start()
    assert not fake
    assert data['llm_metrics'] == [{'duration_ms': 12.3, 'http_status': 200}]
    assert data['pending'] == {'repository': 'test-owner/test-repo', 'title': '<script>alert(1)</script>', 'body': 'exact\nbody'}
    sid = data['session_id']
    code, result = live_ui.handle('/api/live/approve', {'session_id': sid})
    assert code == 200 and result['status'] == 'completed'
    assert fake == [('github_create_issue', {'title': '<script>alert(1)</script>', 'body': 'exact\nbody'})]
    assert 'secret-github-value' not in json.dumps(result)
    assert result['results'][0]['path'] == 'mcp'
    assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
    assert len(fake) == 1


def test_no_approval_no_write_and_invalid_pending(fake):
    data = start()
    sid = data['session_id']
    assert live_ui.handle('/api/live/continue', {'session_id': sid})[0] == 409
    assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
    data = start()
    sid = data['session_id']
    live_ui._sessions[sid]['state']['pending']['arguments']['body'] = 'modified'
    assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
    assert not fake


def test_repo_changed_and_expired(fake, monkeypatch):
    sid = start()['session_id']
    monkeypatch.setenv('GITHUB_REPOSITORY', 'other/repo')
    assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
    monkeypatch.setenv('GITHUB_REPOSITORY', 'test-owner/test-repo')
    sid = start()['session_id']
    live_ui._sessions[sid]['expires'] = 0
    assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
    assert not fake


def test_timeout_or_exception_never_retries(fake, monkeypatch):
    sid = start()['session_id']
    async def fail(*args, **kwargs):
        raise TimeoutError('secret-github-value')
    monkeypatch.setattr(live_agent, 'advance', fail)
    code, result = live_ui.handle('/api/live/approve', {'session_id': sid})
    assert code == 500 and 'secret' not in json.dumps(result)
    assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
    assert not fake


def test_write_timeout_closes_session_even_if_agent_proposes_again(fake, monkeypatch):
    sid = start()['session_id']
    class TimeoutExecutor:
        async def get_tools(self):
            return [{'name': 'github_create_issue'}]
        async def call(self, name, args):
            fake.append((name, dict(args)))
            return {'status': 'error', 'error': 'timeout'}
        async def close(self):
            pass
    monkeypatch.setattr(live_github, 'make_executors', lambda _: {'mcp': TimeoutExecutor()})
    async def advances_again(state, orch, *, approve_pending=False, known_secrets=()):
        await orch.discover()
        p = state['pending']
        await orch.invoke(p['name'], p['arguments'], approved=True)
        # A second proposal must not revive a session after an ambiguous write.
        return state
    monkeypatch.setattr(live_agent, 'advance', advances_again)
    code, result = live_ui.handle('/api/live/approve', {'session_id': sid})
    assert code == 200 and result['error'] == 'write_outcome_unknown'
    assert 'session_id' not in result and len(fake) == 1
    assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
    assert len(fake) == 1


def test_gate_rejects_unapproved_and_tampered_args(fake):
    async def check():
        orch = live_ui.LiveOrchestrator(live_github.make_executors('hybrid'), 'hybrid')
        gate = live_ui.Gate(orch, 'test-owner/test-repo', {'title': 'one', 'body': 'two'})
        await gate.discover()
        result = await gate.invoke('github_create_issue', {'title': 'other', 'body': 'two'}, approved=True)
        assert result['error'] == 'not_authorized'
        result = await gate.invoke('github_create_issue', {'title': 'one', 'body': 'two'}, approved=True)
        assert result['error'] == 'not_authorized'
        await orch.close()
        gate = live_ui.Gate(live_ui.LiveOrchestrator(live_github.make_executors('hybrid'), 'hybrid'), 'test-owner/test-repo')
        assert (await gate.invoke('github_create_issue', {'title': 'one', 'body': 'two'}, approved=True))['error'] == 'not_authorized'
    asyncio.run(check())
    assert not fake


def test_concurrent_approval_busy_and_single_dispatch(fake, monkeypatch):
    sid = start()['session_id']
    entered, release = threading.Event(), threading.Event()
    original = live_agent.advance
    async def blocked(*args, **kwargs):
        entered.set()
        release.wait(3)
        return await original(*args, **kwargs)
    monkeypatch.setattr(live_agent, 'advance', blocked)
    out = []
    thread = threading.Thread(target=lambda: out.append(live_ui.handle('/api/live/approve', {'session_id': sid})))
    thread.start()
    try:
        assert entered.wait(3)
        assert live_ui.handle('/api/live/approve', {'session_id': sid})[0] == 409
        assert live_ui.handle('/api/live/benchmark', {'repetitions': 1})[0] == 409
    finally:
        release.set()
        thread.join(3)
    assert out[0][0] == 200 and len(fake) == 1


def test_benchmark_bounds_and_fail_closed_errors(fake, monkeypatch):
    called = []
    async def evaluate(n):
        called.append(n)
        return {'mode': 'read-only', 'token': 'secret-hub-value'}
    monkeypatch.setattr(live_evaluate, 'evaluate', evaluate)
    for n in (0, 21, True, '3'):
        assert live_ui.handle('/api/live/benchmark', {'repetitions': n})[0] == 400
    code, result = live_ui.handle('/api/live/benchmark', {'repetitions': 2})
    assert code == 200 and called == [2] and 'secret-hub-value' not in json.dumps(result)
    assert not fake


def test_host_origin_csrf_and_page(fake):
    server = ThreadingHTTPServer(('127.0.0.1', 0), admin_ui.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            page = client.get('/').text
            # React production shell is deliberately minimal; legacy fallback
            # renders its contents directly in HTML.
            if 'name="csrf-token"' in page:
                assert '<div id="root">' in page and '/assets/' in page
            else:
                assert 'GitHub LIVE' in page and 'AI Hub' in page and 'textContent' in page
            headers = {'Origin': url, 'X-Demo-Token': admin_ui.TOKEN}
            payloads = {'/api/live/start': {'variant': 'hybrid', 'prompt': 'hello'},
                        '/api/live/continue': {'session_id': 'x'},
                        '/api/live/approve': {'session_id': 'x'},
                        '/api/live/benchmark': {'repetitions': 1}}
            for path, payload in payloads.items():
                assert client.post(path, json=payload).status_code == 403
                assert client.post(path, json=payload, headers={**headers, 'Origin': 'http://evil'}).status_code == 403
                assert client.post(path, json=payload, headers={**headers, 'Host': 'evil'}).status_code == 403
            assert client.post('/api/live/start', json=payloads['/api/live/start'], headers=headers).status_code == 200
            status = client.get('/api/live/status').text
            assert 'secret-github-value' not in status and 'secret-hub-value' not in status
            assert client.get('/api/live/status', headers={'Host': 'evil'}).status_code == 403
            assert not fake
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_demo_subprocess_cannot_inherit_live_secrets(fake, monkeypatch):
    captured = []
    def run(*args, **kwargs):
        captured.append(kwargs['env'])
        class Result:
            returncode = 0
            stdout = '{"status":"ok"}\n'
        return Result()
    monkeypatch.setattr(admin_ui.subprocess, 'run', run)
    server = ThreadingHTTPServer(('127.0.0.1', 0), admin_ui.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            response = client.post('/api/run', json={'variant': 'hybrid', 'scenario': 'read', 'approve': False},
                                   headers={'Origin': url, 'X-Demo-Token': admin_ui.TOKEN})
            assert response.status_code == 200
            assert captured and 'GITHUB_TOKEN' not in captured[0] and 'AIHUB_API_KEY' not in captured[0]
            assert captured[0]['GITHUB_REPOSITORY'] == 'test-owner/test-repo'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_live_start_explains_invalid_input_without_calling_agent(fake):
    cases = [
        ({'variant': 'hybrid', 'prompt': '   '}, 'Aufgabe'),
        ({'variant': 'hybrid', 'prompt': 'x' * 8001}, '8000'),
        ({'variant': 'unknown', 'prompt': 'hi'}, 'Variante'),
        ({'variant': 'hybrid', 'prompt': 'Mein Schlüssel ist secret-hub-value'}, 'Schlüssel'),
    ]
    for payload, expected in cases:
        code, data = live_ui.handle('/api/live/start', payload)
        assert code == 400 and data['error'] == 'invalid_request'
        assert expected in data['message']
        assert 'secret-hub-value' not in json.dumps(data)
    assert not fake


def test_page_offers_read_only_example_and_checks_for_empty_prompt():
    page = (admin_ui.ROOT / 'admin_ui.html').read_text(encoding='utf-8')
    assert 'Lies die Metadaten des konfigurierten GitHub-Testrepositorys' in page
    assert "if (!prompt)" in page


def test_scenario_benchmark_endpoint_validation_and_scrubbing(fake, monkeypatch):
    import live_scenarios
    seen = []
    async def evaluate(repetitions, **kw):
        seen.append((repetitions, kw))
        return {'kind': 'scenario-benchmark', 'note': 'secret-github-value'}
    monkeypatch.setattr(live_scenarios, 'evaluate_scenarios', evaluate)
    path = '/api/live/benchmark/scenarios'
    good = {'repetitions': 2, 'write_repetitions': 0, 'allow_writes': False}
    for bad in [{}, {**good, 'extra': 1}, {**good, 'repetitions': 0}, {**good, 'repetitions': 11},
                {**good, 'repetitions': True}, {**good, 'write_repetitions': 6, 'allow_writes': True},
                {**good, 'write_repetitions': 1, 'allow_writes': False},  # writes only with explicit permission
                {**good, 'allow_writes': 'yes'}]:
        assert live_ui.handle(path, bad)[0] == 400
    assert not seen
    code, result = live_ui.handle(path, good)
    assert code == 200 and 'secret-github-value' not in json.dumps(result)
    assert seen == [(2, {'write_repetitions': 0, 'allow_writes': False})]
    code, _ = live_ui.handle(path, {'repetitions': 1, 'write_repetitions': 1, 'allow_writes': True})
    assert code == 200 and seen[-1][1] == {'write_repetitions': 1, 'allow_writes': True}


def test_scenario_precondition_error_is_a_fixed_category(fake, monkeypatch):
    import live_scenarios
    async def evaluate(*a, **kw):
        raise live_scenarios.ScenarioError('no_reference_issue')
    monkeypatch.setattr(live_scenarios, 'evaluate_scenarios', evaluate)
    code, result = live_ui.handle('/api/live/benchmark/scenarios', {'repetitions': 1, 'write_repetitions': 0, 'allow_writes': False})
    assert (code, result) == (409, {'error': 'no_reference_issue'})
