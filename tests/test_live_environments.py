"""Offline persistence, restoration, access-control, and failure tests."""
import json
import copy
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer

import httpx
import pytest

import admin_ui
import live_environments
import live_ui


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv('LIVE_ENVIRONMENTS_DIR', str(tmp_path / 'data'))
    for key in live_ui._ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    live_ui._environment_state = {'active': None, 'environments': {}, 'revision': 0}
    live_ui._environment_error = False
    live_ui._sessions.clear()
    yield tmp_path
    live_ui._environment_state = {'active': None, 'environments': {}, 'revision': 0}
    live_ui._environment_error = False
    live_ui._sessions.clear()
    for key in live_ui._ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def setup(repo='owner/repo', github='github-secret-A', aihub='aihub-secret-A'):
    return {'repository': repo, 'github_token': github, 'aihub_api_key': aihub,
            'aihub_base_url': '', 'aihub_model': ''}


def call(action, name, **kw):
    return live_ui.handle('/api/live/environments/' + action, {'name': name, **kw})


def test_keys_are_scoped_and_persistent(isolated):
    assert call('save', 'alpha', setup=setup())[0] == 200
    assert call('activate', 'alpha')[0] == 200
    live_ui._sessions['old'] = {'expires': float('inf')}
    assert call('save', 'beta', setup=setup('owner/other', '', ''))[0] == 200
    assert call('activate', 'beta')[0] == 200
    assert 'GITHUB_TOKEN' not in os.environ and 'AIHUB_API_KEY' not in os.environ
    assert not live_ui._sessions
    assert call('save', 'beta', setup=setup('owner/other', 'github-secret-B', 'aihub-secret-B'))[0] == 200
    assert call('save', 'beta', setup=setup('owner/third', '', ''))[0] == 200
    assert os.environ['GITHUB_TOKEN'] == 'github-secret-B'
    assert call('activate', 'alpha')[0] == 200
    assert os.environ['GITHUB_TOKEN'] == 'github-secret-A'
    assert call('save', 'beta', setup=setup('owner/other', '', ''))[0] == 200
    assert call('activate', 'beta')[0] == 200
    assert os.environ['GITHUB_TOKEN'] == 'github-secret-B'
    code, status = live_ui.environments_status()
    assert code == 200 and status == {'environments': [{'name': 'alpha'}, {'name': 'beta'}], 'active': 'beta', 'credential_storage': 'plaintext'}
    assert 'secret' not in json.dumps(status)
    directory = isolated / 'data'
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / 'environments.json').stat().st_mode) == 0o600
    live_ui._sessions['old'] = {'expires': float('inf')}
    assert call('delete', 'beta')[0] == 200
    assert not live_ui._sessions and 'GITHUB_TOKEN' not in os.environ
    assert live_ui.environments_status()[1]['active'] is None


def test_restart_restores_and_legacy_config_deactivates(isolated):
    assert call('save', 'alpha', setup=setup())[0] == 200
    assert call('activate', 'alpha')[0] == 200
    env = os.environ.copy()
    env['GITHUB_TOKEN'] = 'other-token'
    result = subprocess.run([sys.executable, '-c',
        "import os, live_ui; print(live_ui.environments_status()[1]['active']); "
        "print(os.environ.get('GITHUB_REPOSITORY')); print(os.environ.get('GITHUB_TOKEN') == 'github-secret-A')"],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and result.stdout.splitlines() == ['alpha', 'owner/repo', 'True']
    assert 'github-secret-A' not in result.stdout + result.stderr
    assert live_ui.handle('/api/live/config', setup('owner/legacy', '', ''))[0] == 200
    assert live_ui.environments_status()[1]['active'] is None
    assert live_environments.read()['active'] is None


def test_corrupt_restore_blocks_use_and_never_overwrites(isolated):
    path = isolated / 'data'
    path.mkdir(mode=0o700)
    file = path / 'environments.json'
    file.write_text('{"bad": "private-secret"')
    file.chmod(0o600)
    before = file.read_bytes()
    os.environ['GITHUB_TOKEN'] = 'unrelated-token'
    live_ui._restore_environments()
    assert 'GITHUB_TOKEN' not in os.environ
    assert live_ui.environments_status()[0] == 503
    assert live_ui.config_status()['environment_error'] == 'environment_restore_failed'
    for action, data in [('save', {'setup': setup()}), ('activate', {}), ('delete', {})]:
        assert call(action, 'x', **data)[0] == 503
    assert live_ui.handle('/api/live/config', setup())[0] == 503
    assert live_ui.handle('/api/live/check', {})[0] == 503
    assert file.read_bytes() == before


def test_atomic_failure_blocks_and_keeps_old_file(isolated, monkeypatch):
    assert call('save', 'alpha', setup=setup())[0] == 200
    file = isolated / 'data' / 'environments.json'
    before = file.read_bytes()
    def fail(*a, **kw):
        raise OSError('secret failure')
    monkeypatch.setattr(live_environments.os, 'replace', fail)
    code, response = call('save', 'beta', setup=setup('owner/other', '', ''))
    assert code == 500 and response == {'error': 'environment_storage_failed'}
    assert file.read_bytes() == before
    assert {p.name for p in file.parent.iterdir()} == {'environments.json', '.lock'}
    assert call('activate', 'alpha')[0] == 503


def test_symlinks_and_unsafe_permissions_fail_closed(isolated, monkeypatch):
    real = isolated / 'real'
    real.mkdir(mode=0o700)
    (isolated / 'link').symlink_to(real, target_is_directory=True)
    monkeypatch.setenv('LIVE_ENVIRONMENTS_DIR', str(isolated / 'link' / 'data'))
    live_ui._restore_environments()
    assert live_ui.environments_status()[0] == 503
    assert not (real / 'data').exists()
    monkeypatch.setenv('LIVE_ENVIRONMENTS_DIR', str(real))
    real.chmod(0o755)
    live_ui._restore_environments()
    assert live_ui.environments_status()[0] == 503
    assert stat.S_IMODE(real.stat().st_mode) == 0o755
    real.chmod(0o700)
    target = isolated / 'target'
    target.write_text('do not touch')
    (real / 'environments.json').symlink_to(target)
    live_ui._restore_environments()
    assert live_ui.environments_status()[0] == 503
    assert target.read_text() == 'do not touch'


def test_busy_and_secret_metadata_rejected(isolated):
    assert call('save', 'alpha', setup=setup())[0] == 200
    assert call('save', 'github-secret-A', setup=setup('owner/other', '', ''))[0] == 400
    assert call('save', 'beta', setup=setup('owner/other', 'alpha', ''))[0] == 400
    assert live_ui._lock.acquire(False)
    try:
        assert call('activate', 'alpha')[0] == 409
        assert live_ui.environments_status()[0] == 409
    finally:
        live_ui._lock.release()


def test_http_routes_csrf_and_secret_hygiene(isolated):
    server = ThreadingHTTPServer(('127.0.0.1', 0), admin_ui.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            payload = {'name': 'alpha', 'setup': setup()}
            path = '/api/live/environments/save'
            headers = {'Origin': url, 'X-Demo-Token': admin_ui.TOKEN}
            assert client.post(path, json=payload).status_code == 403
            assert client.post(path, json=payload, headers={**headers, 'Origin': 'https://evil.example'}).status_code == 403
            assert client.post(path, json=payload, headers={**headers, 'Host': 'evil.example'}).status_code == 403
            response = client.post(path, json=payload, headers=headers)
            assert response.status_code == 200 and 'secret' not in response.text
            assert client.post('/api/live/environments/activate', json={'name': 'alpha'}, headers=headers).status_code == 200
            response = client.get('/api/live/environments')
            assert response.json()['active'] == 'alpha' and 'secret' not in response.text
            assert client.get('/api/live/environments', headers={'Host': 'evil.example'}).status_code == 403
            assert 'secret' not in client.get('/api/live/status').text
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_multiple_processes_serialize_reload_and_invalidate(isolated):
    assert call('save', 'one', setup=setup())[0] == 200
    assert call('activate', 'one')[0] == 200
    script = r'''
import json, sys
import live_ui, live_environments
print('ready', flush=True)
lock = None
for line in sys.stdin:
    command = line.strip()
    if command == 'save':
        code, _ = live_ui.handle('/api/live/environments/save', {'name': 'child', 'setup': {'repository':'owner/child', 'github_token':'child-dummy-token', 'aihub_api_key':'child-dummy-key', 'aihub_base_url':'', 'aihub_model':''}})
        print(code, flush=True)
    elif command == 'activate':
        code, _ = live_ui.handle('/api/live/environments/activate', {'name': 'child'})
        print(code, flush=True)
    elif command == 'activate-one':
        code, _ = live_ui.handle('/api/live/environments/activate', {'name': 'one'})
        print(code, flush=True)
    elif command == 'lock':
        lock = live_environments.acquire_lock()
        print('locked', flush=True)
    elif command == 'unlock':
        live_environments.release_lock(lock)
        print('unlocked', flush=True)
    elif command == 'quit':
        break
'''
    child = subprocess.Popen([sys.executable, '-u', '-c', script], cwd=Path(__file__).resolve().parents[1],
                             env=os.environ.copy(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    def run(command):
        child.stdin.write(command + '\n')
        child.stdin.flush()
        return child.stdout.readline().strip()
    try:
        assert child.stdout.readline().strip() == 'ready'
        # Child starts with the old snapshot; both changes must survive.
        assert call('save', 'parent', setup=setup('owner/parent', 'parent-dummy-token', 'parent-dummy-key'))[0] == 200
        assert run('save') == '200'
        assert [x['name'] for x in live_ui.environments_status()[1]['environments']] == ['child', 'one', 'parent']
        live_ui._sessions['old'] = {'expires': float('inf')}
        assert run('activate') == '200'
        assert live_ui.environments_status()[1]['active'] == 'child'
        assert os.environ['GITHUB_TOKEN'] == 'child-dummy-token'
        assert not live_ui._sessions
        live_ui._sessions['aba'] = {'expires': float('inf')}
        assert run('activate-one') == '200'
        assert run('activate') == '200'
        assert live_ui.environments_status()[1]['active'] == 'child'
        assert not live_ui._sessions
        assert run('lock') == 'locked'
        assert call('save', 'blocked', setup=setup('owner/blocked', '', ''))[0] == 409
        assert live_ui.environments_status()[0] == 409
        assert run('unlock') == 'unlocked'
        assert call('save', 'after', setup=setup('owner/after', '', ''))[0] == 200
        assert run('quit') == ''
        child.wait(timeout=5)
        assert child.returncode == 0, child.stderr.read()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        for stream in (child.stdin, child.stdout, child.stderr):
            stream.close()


def test_windows_storage_fails_closed(isolated, monkeypatch):
    monkeypatch.setattr(live_environments.os, 'name', 'nt')
    live_ui._restore_environments()
    assert live_ui.environments_status()[0] == 503
    assert call('save', 'x', setup=setup())[0] == 503


def test_invalid_saved_active_setup_blocks_restore(isolated):
    assert call('save', 'saved', setup=setup())[0] == 200
    assert call('activate', 'saved')[0] == 200
    file = isolated / 'data' / 'environments.json'
    data = json.loads(file.read_text())
    data['environments']['saved']['aihub_base_url'] = 'http://invalid.example'
    file.write_text(json.dumps(data))
    before = file.read_bytes()
    live_ui._restore_environments()
    assert live_ui.environments_status()[0] == 503
    assert not os.environ.get('GITHUB_TOKEN')
    assert call('save', 'new', setup=setup())[0] == 503
    assert file.read_bytes() == before


def test_new_remote_secret_rechecked_after_sync(isolated, monkeypatch):
    result = subprocess.run([sys.executable, '-c', '''
import live_ui
setup = {'repository': 'owner/remote', 'github_token': 'inactive-dummy-token',
         'aihub_api_key': 'inactive-dummy-key', 'aihub_base_url': '', 'aihub_model': ''}
assert live_ui.handle('/api/live/environments/save', {'name': 'remote', 'setup': setup})[0] == 200
'''], cwd=Path(__file__).resolve().parents[1], env=os.environ.copy(), capture_output=True, text=True, timeout=10)
    assert result.returncode == 0
    assert 'inactive-dummy-token' not in live_ui._secrets()
    async def forbidden(*args, **kwargs):
        raise AssertionError('provider dispatch must not occur')
    monkeypatch.setattr(live_ui, '_step', forbidden)
    code, result = live_ui.handle('/api/live/start', {'variant': 'hybrid', 'prompt': 'inactive-dummy-token'})
    assert code == 400 and result['error'] == 'invalid_request'
    assert 'inactive-dummy-token' not in repr(result)


def test_provider_blocks_inactive_secret_in_github_result(isolated, monkeypatch):
    import live_github
    assert call('save', 'inactive', setup=setup('owner/inactive', 'inactive-dummy-token', 'inactive-dummy-key'))[0] == 200
    assert call('save', 'active', setup=setup('owner/active', 'active-dummy-token', 'active-dummy-key'))[0] == 200
    assert call('activate', 'active')[0] == 200
    assert 'inactive-dummy-token' not in os.environ.values()
    requests = []
    class Orchestrator:
        def __init__(self, *args): self.events = []
        async def discover(self): return ['github_get_repo']
        async def invoke(self, name, args, **kwargs):
            return {'tool_id': name, 'status': 'ok', 'result': {'body': 'inactive-dummy-token'}}
        async def close(self): pass
    class Client:
        def __init__(self, **kwargs): pass
        async def post(self, url, *, json, headers, follow_redirects):
            requests.append(copy.deepcopy(json))
            return httpx.Response(200, json={'choices': [{'finish_reason': 'tool_calls', 'message': {
                'tool_calls': [{'id': 'call-1', 'type': 'function', 'function': {'name': 'github_get_repo', 'arguments': '{}'}}]}}]},
                request=httpx.Request('POST', url))
        async def aclose(self): pass
    monkeypatch.setattr(live_ui, 'LiveOrchestrator', Orchestrator)
    monkeypatch.setattr(live_github, 'make_executors', lambda variant: {})
    monkeypatch.setattr(live_ui.httpx, 'AsyncClient', Client)
    code, result = live_ui.handle('/api/live/start', {'variant': 'hybrid', 'prompt': 'read repository'})
    assert code == 200 and result['status'] == 'error'
    assert len(requests) == 1 and 'inactive-dummy-token' not in repr(requests)
    assert 'inactive-dummy-token' not in repr(result)
    assert 'inactive-dummy-token' not in os.environ.values()


def test_busy_at_startup_retries_and_restores(isolated):
    assert call('save', 'one', setup=setup())[0] == 200
    assert call('activate', 'one')[0] == 200
    lock = live_environments.acquire_lock()
    script = r'''
import sys, os, live_ui
print(live_ui.environments_status()[0], flush=True)
sys.stdin.readline()
code, data = live_ui.environments_status()
print(code, data.get('active'), os.environ.get('GITHUB_TOKEN') == 'github-secret-A', flush=True)
'''
    child = subprocess.Popen([sys.executable, '-u', '-c', script], cwd=Path(__file__).resolve().parents[1],
                             env=os.environ.copy(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == '409'
        live_environments.release_lock(lock)
        lock = None
        child.stdin.write('\n')
        child.stdin.flush()
        assert child.stdout.readline().strip() == '200 one True'
        child.wait(timeout=5)
        assert child.returncode == 0, child.stderr.read()
    finally:
        if lock is not None:
            live_environments.release_lock(lock)
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        for stream in (child.stdin, child.stdout, child.stderr): stream.close()


def test_parallel_http_status_reads_wait_briefly(isolated, monkeypatch):
    import time
    original = live_ui._sync_environments
    def slow_sync():
        time.sleep(0.1)
        return original()
    monkeypatch.setattr(live_ui, '_sync_environments', slow_sync)
    server = ThreadingHTTPServer(('127.0.0.1', 0), admin_ui.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    barrier = threading.Barrier(3)
    responses = []
    def get(path):
        with httpx.Client(trust_env=False) as client:
            barrier.wait()
            responses.append(client.get(url + path).status_code)
    workers = [threading.Thread(target=get, args=(path,)) for path in ('/api/live/status', '/api/live/environments')]
    try:
        for worker in workers: worker.start()
        barrier.wait()
        for worker in workers: worker.join(3)
        assert sorted(responses) == [200, 200]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
