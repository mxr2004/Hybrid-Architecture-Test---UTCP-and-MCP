"""Production React assets remain local, bounded and under the existing CSRF gate."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading

import httpx
import pytest

import admin_ui


@pytest.fixture
def server(tmp_path, monkeypatch):
    root = tmp_path / 'dist'
    assets = root / 'assets'
    assets.mkdir(parents=True)
    (root / 'index.html').write_text('<html><head><meta name="csrf-token" content="__CSRF_TOKEN__"><script type="module" src="/assets/app-A1.js"></script></head><body><div id="root"></div></body></html>')
    (assets / 'app-A1.js').write_text('export const ok = true;')
    (assets / 'app-A1.css').write_text('body { color: red; }')
    (assets / 'secret.js.map').write_text('no source maps')
    (tmp_path / 'outside.js').write_text('outside')
    (assets / 'link.js').symlink_to(tmp_path / 'outside.js')
    monkeypatch.setattr(admin_ui, 'FRONTEND_DIST', root)
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), admin_ui.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{httpd.server_port}'
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_root_dynamic_token_and_strict_csp(server):
    with httpx.Client(base_url=server, trust_env=False) as client:
        response = client.get('/')
        assert response.status_code == 200
        assert '__CSRF_TOKEN__' not in response.text
        assert f'content="{admin_ui.TOKEN}"' in response.text
        csp = response.headers['content-security-policy']
        assert "script-src 'self'" in csp and "script-src 'unsafe-inline'" not in csp
        assert "connect-src 'self'" in csp and "frame-ancestors 'none'" in csp
        assert response.headers['cache-control'] == 'no-store'
        assert client.get('/', headers={'Host': 'evil.example'}).status_code == 403


def test_only_expected_local_assets(server):
    with httpx.Client(base_url=server, trust_env=False) as client:
        js = client.get('/assets/app-A1.js')
        css = client.get('/assets/app-A1.css')
        assert js.status_code == 200 and js.headers['content-type'].startswith('application/javascript')
        assert css.status_code == 200 and css.headers['content-type'].startswith('text/css')
        assert js.headers['x-content-type-options'] == 'nosniff'
        for path in ['/assets/secret.js.map', '/assets/link.js', '/assets/%2e%2e%2foutside.js',
                     '/assets/none.js', '/assets/', '/api/unknown']:
            assert client.get(path).status_code == 404
        assert client.get('/assets/app-A1.js', headers={'Host': 'evil.example'}).status_code == 403


def test_incomplete_bundle_falls_back_to_legacy(server, monkeypatch, tmp_path):
    (admin_ui.FRONTEND_DIST / 'index.html').write_text('<html>no csrf slot</html>')
    with httpx.Client(base_url=server, trust_env=False) as client:
        response = client.get('/')
        assert response.status_code == 200 and "const token = '" in response.text


def test_post_csrf_still_required(server):
    with httpx.Client(base_url=server, trust_env=False) as client:
        payload = {'variant': 'hybrid', 'prompt': ''}
        assert client.post('/api/live/start', json=payload).status_code == 403
        assert client.post('/api/live/start', json=payload, headers={'Origin': 'https://evil.test', 'X-Demo-Token': admin_ui.TOKEN}).status_code == 403
        valid = client.post('/api/live/start', json=payload, headers={'Origin': server, 'X-Demo-Token': admin_ui.TOKEN})
        assert valid.status_code == 400 and valid.json()['error'] == 'invalid_request'


def test_missing_referenced_asset_falls_back_to_legacy(server):
    (admin_ui.FRONTEND_DIST / 'assets' / 'app-A1.js').unlink()
    with httpx.Client(base_url=server, trust_env=False) as client:
        response = client.get('/')
        assert response.status_code == 200 and "const token = '" in response.text
        assert "script-src 'unsafe-inline'" in response.headers['content-security-policy']


def test_missing_referenced_stylesheet_falls_back(server):
    index = admin_ui.FRONTEND_DIST / 'index.html'
    index.write_text(index.read_text().replace('</head>', '<link rel="stylesheet" href="/assets/missing.css"></head>'))
    with httpx.Client(base_url=server, trust_env=False) as client:
        assert "const token = '" in client.get('/').text
