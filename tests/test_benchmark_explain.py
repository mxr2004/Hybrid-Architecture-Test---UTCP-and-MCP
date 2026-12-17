"""Benchmark explanation tests use only in-memory fake providers and reports."""
import asyncio
import copy
import json
import os
import threading
from http.server import ThreadingHTTPServer

import httpx
import pytest

import admin_ui
import live_benchmark_explain as explanation
import live_evaluate
import live_ui

_REAL_EVALUATE = live_evaluate.evaluate


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv('LIVE_ENVIRONMENTS_DIR', str(tmp_path / 'store'))
    monkeypatch.setenv('GITHUB_REPOSITORY', 'private-owner/private-repo')
    monkeypatch.setenv('GITHUB_TOKEN', 'github-secret-test')
    monkeypatch.setenv('AIHUB_API_KEY', 'hub-secret-test')
    monkeypatch.setenv('AIHUB_BASE_URL', 'https://example.test/v1')
    monkeypatch.setenv('AIHUB_MODEL', 'safe-model')
    monkeypatch.setattr(live_ui, '_environment_state', {'active': None, 'environments': {}, 'revision': 0})
    monkeypatch.setattr(live_ui, '_environment_error', False)
    monkeypatch.setattr(live_ui, '_benchmark', None)
    yield
    live_ui._sessions.clear()


def sample():
    item = {'trials': 2, 'semantic_successes': 1, 'success_rate': .5,
            'expected_path_count': 2, 'invoke_ms': {'samples': 1, 'median': 5.0, 'p95': 5.0}}
    return {'method': {'repetitions_per_variant': 2, 'injected': 'DO NOT SEND'},
            'environment': {'repository': 'private-owner/private-repo', 'platform': 'private-host'},
            'summary': {v: copy.deepcopy(item) for v in ('mcp', 'utcp', 'hybrid')},
            'trials': [{'error': 'private-error github-secret-test', 'repository': 'private-owner/private-repo'}]}


def setup():
    return {'repository': 'new/repo', 'github_token': 'new-github-secret',
            'aihub_api_key': 'new-hub-secret', 'aihub_base_url': '', 'aihub_model': ''}


@pytest.fixture
def network(monkeypatch, isolated):
    calls = []
    async def evaluate(_):
        return sample()
    monkeypatch.setattr(live_evaluate, 'evaluate', evaluate)
    real = explanation.explain
    async def fake(report, known):
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={'choices': [{'message': {'content': 'Sachliche Erklärung.'}, 'finish_reason': 'stop'}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
            return await real(report, known, client=client)
    monkeypatch.setattr(explanation, 'explain', fake)
    return calls


def benchmark():
    code, data = live_ui.handle('/api/live/benchmark', {'repetitions': 2})
    assert code == 200
    return data['report_id']


def explain(report_id):
    return live_ui.handle('/api/live/benchmark/explain', {'report_id': report_id})


def test_explicit_request_minimal_allowlist_and_auth(network):
    rid = benchmark()
    assert not network
    assert live_ui.handle('/api/live/benchmark/explain', {})[0] == 400
    assert live_ui.handle('/api/live/benchmark/explain', {'report_id': rid, 'report': sample()})[0] == 400
    assert explain('stale-id')[0] == 409 and not network
    assert explain(rid) == (200, {'explanation': 'Sachliche Erklärung.'})
    request = network[0]
    assert str(request.url) == 'https://example.test/v1/chat/completions'
    assert request.headers['authorization'] == 'Bearer hub-secret-test'
    payload = json.loads(request.content)
    content = request.content.decode()
    for forbidden in ('private-owner', 'private-repo', 'private-host', 'private-error', 'github-secret-test', 'hub-secret-test', 'DO NOT SEND'):
        assert forbidden not in content
    data = json.loads(payload['messages'][1]['content'])
    assert set(data) == {'method', 'summary', 'repetitions_per_variant'}
    assert data['summary']['hybrid']['semantic_successes'] == 1
    for term in ('full_name', 'Groß-/Kleinschreibung', 'ohne Discovery', 'total_ms',
                 'UTCP für Hybrid', 'Median', 'p95', 'stdio-Prozess', 'Netzwerk'):
        assert term in data['method']
    assert 'tools' not in payload


def test_new_or_failed_benchmark_invalidates_older_id(network, monkeypatch):
    first = benchmark()
    second = benchmark()
    assert first != second
    assert explain(first)[0] == 409 and not network
    assert explain(second)[0] == 200
    async def fail(_):
        raise RuntimeError('private-error')
    monkeypatch.setattr(live_evaluate, 'evaluate', fail)
    assert live_ui.handle('/api/live/benchmark', {'repetitions': 1})[0] == 500
    assert explain(second)[0] == 409 and len(network) == 1


def test_setup_environment_and_direct_change_invalidate(network, monkeypatch):
    rid = benchmark()
    assert live_ui.handle('/api/live/config', setup())[0] == 200
    assert explain(rid)[0] == 409
    rid = benchmark()
    assert live_ui.handle('/api/live/environments/save', {'name': 'test', 'setup': setup()})[0] == 200
    assert explain(rid)[0] == 409
    rid = benchmark()
    assert live_ui.handle('/api/live/environments/activate', {'name': 'test'})[0] == 200
    assert explain(rid)[0] == 409
    rid = benchmark()
    old_model = os.environ.get('AIHUB_MODEL', '')
    monkeypatch.setenv('AIHUB_MODEL', 'different-model')
    assert explain(rid)[0] == 409
    monkeypatch.setenv('AIHUB_MODEL', old_model)
    assert explain(rid)[0] == 409  # reverting a detected change cannot revive it
    assert not network


def test_external_environment_change_invalidates(network):
    import live_environments
    rid = benchmark()
    state = {'active': None, 'environments': {}, 'revision': 1}
    fd = live_environments.acquire_lock()
    try:
        live_environments.write(state)
    finally:
        live_environments.release_lock(fd)
    assert explain(rid)[0] == 409 and not network


def test_http_security_boundary(network):
    rid = benchmark()
    server = ThreadingHTTPServer(('127.0.0.1', 0), admin_ui.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    headers = {'Origin': url, 'X-Demo-Token': admin_ui.TOKEN}
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            path = '/api/live/benchmark/explain'
            assert client.post(path, json={'report_id': rid}).status_code == 403
            assert client.post(path, json={'report_id': rid}, headers={**headers, 'Origin': 'http://evil'}).status_code == 403
            assert client.post(path, json={'report_id': rid}, headers={**headers, 'Host': 'evil'}).status_code == 403
            assert client.post(path, json={'report_id': rid}, headers=headers).json() == {'explanation': 'Sachliche Erklärung.'}
            assert len(network) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_secrets_blocked_in_request_and_response(isolated, monkeypatch):
    async def run():
        calls = []
        def response(request):
            calls.append(request)
            return httpx.Response(200, json={'choices': [{'message': {'content': 'hub-secret-test'}, 'finish_reason': 'stop'}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(response), trust_env=False) as client:
            with pytest.raises(explanation.ExplanationError, match='provider_failed'):
                await explanation.explain(sample(), {'hub-secret-test', 'github-secret-test'}, client=client)
            assert len(calls) == 1
            monkeypatch.setenv('AIHUB_MODEL', 'github-secret-test')
            with pytest.raises(explanation.ExplanationError, match='unsafe_request'):
                await explanation.explain(sample(), {'github-secret-test'}, client=client)
            assert len(calls) == 1
    asyncio.run(run())


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), -1, True, 'private-error'])
def test_invalid_numeric_summary_never_calls_provider(isolated, bad):
    report = sample()
    report['summary']['mcp']['invoke_ms']['median'] = bad
    calls = []
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: calls.append(r)), trust_env=False) as client:
            with pytest.raises(explanation.ExplanationError, match='invalid_report'):
                await explanation.explain(report, {'hub-secret-test'}, client=client)
    asyncio.run(run())
    assert not calls


def test_provider_failures_are_fixed_categories(isolated):
    async def run():
        for response, expected in [(httpx.Response(302, headers={'Location': 'https://elsewhere.test'}), 'provider_failed'),
                                   (httpx.Response(200, json={'choices': []}), 'provider_failed')]:
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: response), trust_env=False) as client:
                with pytest.raises(explanation.ExplanationError, match=expected):
                    await explanation.explain(sample(), {'hub-secret-test'}, client=client)
        def timeout(request):
            raise httpx.ReadTimeout('private-error', request=request)
        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout), trust_env=False) as client:
            with pytest.raises(explanation.ExplanationError, match='provider_timeout'):
                await explanation.explain(sample(), {'hub-secret-test'}, client=client)
    asyncio.run(run())


def test_concurrent_explain_serializes_benchmark_and_setup(network, monkeypatch):
    rid = benchmark()
    entered, release = threading.Event(), threading.Event()
    original = explanation.explain
    async def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return await original(*args, **kwargs)
    monkeypatch.setattr(explanation, 'explain', blocked)
    results = []
    thread = threading.Thread(target=lambda: results.append(explain(rid)))
    thread.start()
    try:
        assert entered.wait(3)
        assert live_ui.handle('/api/live/benchmark', {'repetitions': 2}) == (409, {'error': 'busy'})
        assert live_ui.handle('/api/live/config', setup()) == (409, {'error': 'busy'})
        assert explain(rid) == (409, {'error': 'busy'})
    finally:
        release.set()
        thread.join(3)
    assert results == [(200, {'explanation': 'Sachliche Erklärung.'})]
    assert len(network) == 1


def test_invalid_output_is_never_returned(network, monkeypatch):
    rid = benchmark()
    async def fail(*args, **kwargs):
        raise explanation.ExplanationError('provider_timeout')
    monkeypatch.setattr(explanation, 'explain', fail)
    assert explain(rid) == (504, {'error': 'provider_timeout'})
    assert not network


def test_inactive_environment_secret_blocks_payload(isolated, monkeypatch):
    state = copy.deepcopy(live_ui._environment_state)
    state['environments']['other'] = setup()
    state['environments']['other']['aihub_api_key'] = 'safe-model'
    monkeypatch.setattr(live_ui, '_environment_state', state)
    calls = []
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: calls.append(r)), trust_env=False) as client:
            with pytest.raises(explanation.ExplanationError, match='unsafe_request'):
                await explanation.explain(sample(), live_ui._secrets(), client=client)
    asyncio.run(run())
    assert not calls


def test_repository_cannot_be_smuggled_via_model_or_url(isolated, monkeypatch):
    calls = []
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: calls.append(r)), trust_env=False) as client:
            monkeypatch.setenv('AIHUB_MODEL', 'private-owner/private-repo')
            with pytest.raises(explanation.ExplanationError, match='unsafe_request'):
                await explanation.explain(sample(), {'hub-secret-test'}, client=client)
            monkeypatch.setenv('AIHUB_MODEL', 'safe-model')
            monkeypatch.setenv('AIHUB_BASE_URL', 'https://example.test/private-owner/private-repo')
            with pytest.raises(explanation.ExplanationError, match='unsafe_request'):
                await explanation.explain(sample(), {'hub-secret-test'}, client=client)
    asyncio.run(run())
    assert not calls


def test_real_evaluation_pipeline_with_fake_executors_and_provider(network, monkeypatch):
    import live_github
    class Executor:
        async def get_tools(self):
            return [{'name': 'github_get_repo'}]
        async def call(self, name, arguments):
            return {'status': 'ok', 'result': {'full_name': 'private-owner/private-repo'}}
        async def close(self):
            pass
    def factory(variant):
        return {name: Executor() for name in (('mcp', 'utcp') if variant == 'hybrid' else (variant,))}
    monkeypatch.setattr(live_github, 'make_executors', factory)
    monkeypatch.setattr(live_evaluate, 'evaluate', _REAL_EVALUATE)
    rid = benchmark()
    assert explain(rid) == (200, {'explanation': 'Sachliche Erklärung.'})
    data = json.loads(json.loads(network[0].content)['messages'][1]['content'])
    assert all(value['semantic_successes'] == 2 for value in data['summary'].values())
    assert 'private-owner/private-repo' not in network[0].content.decode()
