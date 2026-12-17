"""Local, in-memory live UI boundary.

Gate provides a fail-closed write boundary around LiveOrchestrator; discovery
returns the available tool names to the agent.
Sessions are process-local, expire after ten minutes and are rotated after
*every* step. Restart invalidates them; this is not a multi-process service.
No timeout/exception/disconnect is retried. An interrupted GitHub write may
have succeeded; inspect GitHub before starting a new session.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
import os
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

import httpx

from live_activity import FEED
from live_orchestrator import LiveOrchestrator, VALIDATORS

TTL = 600
MAX_SESSIONS = 100
_sessions = {}
_lock = threading.Lock()  # Exclusive across agent steps, checks, setup and benchmark.
_config_lock = threading.RLock()  # Atomic settings snapshots for status and demo subprocess.


def _secrets():
    values = {v for k, v in os.environ.items() if v and (k.upper().endswith(
        ('_API_KEY', '_TOKEN', '_SECRET', '_PASSWORD')) or k.upper() in ('GH_TOKEN', 'API_KEY'))}
    for setup in globals().get('_environment_state', {}).get('environments', {}).values():
        values.update(setup.get(k, '') for k in ('github_token', 'aihub_api_key'))
    return values - {''}


def _scrub(value):
    if isinstance(value, str):
        for secret in sorted(_secrets(), key=len, reverse=True):
            value = value.replace(secret, '[REDACTED]')
        return value
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    if isinstance(value, dict):
        return {_scrub(str(k)): _scrub(v) for k, v in value.items()}
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return '[unavailable]'


def config_status():
    # Credentials are never returned, not even masked values or prefixes.
    from live_agent import DEFAULT_BASE_URL, DEFAULT_MODEL
    with _config_lock:
        settings = {'repository': os.environ.get('GITHUB_REPOSITORY', ''),
                    'aihub_base_url': os.environ.get('AIHUB_BASE_URL') or DEFAULT_BASE_URL,
                    'aihub_model': os.environ.get('AIHUB_MODEL') or DEFAULT_MODEL}
        return {'GITHUB_REPOSITORY_vorhanden': bool(os.environ.get('GITHUB_REPOSITORY')),
                'GITHUB_TOKEN_vorhanden': bool(os.environ.get('GITHUB_TOKEN')),
                'AIHUB_API_KEY_vorhanden': bool(os.environ.get('AIHUB_API_KEY')),
                'AIHUB_BASE_URL': 'Umgebungsvariable' if os.environ.get('AIHUB_BASE_URL') else 'Standard',
                'AIHUB_MODEL': 'Umgebungsvariable' if os.environ.get('AIHUB_MODEL') else 'Standard',
                'settings': _scrub(settings),
                **({'environment_error': 'environment_restore_failed'} if _environment_error else {})}


def _validated_settings(request, *, preserve_current=True):
    """Validate the entire new configuration before touching process state."""
    from live_agent import DEFAULT_BASE_URL, DEFAULT_MODEL
    keys = {'repository', 'github_token', 'aihub_api_key', 'aihub_base_url', 'aihub_model'}
    if set(request) != keys or any(not isinstance(request[k], str) for k in keys):
        raise ValueError('invalid configuration')
    repo = request['repository'].strip()
    if (len(repo) > 140 or not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', repo, re.ASCII)
            or repo.split('/')[1] in ('.', '..')):
        raise ValueError('invalid repository')
    url = (request['aihub_base_url'].strip() or DEFAULT_BASE_URL).rstrip('/')
    model = request['aihub_model'].strip() or DEFAULT_MODEL
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        raise ValueError('invalid ai hub url') from None
    if (len(url) > 1000 or parsed.scheme != 'https' or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or any(c.isspace() or ord(c) < 32 for c in url)):
        raise ValueError('invalid ai hub url')
    if not re.fullmatch(r'[A-Za-z0-9._:/-]{1,200}', model, re.ASCII):
        raise ValueError('invalid model')
    github_token = request['github_token'] or (os.environ.get('GITHUB_TOKEN', '') if preserve_current else '')
    aihub_key = request['aihub_api_key'] or (os.environ.get('AIHUB_API_KEY', '') if preserve_current else '')
    for value in (github_token, aihub_key):
        if len(value) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in value):
            raise ValueError('invalid credential')
    # Never put either token in configuration that can be reflected or sent in
    # the URL/model, including when a token is being replaced in this request.
    known = _secrets() | {x for x in (github_token, aihub_key) if x}
    if any(secret in part for secret in known for part in (repo, url, model)):
        raise ValueError('credential in configuration')
    return {'GITHUB_REPOSITORY': repo, 'GITHUB_TOKEN': github_token,
            'AIHUB_API_KEY': aihub_key, 'AIHUB_BASE_URL': url, 'AIHUB_MODEL': model}


async def _check_connections():
    """Explicit online check: one GitHub GET and one AI-Hub chat completion."""
    from live_agent import _url_and_key
    from live_github import GitHubError, _request
    result = {}
    started = time.perf_counter_ns()
    try:
        data = await _request('github_get_repo', {})
        ok = isinstance(data, dict) and data.get('full_name', '').lower() == _repo().lower()
        result['github'] = {'ok': ok, 'error': None if ok else 'unexpected_repository'}
    except GitHubError as exc:
        result['github'] = {'ok': False, 'error': exc.category}
    except Exception:
        result['github'] = {'ok': False, 'error': 'unavailable'}
    result['github']['duration_ms'] = (time.perf_counter_ns() - started) / 1_000_000
    started = time.perf_counter_ns()
    try:
        url, key, model = _url_and_key()
        # No GitHub data, tokens or untrusted input are sent in the prompt.
        payload = {'model': model, 'messages': [{'role': 'user', 'content': 'Antworte nur mit OK.'}]}
        if _scrub(payload) != payload or _scrub(url) != url:
            raise ValueError('credential in endpoint or model')
        transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False)
        async with httpx.AsyncClient(transport=transport, timeout=30, trust_env=False, follow_redirects=False) as client:
            response = await client.post(url, json=payload, headers={'Authorization': 'Bearer ' + key}, follow_redirects=False)
        if response.status_code in (401, 403):
            result['aihub'] = {'ok': False, 'error': 'authentication'}
        elif not 200 <= response.status_code < 300:
            result['aihub'] = {'ok': False, 'error': 'provider_error'}
        else:
            data = response.json()
            choices = data.get('choices') if isinstance(data, dict) else None
            ok = isinstance(choices, list) and bool(choices) and isinstance(choices[0], dict) and isinstance(choices[0].get('message'), dict)
            result['aihub'] = {'ok': ok, 'error': None if ok else 'invalid_response'}
    except httpx.TimeoutException:
        result['aihub'] = {'ok': False, 'error': 'timeout'}
    except (ValueError, httpx.HTTPError):
        result['aihub'] = {'ok': False, 'error': 'unavailable_or_invalid_configuration'}
    except Exception:
        result['aihub'] = {'ok': False, 'error': 'unavailable'}
    result['aihub']['duration_ms'] = (time.perf_counter_ns() - started) / 1_000_000
    return result


def _repo():
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if (not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', repo, re.ASCII)
            or repo.split('/')[1] in ('.', '..') or _scrub(repo) != repo):
        raise ValueError('invalid repository')
    return repo


def _proposal(state, repo):
    pending = state.get('pending')
    if state.get('status') != 'pending' or not isinstance(pending, dict):
        raise ValueError('invalid pending')
    if set(pending) != {'id', 'name', 'arguments'} or pending['name'] != 'github_create_issue':
        raise ValueError('invalid pending')
    if not isinstance(pending['id'], str) or not 0 < len(pending['id']) <= 256:
        raise ValueError('invalid pending')
    args = pending['arguments']
    if not isinstance(args, dict) or not VALIDATORS['github_create_issue'].is_valid(args):
        raise ValueError('invalid pending')
    if _scrub(pending) != pending:
        raise ValueError('secret in pending')
    return {'repository': repo, 'title': args['title'], 'body': args['body']}


class Gate:
    """Fail-closed write boundary independent of the agent's approval logic."""
    def __init__(self, orch, repo, permitted=None):
        self.orch, self.repo = orch, repo
        self.permitted = copy.deepcopy(permitted)
        self.events = []
        self.write_failed = False

    async def discover(self):
        return await self.orch.discover()

    async def invoke(self, name, arguments, *, approved=False):
        if name == 'github_create_issue':
            valid = (self.permitted is not None and approved is True and
                     arguments == self.permitted and os.environ.get('GITHUB_REPOSITORY', '') == self.repo)
            self.permitted = None  # consume before any await, including failures
            if not valid:
                return {'tool_id': name, 'path': None, 'status': 'error', 'error': 'not_authorized'}
        elif name not in ('github_get_repo', 'github_get_issue'):
            return {'tool_id': 'unknown', 'path': None, 'status': 'error', 'error': 'unknown_tool'}
        result = await self.orch.invoke(name, arguments, approved=(name == 'github_create_issue'))
        if name == 'github_create_issue' and (not isinstance(result, dict) or result.get('status') != 'ok'):
            self.write_failed = True
        self.events.append(copy.deepcopy(result))
        return result


async def _step(session, approved):
    import live_agent
    from live_github import make_executors
    orch = LiveOrchestrator(make_executors(session['variant']), session['variant'])
    gate = Gate(orch, session['repo'], session['snapshot']['arguments'] if approved else None)
    try:
        state = await live_agent.advance(session['state'], gate, approve_pending=approved, known_secrets=_secrets())
        if not isinstance(state, dict):
            raise ValueError('invalid state')
        session['state'] = state
        return gate.events, list(orch.events), gate.write_failed
    finally:
        await orch.close()


def _llm_metrics(state):
    # Only timing and HTTP status, never the request or response payload.
    raw = state.get('llm_metrics', [])
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        duration, status = item.get('duration_ms'), item.get('http_status')
        if type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0:
            continue
        if status is not None and (type(status) is not int or not 100 <= status <= 599):
            continue
        result.append({'duration_ms': duration, 'http_status': status})
    return result


def _present(session, results, events):
    state = session['state']
    status = state.get('status')
    out = {'status': status, 'results': _scrub(results), 'tool_events': _scrub(events),
           'llm_metrics': _llm_metrics(state)}
    if status == 'pending':
        out['pending'] = _proposal(state, session['repo'])
        session['snapshot'] = copy.deepcopy(state['pending'])
    elif status == 'completed':
        out['answer'] = _scrub(state.get('answer'))
    elif status == 'error':
        # Never propagate arbitrary provider errors.
        out['error'] = 'agent_failed'
    elif status not in ('ready',):
        raise ValueError('invalid state')
    if status in ('pending', 'ready'):
        session['expires'] = time.monotonic() + TTL
        sid = secrets.token_urlsafe(32)
        _sessions[sid] = session
        out['session_id'] = sid
    return out


# State is loaded once at process startup. A failed restore is deliberately sticky:
# no operation may overwrite the store or use a potentially unrelated configuration.
_environment_state = {'active': None, 'environments': {}, 'revision': 0}
_environment_error = False
_SETUP_FIELDS = {'repository', 'github_token', 'aihub_api_key', 'aihub_base_url', 'aihub_model'}
_ENV_KEYS = ('GITHUB_REPOSITORY', 'GITHUB_TOKEN', 'AIHUB_API_KEY', 'AIHUB_BASE_URL', 'AIHUB_MODEL')
# Process-local only; a restart removes the report and its identifier.
_benchmark = None


def _invalidate_benchmark():
    global _benchmark
    _benchmark = None


def _configuration_fingerprint():
    values = [os.environ.get(key, '') for key in _ENV_KEYS]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).digest()


def _apply(values):
    with _config_lock:
        for key in _ENV_KEYS:
            if values.get(key):
                os.environ[key] = values[key]
            else:
                os.environ.pop(key, None)
        _sessions.clear()
        _invalidate_benchmark()


def _valid_name(name):
    return isinstance(name, str) and name == name.strip() and 0 < len(name) <= 128 and all(ord(c) >= 32 and ord(c) != 127 for c in name)


def _check_state(data):
    if not isinstance(data, dict) or set(data) != {'active', 'environments', 'revision'} or not isinstance(data['environments'], dict) or type(data['revision']) is not int or data['revision'] < 0:
        raise ValueError('invalid state')
    envs = data['environments']
    if len(envs) > 1000 or (data['active'] is not None and data['active'] not in envs):
        raise ValueError('invalid state')
    credentials = _secrets()
    for name, setup in envs.items():
        if not _valid_name(name) or not isinstance(setup, dict) or set(setup) != _SETUP_FIELDS:
            raise ValueError('invalid state')
        _validated_settings(setup, preserve_current=False)
        credentials.update(setup[k] for k in ('github_token', 'aihub_api_key') if setup[k])
    # Do not disclose any persisted secret via a name or another setup's metadata.
    if any(secret in part for secret in credentials for name, setup in envs.items()
           for part in (name, setup['repository'], setup['aihub_base_url'], setup['aihub_model'])):
        raise ValueError('credential in metadata')


def _sync_environments():
    """Caller holds the process and OS locks. Reload after external updates."""
    global _environment_state, _environment_error
    import live_environments
    try:
        state = live_environments.read()
        _check_state(state)
        old = _environment_state
        old_active, new_active = old['active'], state['active']
        if old['revision'] != state['revision']:
            _sessions.clear()  # even an external A→B→A change invalidates proposals
            _invalidate_benchmark()
        if (old_active != new_active or (new_active is not None and
                old['environments'].get(new_active) != state['environments'].get(new_active))):
            if new_active is None:
                _apply({})
            else:
                _apply(_validated_settings(state['environments'][new_active], preserve_current=False))
        _environment_state = state
        return True
    except Exception:
        _environment_error = True
        _apply({})
        return False


def _restore_environments():
    global _environment_state, _environment_error
    import live_environments
    try:
        fd = live_environments.acquire_lock()
        try:
            state = live_environments.read()
            _check_state(state)
            if state['active'] is not None:
                _apply(_validated_settings(state['environments'][state['active']], preserve_current=False))
            _environment_state = state
            _environment_error = False
        finally:
            live_environments.release_lock(fd)
    except BlockingIOError:
        # Busy at startup is transient. Every public operation synchronizes
        # under the OS lock before using configuration or returning status.
        _environment_error = False
        _sessions.clear()
    except Exception:
        _environment_error = True
        _apply({})


def _acquire_store():
    global _environment_error
    import live_environments
    try:
        return live_environments.acquire_lock(), None
    except BlockingIOError:
        return None, (409, {'error': 'busy'})
    except Exception:
        _environment_error = True
        _apply({})
        return None, (503, {'error': 'environment_restore_failed'})


def _release_store(fd):
    import live_environments
    live_environments.release_lock(fd)


def _persist(state):
    global _environment_state, _environment_error
    import live_environments
    try:
        state['revision'] = _environment_state['revision'] + 1
        live_environments.write(state)
    except Exception:
        # A failure after rename is ambiguous. Block all further use and writes.
        _environment_error = True
        _apply({})
        return False
    _environment_state = state
    _invalidate_benchmark()
    return True


def _status_common(environments):
    # Parallel read-only status requests may briefly overlap; live actions
    # still take precedence and are never waited on indefinitely.
    deadline = time.monotonic() + 1.0
    if not _lock.acquire(timeout=1.0):
        return 409, {'error': 'busy'}
    fd = None
    try:
        if _environment_error:
            if environments:
                return 503, {'error': 'environment_restore_failed', 'credential_storage': 'plaintext'}
            return 200, config_status()
        while True:
            fd, error = _acquire_store()
            if not error:
                break
            if error[0] != 409 or time.monotonic() >= deadline:
                return error
            time.sleep(min(0.01, max(0, deadline - time.monotonic())))
        if not _sync_environments():
            if environments:
                return 503, {'error': 'environment_restore_failed', 'credential_storage': 'plaintext'}
            return 200, config_status()
        if environments:
            return 200, _scrub({'environments': [{'name': name} for name in sorted(_environment_state['environments'])],
                                'active': _environment_state['active'], 'credential_storage': 'plaintext'})
        return 200, config_status()
    finally:
        if fd is not None:
            _release_store(fd)
        _lock.release()


def activity():
    """Read-only snapshot; deliberately independent of the exclusive live lock."""
    return 200, FEED.snapshot()


def environments_status():
    return _status_common(True)


def status():
    return _status_common(False)


def _environment_operation(path, request):
    state = copy.deepcopy(_environment_state)
    envs = state['environments']
    name = request['name']
    if not _valid_name(name):
        return 400, {'error': 'invalid_request'}
    if path.endswith('/save'):
        setup = request['setup']
        if not isinstance(setup, dict) or set(setup) != _SETUP_FIELDS or any(not isinstance(v, str) for v in setup.values()):
            return 400, {'error': 'invalid_configuration'}
        setup = dict(setup)
        for key in ('github_token', 'aihub_api_key'):
            if not setup[key]:
                setup[key] = envs.get(name, {}).get(key, '')
        envs[name] = setup
        try:
            _check_state(state)
            values = _validated_settings(setup, preserve_current=False)
        except (TypeError, ValueError):
            return 400, {'error': 'invalid_configuration'}
        if not _persist(state):
            return 500, {'error': 'environment_storage_failed'}
        if state['active'] == name:
            _apply(values)
        return 200, {'status': 'saved'}
    if name not in envs:
        return 404, {'error': 'environment_not_found'}
    if path.endswith('/activate'):
        try:
            values = _validated_settings(envs[name], preserve_current=False)
        except (TypeError, ValueError):
            return 400, {'error': 'invalid_configuration'}
        state['active'] = name
        if not _persist(state):
            return 500, {'error': 'environment_storage_failed'}
        _apply(values)
        return 200, {'status': 'activated'}
    del envs[name]
    was_active = state['active'] == name
    if was_active:
        state['active'] = None
    if not _persist(state):
        return 500, {'error': 'environment_storage_failed'}
    if was_active:
        _apply({})
    return 200, {'status': 'deleted'}


_restore_environments()


def handle(path, request):
    global _benchmark
    if not isinstance(request, dict):
        return 400, {'error': 'invalid_request'}
    if path == '/api/live/start':
        if set(request) != {'variant', 'prompt'} or request['variant'] not in ('hybrid', 'mcp', 'utcp'):
            return 400, {'error': 'invalid_request', 'message': 'Bitte eine gültige Variante auswählen.'}
        prompt = request['prompt']
        if not isinstance(prompt, str) or not prompt.strip():
            return 400, {'error': 'invalid_request', 'message': 'Bitte im Feld „Aufgabe“ eine Anfrage eingeben.'}
        if len(prompt) > 8000:
            return 400, {'error': 'invalid_request', 'message': 'Die Aufgabe darf höchstens 8000 Zeichen enthalten.'}
        with _config_lock:
            if _scrub(prompt) != prompt:
                return 400, {'error': 'invalid_request', 'message': 'Die Aufgabe enthält einen konfigurierten Schlüssel. Bitte den Schlüssel aus der Aufgabe entfernen.'}
    elif path in ('/api/live/continue', '/api/live/approve'):
        if set(request) != {'session_id'} or not isinstance(request['session_id'], str) or len(request['session_id']) > 128:
            return 400, {'error': 'invalid_request'}
    elif path == '/api/live/benchmark':
        if set(request) != {'repetitions'} or type(request['repetitions']) is not int or not 1 <= request['repetitions'] <= 20:
            return 400, {'error': 'invalid_request'}
    elif path == '/api/live/benchmark/scenarios':
        import live_scenarios
        if (set(request) != {'repetitions', 'write_repetitions', 'allow_writes'}
                or type(request['repetitions']) is not int or not 1 <= request['repetitions'] <= live_scenarios.MAX_REPETITIONS
                or type(request['write_repetitions']) is not int
                or not 0 <= request['write_repetitions'] <= live_scenarios.MAX_WRITE_REPETITIONS
                or type(request['allow_writes']) is not bool
                or (request['write_repetitions'] > 0 and request['allow_writes'] is not True)):
            return 400, {'error': 'invalid_request'}
    elif path == '/api/live/benchmark/explain':
        if (set(request) != {'report_id'} or not isinstance(request['report_id'], str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', request['report_id'], re.ASCII)):
            return 400, {'error': 'invalid_request'}
    elif path == '/api/live/config':
        if set(request) != {'repository', 'github_token', 'aihub_api_key', 'aihub_base_url', 'aihub_model'}:
            return 400, {'error': 'invalid_request'}
    elif path in ('/api/live/environments/save', '/api/live/environments/activate', '/api/live/environments/delete'):
        expected = {'name', 'setup'} if path.endswith('/save') else {'name'}
        if set(request) != expected:
            return 400, {'error': 'invalid_request'}
    elif path in ('/api/live/config/clear', '/api/live/check'):
        if request:
            return 400, {'error': 'invalid_request'}
    else:
        return 404, {'error': 'not_found'}
    if not _lock.acquire(blocking=False):
        return 409, {'error': 'busy'}
    fd = None
    try:
        if _environment_error:
            return 503, {'error': 'environment_restore_failed'}
        fd, error = _acquire_store()
        if error:
            return error
        if not _sync_environments():
            return 503, {'error': 'environment_restore_failed'}
        # Another process may have added a secret after the initial prompt check.
        if path == '/api/live/start' and _scrub(prompt) != prompt:
            return 400, {'error': 'invalid_request', 'message': 'Die Aufgabe enthält einen konfigurierten Schlüssel. Bitte den Schlüssel aus der Aufgabe entfernen.'}
        if path.startswith('/api/live/environments/'):
            return _environment_operation(path, request)
        now = time.monotonic()
        for sid, s in list(_sessions.items()):
            if s['expires'] <= now:
                del _sessions[sid]
        if path == '/api/live/config':
            try:
                values = _validated_settings(request)
            except (TypeError, ValueError):
                return 400, {'error': 'invalid_configuration'}
            if _environment_state['active'] is not None:
                state = copy.deepcopy(_environment_state)
                state['active'] = None
                if not _persist(state):
                    return 500, {'error': 'environment_storage_failed'}
            with _config_lock:
                for name, value in values.items():
                    if value:
                        os.environ[name] = value
                    else:
                        os.environ.pop(name, None)
                _sessions.clear()  # old proposals must never use new credentials or endpoint
                _invalidate_benchmark()
                return 200, {'status': 'saved', 'configuration': config_status()}
        if path == '/api/live/config/clear':
            if _environment_state['active'] is not None:
                state = copy.deepcopy(_environment_state)
                state['active'] = None
                if not _persist(state):
                    return 500, {'error': 'environment_storage_failed'}
            with _config_lock:
                for name in ('GITHUB_REPOSITORY', 'GITHUB_TOKEN', 'AIHUB_API_KEY', 'AIHUB_BASE_URL', 'AIHUB_MODEL'):
                    os.environ.pop(name, None)
                _sessions.clear()
                _invalidate_benchmark()
                return 200, {'status': 'cleared', 'configuration': config_status()}
        if path == '/api/live/check':
            return 200, {'checks': asyncio.run(_check_connections())}
        if path == '/api/live/benchmark':
            import live_agent
            import live_evaluate
            _invalidate_benchmark()  # a failed new run must not revive the old report
            FEED.begin_run('benchmark')
            report = asyncio.run(live_evaluate.evaluate(request['repetitions']))
            for _ in range(10):
                report_id = secrets.token_urlsafe(32)
                if not live_agent._contains_secret(report_id, _secrets()):
                    break
            else:
                return 500, {'error': 'live_execution_failed'}
            _benchmark = {'id': report_id, 'report': copy.deepcopy(report),
                          'configuration': _configuration_fingerprint()}
            return 200, {'report': _scrub(report), 'report_id': report_id}
        if path == '/api/live/benchmark/scenarios':
            import live_scenarios
            FEED.begin_run('benchmark')
            try:
                report = asyncio.run(live_scenarios.evaluate_scenarios(
                    request['repetitions'], write_repetitions=request['write_repetitions'],
                    allow_writes=request['allow_writes']))
            except live_scenarios.ScenarioError as exc:
                return 409, {'error': str(exc)}
            # Not stored server-side: the AI explanation only supports the single-call report.
            return 200, {'report': _scrub(report)}
        if path == '/api/live/benchmark/explain':
            import live_benchmark_explain
            if _benchmark is not None and _benchmark['configuration'] != _configuration_fingerprint():
                _invalidate_benchmark()
            if _benchmark is None or not secrets.compare_digest(_benchmark['id'], request['report_id']):
                return 409, {'error': 'benchmark_not_available'}
            try:
                explanation = asyncio.run(live_benchmark_explain.explain(_benchmark['report'], _secrets()))
            except live_benchmark_explain.ExplanationError as exc:
                category = str(exc)
                status = 504 if category == 'provider_timeout' else 502
                if category in ('invalid_report', 'unsafe_request'):
                    status = 400
                return status, {'error': category}
            return 200, {'explanation': explanation}
        if path == '/api/live/start':
            if len(_sessions) >= MAX_SESSIONS:
                return 429, {'error': 'session_limit'}
            FEED.begin_run('agent')
            import live_agent
            session = {'variant': request['variant'], 'repo': _repo(),
                       'state': live_agent.initialize(request['prompt']), 'snapshot': None}
            approved = False
        else:
            # Atomically remove the session before dispatch. The agent receives its
            # unchanged pending value, validates and clears it before invoke; Gate
            # independently consumes its exact argument grant before awaiting the
            # executor. No stale id can authorize a second call, even in flight.
            session = _sessions.pop(request['session_id'], None)
            if session is None:
                return 409, {'error': 'session_expired_or_consumed'}
            if _repo() != session['repo']:
                return 409, {'error': 'configuration_changed'}
            approved = path == '/api/live/approve'
            FEED.begin_run('agent', reset=False)
            if approved:
                if session['snapshot'] is None or session['state'].get('pending') != session['snapshot']:
                    return 409, {'error': 'invalid_pending'}
                _proposal(session['state'], session['repo'])
            elif session['state'].get('status') == 'pending':
                return 409, {'error': 'approval_required'}
        results, events, write_failed = asyncio.run(_step(session, approved))
        if write_failed:
            # An error/timeout may have occurred after GitHub committed the issue.
            # Discard all subsequent model state rather than allowing a retry.
            return 200, {'status': 'error', 'error': 'write_outcome_unknown',
                         'message': 'GitHub prüfen; keine automatische Wiederholung.',
                         'results': _scrub(results), 'tool_events': _scrub(events),
                         'llm_metrics': _llm_metrics(session['state'])}
        return 200, _present(session, results, events)
    except Exception:
        return 500, {'error': 'live_execution_failed', 'message': 'Keine automatische Wiederholung. Bei möglichem Schreibzugriff GitHub prüfen.'}
    finally:
        if fd is not None:
            _release_store(fd)
        _lock.release()
