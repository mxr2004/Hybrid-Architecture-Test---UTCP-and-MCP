"""Local-only admin/debug UI for the demo; not a production admin interface."""
from __future__ import annotations

import argparse
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html.parser import HTMLParser
from urllib.parse import urlsplit
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
FRONTEND_DIST = ROOT / 'dashboard' / 'dist'
TOKEN = secrets.token_urlsafe(32)
VARIANTS = {'hybrid', 'mcp', 'utcp'}
SCENARIOS = {'read', 'controlled', 'mixed', 'invalid', 'auth', 'timeout'}

# Restore before serving any requests, not on first live API access.
import live_ui


def _unique_pairs(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError('duplicate JSON key')
        data[key] = value
    return data


def _reject_constant(_value):
    raise ValueError('invalid JSON number')


class _FrontendAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []
        self.scripts = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script':
            self.scripts += 1
            self.assets.append((attrs.get('src', ''), '.js'))
        elif tag == 'link' and 'stylesheet' in attrs.get('rel', '').lower().split():
            self.assets.append((attrs.get('href', ''), '.css'))


def _frontend_html():
    """Use the bundle only if its CSRF slot and referenced entry assets exist."""
    try:
        html = (FRONTEND_DIST / 'index.html').read_text(encoding='utf-8')
        if '__CSRF_TOKEN__' not in html:
            return None
        parser = _FrontendAssets()
        parser.feed(html)
        if not parser.scripts:
            return None
        root = (FRONTEND_DIST / 'assets').resolve()
        for url, suffix in parser.assets:
            if not re.fullmatch(r'/assets/[A-Za-z0-9_.-]+', url):
                return None
            file = (root / url.removeprefix('/assets/')).resolve()
            if file.parent != root or file.suffix != suffix or not file.is_file() or file.stat().st_size == 0:
                return None
        return html
    except (OSError, UnicodeDecodeError, ValueError):
        return None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def send(self, status: int, data: bytes, content_type: str, *, bundled: bool = False):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if bundled:
            csp = "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; img-src 'self' data:; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        else:
            csp = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        self.send_header('Content-Security-Policy', csp)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json_response(self, status: int, data: dict):
        self.send(status, json.dumps(data, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

    def valid_host(self):
        return self.headers.get('Host') in {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}

    def do_GET(self):
        if not self.valid_host():
            self.json_response(403, {'error': 'invalid_host'})
            return
        path = urlsplit(self.path).path
        if path == '/':
            page = _frontend_html()
            bundled = page is not None
            if not bundled:
                page = (ROOT / 'admin_ui.html').read_text(encoding='utf-8')
            self.send(200, page.replace('__CSRF_TOKEN__', TOKEN).encode(), 'text/html; charset=utf-8', bundled=bundled)
        elif path.startswith('/assets/'):
            # Only direct, fingerprinted build assets; no source maps, traversal,
            # project files, directory listings or cross-origin fallback.
            name = path.removeprefix('/assets/')
            suffixes = {'.js': 'application/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
                        '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.png': 'image/png', '.webp': 'image/webp'}
            root = (FRONTEND_DIST / 'assets').resolve()
            file = (root / name).resolve()
            if (not re.fullmatch(r'[A-Za-z0-9_.-]+', name) or file.parent != root
                    or file.suffix not in suffixes or not file.is_file()):
                self.json_response(404, {'error': 'not_found'})
                return
            try:
                self.send(200, file.read_bytes(), suffixes[file.suffix], bundled=True)
            except OSError:
                self.json_response(404, {'error': 'not_found'})
        elif path == '/api/live/environments':
            status, data = live_ui.environments_status()
            self.json_response(status, data)
        elif path == '/api/live/activity':
            status, data = live_ui.activity()
            self.json_response(status, data)
        elif path == '/api/live/status':
            status, data = live_ui.status()
            self.json_response(status, data)
        elif path == '/api/state':
            try:
                url = os.environ.get('DEMO_API_URL', 'http://127.0.0.1:8765') + '/items/A-100'
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(url, timeout=2) as response:
                    state = json.load(response)
                self.json_response(200, {'api': 'online', 'data': state})
            except (OSError, ValueError, urllib.error.URLError):
                self.json_response(503, {'api': 'offline'})
        else:
            self.json_response(404, {'error': 'not_found'})

    def do_POST(self):
        path = urlsplit(self.path).path
        if not self.valid_host() or path not in {'/api/run', '/api/live/start', '/api/live/continue', '/api/live/approve', '/api/live/benchmark', '/api/live/benchmark/scenarios', '/api/live/benchmark/explain', '/api/live/config', '/api/live/config/clear', '/api/live/check', '/api/live/environments/save', '/api/live/environments/activate', '/api/live/environments/delete'}:
            self.json_response(403, {'error': 'forbidden'})
            return
        origin = self.headers.get('Origin', '')
        expected_origin = 'http://' + self.headers['Host']
        if origin != expected_origin or not hmac.compare_digest(self.headers.get('X-Demo-Token', ''), TOKEN):
            self.json_response(403, {'error': 'forbidden'})
            return
        try:
            if self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/json':
                raise ValueError
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 16384:
                raise ValueError
            request = json.loads(self.rfile.read(length), object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
            if not isinstance(request, dict):
                raise ValueError
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            self.json_response(400, {'error': 'invalid_request'})
            return
        if path != '/api/run':
            import live_ui
            status, response = live_ui.handle(path, request)
            self.json_response(status, response)
            return
        try:
            if set(request) != {'variant', 'scenario', 'approve'}:
                raise ValueError
            variant, scenario, approve = request['variant'], request['scenario'], request['approve']
            if not isinstance(variant, str) or variant not in VARIANTS or not isinstance(scenario, str) or scenario not in SCENARIOS or type(approve) is not bool:
                raise ValueError
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            self.json_response(400, {'error': 'invalid_request'})
            return
        command = [sys.executable, str(ROOT / 'demo.py'), '--variant', variant, '--scenario', scenario]
        if approve:
            command.append('--approve')
        try:
            import live_ui
            with live_ui._config_lock:
                demo_env = {key: value for key, value in os.environ.items()
                            if key not in {'GITHUB_TOKEN', 'GH_TOKEN', 'AIHUB_API_KEY'}}
            result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=45, env=demo_env)
            lines = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
            if result.returncode and not lines:
                self.json_response(500, {'error': 'execution_failed', 'exit_code': result.returncode})
                return
            self.json_response(200, {'exit_code': result.returncode, 'results': lines})
        except subprocess.TimeoutExpired:
            self.json_response(504, {'error': 'execution_timeout', 'message': 'Ausführung abgebrochen; Zustand vor erneutem Versuch prüfen.'})
        except (OSError, ValueError):
            self.json_response(500, {'error': 'execution_failed'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.daemon_threads = True
    print(f'Admin-/Debug-UI läuft auf http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
