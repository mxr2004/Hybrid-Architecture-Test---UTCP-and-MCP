"""End-to-end coverage of local UI, policy gate and launcher lifecycle."""
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def ready(url, process):
    deadline = time.monotonic() + 15
    with httpx.Client(trust_env=False) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(f'launcher exited: {process.returncode}')
            try:
                response = client.get(url)
                if response.status_code == 200:
                    return response
            except httpx.HTTPError:
                time.sleep(.1)
    raise AssertionError('launcher not ready')


def csrf_token(page):
    # The React bundle uses a meta bootstrap; the legacy fallback uses a const.
    match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', page)
    if match:
        return match.group(1)
    return page.split("const token = '")[1].split("'")[0]


def test_launcher_ui_and_shutdown():
    api_port, ui_port = free_port(), free_port()
    while api_port == ui_port:
        ui_port = free_port()
    url = f'http://127.0.0.1:{ui_port}'
    process = subprocess.Popen([sys.executable, str(ROOT / 'start.py'), '--skip-install', '--no-browser', '--api-port', str(api_port), '--ui-port', str(ui_port)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        page = ready(url + '/', process).text
        token = csrf_token(page)
        with httpx.Client(base_url=url, trust_env=False, timeout=40) as client:
            request = {'variant': 'hybrid', 'scenario': 'controlled', 'approve': False}
            headers = {'Origin': url, 'X-Demo-Token': token}
            assert client.post('/api/run', json=request).status_code == 403
            assert client.post('/api/run', json=request, headers={**headers, 'Origin': 'http://evil.example'}).status_code == 403
            assert client.get('/', headers={'Host': 'evil.example'}).status_code == 403
            assert client.post('/api/run', json={**request, 'scenario': 'bad'}, headers=headers).status_code == 400
            rejected = client.post('/api/run', json=request, headers=headers).json()
            assert rejected['exit_code'] == 1
            assert rejected['results'][0]['error'] == 'not_authorized'
            assert client.get('/api/state').json()['data']['item']['status'] == 'pending'
            approved = client.post('/api/run', json={**request, 'approve': True}, headers=headers).json()
            assert approved['exit_code'] == 0
            assert approved['results'][0]['path'] == 'mcp'
            assert client.get('/api/state').json()['data']['item']['status'] == 'approved'
            read = client.post('/api/run', json={'variant': 'hybrid', 'scenario': 'read', 'approve': False}, headers=headers).json()
            assert read['results'][0]['path'] == 'utcp'
            assert read['results'][0]['result']['item']['status'] == 'approved'
    finally:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=10)
    assert process.returncode == 0
    for port in (api_port, ui_port):
        with socket.socket() as sock:
            assert sock.connect_ex(('127.0.0.1', port)) != 0


def test_launcher_rejects_occupied_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        result = subprocess.run([sys.executable, str(ROOT / 'start.py'), '--skip-install', '--no-browser', '--api-port', str(port)], cwd=ROOT, capture_output=True, text=True, timeout=10)
        assert result.returncode == 1
        assert 'nicht verfügbar' in result.stderr


def test_setup_is_process_local_and_disappears_after_restart():
    import os
    env = os.environ.copy()
    for name in ('GITHUB_REPOSITORY', 'GITHUB_TOKEN', 'AIHUB_API_KEY', 'AIHUB_BASE_URL', 'AIHUB_MODEL'):
        env.pop(name, None)
    def run_ui():
        api_port, ui_port = free_port(), free_port()
        while api_port == ui_port:
            ui_port = free_port()
        url = f'http://127.0.0.1:{ui_port}'
        process = subprocess.Popen([sys.executable, str(ROOT / 'start.py'), '--skip-install', '--no-browser',
                                    '--api-port', str(api_port), '--ui-port', str(ui_port)],
                                   cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        page = ready(url + '/', process).text
        return process, url, csrf_token(page)
    process, url, token = run_ui()
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            body = {'repository': 'test-owner/test-repo', 'github_token': 'dummy-github-token',
                    'aihub_api_key': 'dummy-aihub-key', 'aihub_base_url': '', 'aihub_model': ''}
            response = client.post('/api/live/config', json=body, headers={'Origin': url, 'X-Demo-Token': token})
            assert response.status_code == 200
            assert 'dummy-github-token' not in response.text and 'dummy-aihub-key' not in response.text
            status = client.get('/api/live/status')
            assert status.json()['GITHUB_TOKEN_vorhanden'] is True
            assert 'dummy-github-token' not in status.text and 'dummy-aihub-key' not in status.text
    finally:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=10)
    process, url, _ = run_ui()
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            status = client.get('/api/live/status').json()
            assert not status['GITHUB_TOKEN_vorhanden'] and not status['AIHUB_API_KEY_vorhanden']
            assert status['settings']['repository'] == ''
    finally:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=10)
