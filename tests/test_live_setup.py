"""Local setup contract; network and write actions are always mocked."""
import asyncio
import json
import threading
from http.server import ThreadingHTTPServer

import httpx
import pytest

import admin_ui
import live_agent
import live_github
import live_ui


@pytest.fixture
def isolated(monkeypatch):
    for key in ('GITHUB_REPOSITORY', 'GITHUB_TOKEN', 'AIHUB_API_KEY', 'AIHUB_BASE_URL', 'AIHUB_MODEL'):
        monkeypatch.delenv(key, raising=False)
    live_ui._sessions.clear()
    yield
    live_ui._sessions.clear()


def config(**overrides):
    value = {'repository': 'test-owner/test-repo', 'github_token': 'github-token-secret',
             'aihub_api_key': 'hub-key-secret', 'aihub_base_url': '', 'aihub_model': ''}
    value.update(overrides)
    return value


def test_save_preserve_clear_and_never_return_secrets(isolated):
    live_ui._sessions['old'] = {'expires': float('inf')}
    code, result = live_ui.handle('/api/live/config', config())
    assert code == 200 and result['status'] == 'saved'
    assert not live_ui._sessions
    assert result['configuration']['settings'] == {
        'repository': 'test-owner/test-repo', 'aihub_base_url': live_agent.DEFAULT_BASE_URL,
        'aihub_model': live_agent.DEFAULT_MODEL}
    assert result['configuration']['GITHUB_TOKEN_vorhanden'] is True
    assert result['configuration']['AIHUB_API_KEY_vorhanden'] is True
    assert 'github-token-secret' not in json.dumps(result)
    assert 'hub-key-secret' not in json.dumps(live_ui.config_status())
    code, result = live_ui.handle('/api/live/config', config(github_token='', aihub_api_key=''))
    assert code == 200 and live_ui.os.environ['GITHUB_TOKEN'] == 'github-token-secret'
    assert live_ui.os.environ['AIHUB_API_KEY'] == 'hub-key-secret'
    code, result = live_ui.handle('/api/live/config/clear', {})
    assert code == 200 and result['status'] == 'cleared'
    assert 'GITHUB_TOKEN' not in live_ui.os.environ and 'AIHUB_API_KEY' not in live_ui.os.environ
    assert not live_ui.config_status()['GITHUB_REPOSITORY_vorhanden']


@pytest.mark.parametrize('override', [
    {'repository': 'abc/../prod'}, {'repository': 'a/..'}, {'repository': ''},
    {'aihub_base_url': 'http://example.com/v1'}, {'aihub_base_url': 'https://u:secret@example.com/v1'},
    {'aihub_base_url': 'https://example.com/v1?api_key=secret'},
    {'aihub_base_url': 'https://example.com:bad/v1'}, {'aihub_model': 'model\nmalicious'},
    {'github_token': 'token\nattack'}, {'aihub_api_key': 'key\x00attack'},
    {'aihub_base_url': 'https://example.com/hub-key-secret'},
    {'aihub_model': 'github-token-secret'}, {'github_token': None},
])
def test_invalid_config_is_atomic(isolated, override):
    assert live_ui.handle('/api/live/config', config())[0] == 200
    before = live_ui.config_status()
    live_ui._sessions['pending'] = {'expires': float('inf')}
    code, result = live_ui.handle('/api/live/config', config(**override))
    assert code == 400 and result == {'error': 'invalid_configuration'}
    assert live_ui.config_status() == before
    assert 'pending' in live_ui._sessions


def test_busy_prevents_reconfiguration_and_check(isolated):
    assert live_ui._lock.acquire(blocking=False)
    try:
        assert live_ui.handle('/api/live/config', config())[0] == 409
        assert live_ui.handle('/api/live/check', {})[0] == 409
        assert live_ui.handle('/api/live/config/clear', {})[0] == 409
    finally:
        live_ui._lock.release()
    assert not live_ui.config_status()['GITHUB_TOKEN_vorhanden']


def test_read_only_connection_check_and_secret_hygiene(isolated, monkeypatch):
    assert live_ui.handle('/api/live/config', config())[0] == 200
    requests = []
    async def github(name, args):
        requests.append(('github', name, args))
        assert live_ui.os.environ['GITHUB_TOKEN'] == 'github-token-secret'
        return {'full_name': 'test-owner/test-repo', 'body': 'github-token-secret'}
    monkeypatch.setattr(live_github, '_request', github)
    class Client:
        def __init__(self, **kwargs):
            assert kwargs['follow_redirects'] is False and kwargs['trust_env'] is False
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def post(self, url, *, json, headers, follow_redirects):
            assert url == live_agent.DEFAULT_BASE_URL + '/chat/completions'
            assert headers['Authorization'] == 'Bearer hub-key-secret'
            assert 'github-token-secret' not in repr(json)
            assert follow_redirects is False
            requests.append(('aihub', json))
            return httpx.Response(200, json={'choices': [{'message': {'content': 'private hub result'}}]})
    monkeypatch.setattr(live_ui.httpx, 'AsyncClient', Client)
    code, result = live_ui.handle('/api/live/check', {})
    assert code == 200 and result['checks']['github']['ok'] and result['checks']['aihub']['ok']
    assert len(requests) == 2 and requests[0] == ('github', 'github_get_repo', {})
    for value in ('github-token-secret', 'hub-key-secret', 'private hub result'):
        assert value not in json.dumps(result)


def test_setup_endpoints_require_csrf_origin_and_valid_host(isolated):
    server = ThreadingHTTPServer(('127.0.0.1', 0), admin_ui.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            headers = {'Origin': url, 'X-Demo-Token': admin_ui.TOKEN}
            for path, payload in [('/api/live/config', config()), ('/api/live/config/clear', {}), ('/api/live/check', {})]:
                assert client.post(path, json=payload).status_code == 403
                assert client.post(path, json=payload, headers={**headers, 'Origin': 'https://evil.example'}).status_code == 403
                assert client.post(path, json=payload, headers={**headers, 'Host': 'evil.example'}).status_code == 403
            assert not live_ui.config_status()['GITHUB_TOKEN_vorhanden']
            reply = client.post('/api/live/config', json=config(), headers=headers)
            assert reply.status_code == 200
            assert 'github-token-secret' not in reply.text and 'hub-key-secret' not in reply.text
            assert 'github-token-secret' not in client.get('/api/live/status').text
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_setup_rejects_non_json_duplicate_keys_and_nonfinite_values(isolated):
    server = ThreadingHTTPServer(('127.0.0.1', 0), admin_ui.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            headers = {'Origin': url, 'X-Demo-Token': admin_ui.TOKEN}
            assert client.post('/api/live/config', content=json.dumps(config()), headers={**headers, 'Content-Type': 'text/plain'}).status_code == 400
            duplicate = b'{"repository":"x/y","repository":"x/z","github_token":"","aihub_api_key":"","aihub_base_url":"","aihub_model":""}'
            assert client.post('/api/live/config', content=duplicate, headers={**headers, 'Content-Type': 'application/json'}).status_code == 400
            assert client.post('/api/live/check', content=b'{"value":NaN}', headers={**headers, 'Content-Type': 'application/json'}).status_code == 400
            assert not live_ui.config_status()['GITHUB_TOKEN_vorhanden']
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_connection_check_handles_failure_without_exposing_details(isolated, monkeypatch):
    assert live_ui.handle('/api/live/config', config())[0] == 200
    async def failed(*args, **kwargs):
        raise live_github.GitHubError('authentication')
    monkeypatch.setattr(live_github, '_request', failed)
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def post(self, url, **kwargs):
            raise httpx.ReadTimeout('hub-key-secret sensitive traceback')
    monkeypatch.setattr(live_ui.httpx, 'AsyncClient', Client)
    code, result = live_ui.handle('/api/live/check', {})
    assert code == 200 and result['checks']['github']['error'] == 'authentication'
    assert result['checks']['aihub']['error'] == 'timeout'
    assert 'hub-key-secret' not in repr(result)
