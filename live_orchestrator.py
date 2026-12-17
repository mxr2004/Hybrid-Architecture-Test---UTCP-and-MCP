"""Policy and timing for the GitHub integration, independent of the LLM."""
from __future__ import annotations

import time
from typing import Any

from jsonschema import Draft202012Validator

from live_activity import FEED
from routing import select_path


def _schema(properties, required):
    return {'type': 'object', 'properties': properties, 'required': required,
            'additionalProperties': False}


POLICIES = {
    'github_get_repo': {
        'description': 'Lies Metadaten des fest konfigurierten GitHub-Testrepositorys.',
        'schema': _schema({}, []), 'preferred': 'utcp', 'write': False},
    'github_get_issue': {
        'description': 'Lies ein Issue des fest konfigurierten GitHub-Testrepositorys.',
        'schema': _schema({'number': {'type': 'integer', 'minimum': 1, 'maximum': 2147483647}}, ['number']),
        'preferred': 'utcp', 'write': False},
    'github_create_issue': {
        'description': 'Erstelle nach menschlicher Freigabe ein Issue im fest konfigurierten Testrepository.',
        'schema': _schema({'title': {'type': 'string', 'minLength': 1, 'maxLength': 200, 'pattern': r'\S'},
                           'body': {'type': 'string', 'maxLength': 5000}}, ['title', 'body']),
        'preferred': 'mcp', 'write': True},
}
_NUM = {'type': 'integer', 'minimum': 1, 'maximum': 2147483647}
_LIMIT = {'type': 'integer', 'minimum': 1, 'maximum': 30}
_STATE = {'type': 'string', 'enum': ['open', 'closed', 'all']}
# Additional tools used only by the scenario benchmark ('extended'). The live
# agent keeps seeing exactly its original three tools (see AGENT_TOOLS).
POLICIES.update({
    'github_list_issues': {'description': 'Liste Issues des Testrepositorys.',
        'schema': _schema({'state': _STATE, 'limit': _LIMIT}, []), 'preferred': 'utcp', 'write': False, 'extended': True},
    'github_get_issue_comments': {'description': 'Liste Kommentare eines Issues.',
        'schema': _schema({'number': _NUM}, ['number']), 'preferred': 'utcp', 'write': False, 'extended': True},
    'github_list_branches': {'description': 'Liste Branches.', 'schema': _schema({}, []),
        'preferred': 'utcp', 'write': False, 'extended': True},
    'github_list_commits': {'description': 'Liste letzte Commits.',
        'schema': _schema({'limit': _LIMIT}, []), 'preferred': 'utcp', 'write': False, 'extended': True},
    'github_get_readme': {'description': 'Lies Metadaten der README.', 'schema': _schema({}, []),
        'preferred': 'utcp', 'write': False, 'extended': True},
    'github_list_labels': {'description': 'Liste Labels.', 'schema': _schema({}, []),
        'preferred': 'utcp', 'write': False, 'extended': True},
    'github_list_pulls': {'description': 'Liste Pull Requests.',
        'schema': _schema({'state': _STATE}, []), 'preferred': 'utcp', 'write': False, 'extended': True},
    'github_add_comment': {'description': 'Kommentiere ein Issue nach Freigabe.',
        'schema': _schema({'number': _NUM, 'body': {'type': 'string', 'minLength': 1, 'maxLength': 5000, 'pattern': r'\S'}},
                          ['number', 'body']), 'preferred': 'mcp', 'write': True, 'extended': True},
    'github_close_issue': {'description': 'Schließe ein Issue nach Freigabe.',
        'schema': _schema({'number': _NUM}, ['number']), 'preferred': 'mcp', 'write': True, 'extended': True},
})
AGENT_TOOLS = frozenset(k for k, v in POLICIES.items() if not v.get('extended'))
VALIDATORS = {k: Draft202012Validator(v['schema']) for k, v in POLICIES.items()}
ERRORS = {'invalid_parameters', 'authentication', 'not_authorized', 'timeout', 'unavailable',
          'not_found', 'invalid_response', 'tool_error', 'execution_error', 'write_error', 'rate_limited'}


class LiveOrchestrator:
    def __init__(self, executors: dict, variant: str, *, extended: bool = False):
        if variant not in {'mcp', 'utcp', 'hybrid'}:
            raise ValueError('unknown variant')
        self.extended = extended
        self.executors = executors
        self.variant = variant
        self.available: dict[str, set[str]] = {}
        # No inputs, results, user prompt or secrets in timing events.
        self.events: list[dict[str, Any]] = []
        self._open: set[int] = set()  # feed entries not yet finished

    async def discover(self):
        self.available = {}
        for path in ('mcp', 'utcp'):
            if path not in self.executors or (self.variant != 'hybrid' and path != self.variant):
                continue
            start = time.perf_counter_ns()
            ok = False
            seq = FEED.begin('discovery', None, path, self.variant)
            self._open.add(seq)
            try:
                tools = await self.executors[path].get_tools()
                self.available[path] = {x['name'].split('.')[-1] for x in tools
                                        if isinstance(x, dict) and isinstance(x.get('name'), str)} & (POLICIES.keys() if self.extended else AGENT_TOOLS)
                ok = True
            except Exception:
                self.available[path] = set()
            duration = (time.perf_counter_ns() - start) / 1_000_000
            self.events.append({'event': 'discovery', 'path': path, 'ok': ok, 'duration_ms': duration})
            FEED.finish(seq, 'ok' if ok else 'error', None if ok else 'unavailable', duration)
            self._open.discard(seq)
        return sorted(set().union(*self.available.values()) if self.available else set())

    async def invoke(self, name: str, arguments: dict, *, approved: bool = False):
        started = time.perf_counter_ns()
        path = None
        seq = None
        tool_id = name if isinstance(name, str) and name in POLICIES else 'unknown'
        def finish(status, **fields):
            result = {'tool_id': name, 'path': path, 'status': status, **fields}
            duration = (time.perf_counter_ns() - started) / 1_000_000
            self.events.append({'event': 'invoke', 'tool_id': name if name in POLICIES else 'unknown',
                                'path': path, 'status': status, 'error': fields.get('error'),
                                'duration_ms': duration})
            if seq is None:  # rejected before dispatch: never ran on a protocol path
                FEED.record('invoke', tool_id, path, self.variant, status, fields.get('error'), duration)
            else:
                FEED.finish(seq, status, fields.get('error'), duration)
                self._open.discard(seq)
            return result
        policy = POLICIES.get(name) if isinstance(name, str) else None
        if policy is None or (policy.get('extended') and not self.extended):
            return finish('error', error='unknown_tool')
        if not VALIDATORS[name].is_valid(arguments):
            return finish('error', error='invalid_parameters')
        if policy['write'] and approved is not True:
            return finish('error', error='not_authorized')
        path = select_path(tool=name, preferred=policy['preferred'], allowed_paths=('mcp', 'utcp'),
                           executors=self.executors, available=self.available, variant=self.variant)
        if path is None:
            return finish('error', error='path_unavailable')
        seq = FEED.begin('invoke', tool_id, path, self.variant)
        self._open.add(seq)
        try:
            output = await self.executors[path].call(name, arguments)
            if not isinstance(output, dict) or output.get('status') not in {'ok', 'error'}:
                return finish('error', error='invalid_response')
            if output['status'] == 'error':
                error = output.get('error')
                return finish('error', error=error if isinstance(error, str) and error in ERRORS else 'tool_error')
            if 'result' not in output:
                return finish('error', error='invalid_response')
            return finish('ok', result=output['result'])
        except TimeoutError:
            return finish('error', error='timeout')
        except Exception:
            return finish('error', error='execution_error')

    async def close(self):
        for seq in list(self._open):  # e.g. cancelled call: never leave an entry "running"
            FEED.finish(seq, 'error', 'aborted')
        self._open.clear()
        for executor in self.executors.values():
            close = getattr(executor, 'close', None)
            if close:
                await close()
