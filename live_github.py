"""GitHub executors: MCP stdio and a real UTCP client with local manual.

The stock UTCP HTTP transport follows redirects and uses aiohttp.  This
adapter intentionally registers its own restricted CommunicationProtocol:
it accepts only the three locally constructed templates, never a remote
manual, and uses httpx with no redirects, proxy environment, or retries.
A timeout on a POST is ambiguous; callers must not retry it automatically.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import os
from pathlib import Path
import re
import sys
from typing import Any

import httpx
from jsonschema import Draft202012Validator
from live_orchestrator import POLICIES
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client, get_default_environment
from mcp.shared.exceptions import McpError
from utcp.utcp_client import UtcpClient
from utcp.data.call_template import CallTemplate, CallTemplateSerializer
from utcp.data.register_manual_response import RegisterManualResult
from utcp.data.tool import Tool
from utcp.data.utcp_manual import UtcpManual
from utcp.interfaces.communication_protocol import CommunicationProtocol
from utcp.interfaces.serializer import Serializer
from utcp.plugins.plugin_loader import ensure_plugins_initialized

for _logger in ('httpx', 'httpcore', 'utcp', 'utcp_http', 'mcp'):
    logging.getLogger(_logger).setLevel(logging.CRITICAL + 1)

_NAMES = tuple(POLICIES)
_VALIDATORS = {n: Draft202012Validator(p['schema']) for n, p in POLICIES.items()}
_TYPE = 'github_restricted_https'
_TIMEOUT = 15.0


class GitHubError(Exception):
    def __init__(self, category: str):
        self.category = category
        super().__init__(category)


def _validate(name: str, args: Any) -> None:
    if name not in _VALIDATORS:
        raise GitHubError('tool_error')
    if not _VALIDATORS[name].is_valid(args):
        raise GitHubError('invalid_parameters')


def _repo_url() -> str:
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    # ASCII names only: no URL delimiters, dot segments, whitespace or escapes.
    if not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', repo, re.ASCII):
        raise GitHubError('unavailable')
    owner, name = repo.split('/')
    if owner in ('.', '..') or name in ('.', '..'):
        raise GitHubError('unavailable')
    return 'https://api.github.com/repos/' + repo


def _templates() -> dict[str, tuple[str, str]]:
    base = _repo_url()
    return {'github_get_repo': ('GET', base),
            'github_get_issue': ('GET', base + '/issues/{number}'),
            'github_create_issue': ('POST', base + '/issues'),
            'github_list_issues': ('GET', base + '/issues'),
            'github_get_issue_comments': ('GET', base + '/issues/{number}/comments'),
            'github_list_branches': ('GET', base + '/branches'),
            'github_list_commits': ('GET', base + '/commits'),
            'github_get_readme': ('GET', base + '/readme'),
            'github_list_labels': ('GET', base + '/labels'),
            'github_list_pulls': ('GET', base + '/pulls'),
            'github_add_comment': ('POST', base + '/issues/{number}/comments'),
            'github_close_issue': ('PATCH', base + '/issues/{number}')}


_LIST_TOOLS = {'github_list_issues', 'github_get_issue_comments', 'github_list_branches',
               'github_list_commits', 'github_list_labels', 'github_list_pulls'}
_ITEM_FIELDS = {'github_list_issues': ('number', 'state', 'title'), 'github_get_issue_comments': ('id',),
                'github_list_branches': ('name',), 'github_list_commits': ('sha',),
                'github_list_labels': ('name',), 'github_list_pulls': ('number', 'state', 'title')}


def _shape(name: str, value):
    """Identical, compact result for both protocol paths (only transport differs)."""
    if name in _LIST_TOOLS:
        if not isinstance(value, list):
            raise GitHubError('invalid_response')
        items = []
        for item in value[:30]:
            if not isinstance(item, dict):
                raise GitHubError('invalid_response')
            items.append({k: item[k] for k in _ITEM_FIELDS[name] if isinstance(item.get(k), (str, int))})
        return {'count': len(items), 'items': items}
    if not isinstance(value, dict):
        raise GitHubError('invalid_response')
    if name == 'github_get_readme':
        return {k: value[k] for k in ('name', 'size') if isinstance(value.get(k), (str, int))}
    if name == 'github_add_comment':
        return {k: value[k] for k in ('id',) if isinstance(value.get(k), int)}
    if name == 'github_close_issue':
        return {k: value[k] for k in ('number', 'state') if isinstance(value.get(k), (str, int))}
    return value


async def _request(name: str, args: dict) -> dict:
    _validate(name, args)
    method, url = _templates()[name]
    if '{number}' in url:
        url = url.replace('{number}', str(args['number']))
    token = os.environ.get('GITHUB_TOKEN', '')
    if not token or '\r' in token or '\n' in token:
        raise GitHubError('authentication')
    headers = {'Accept': 'application/vnd.github+json', 'Authorization': 'Bearer ' + token,
               'X-GitHub-Api-Version': '2022-11-28'}
    try:
        transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False)
        async with httpx.AsyncClient(transport=transport, trust_env=False,
                                     follow_redirects=False, timeout=_TIMEOUT) as client:
            kwargs = {'headers': headers}
            if name == 'github_create_issue':
                kwargs['json'] = {'title': args['title'], 'body': args['body']}
            elif name == 'github_add_comment':
                kwargs['json'] = {'body': args['body']}
            elif name == 'github_close_issue':
                kwargs['json'] = {'state': 'closed', 'state_reason': 'completed'}
            elif name in ('github_list_issues', 'github_list_pulls'):
                kwargs['params'] = {'state': args.get('state', 'open'), 'per_page': args.get('limit', 10)}
            elif name == 'github_list_commits':
                kwargs['params'] = {'per_page': args.get('limit', 10)}
            elif name in _LIST_TOOLS:
                kwargs['params'] = {'per_page': 30}
            response = await client.request(method, url, **kwargs)
    except httpx.TimeoutException:
        raise GitHubError('timeout') from None
    except (httpx.HTTPError, ValueError):
        raise GitHubError('unavailable') from None
    status = response.status_code
    if not 200 <= status < 300:
        category = {400: 'invalid_parameters', 401: 'authentication', 403: 'not_authorized',
                    404: 'not_found', 408: 'timeout', 422: 'invalid_parameters',
                    429: 'rate_limited', 502: 'unavailable', 503: 'unavailable', 504: 'timeout'}.get(status, 'tool_error')
        if status == 403 and response.headers.get('x-ratelimit-remaining') == '0':
            category = 'rate_limited'
        raise GitHubError(category)
    try:
        value = response.json()
    except ValueError:
        raise GitHubError('invalid_response') from None
    if name in _LIST_TOOLS or name in ('github_get_readme', 'github_add_comment', 'github_close_issue'):
        return _shape(name, value)
    if not isinstance(value, dict) or (name == 'github_get_repo' and not isinstance(value.get('full_name'), str)):
        raise GitHubError('invalid_response')
    return value


def _metadata(name: str) -> dict:
    return {'name': name, 'description': POLICIES[name]['description'], 'inputSchema': POLICIES[name]['schema']}


class GitHubTemplate(CallTemplate):
    url: str
    method: str


class _TemplateSerializer(Serializer):
    def to_dict(self, obj):
        return obj.model_dump()

    def validate_dict(self, obj):
        return GitHubTemplate.model_validate(obj)


class RestrictedGitHubProtocol(CommunicationProtocol):
    """Local manual and single-request HTTPS; no arbitrary endpoint support."""
    async def register_manual(self, caller, manual_call_template):
        base = _repo_url()
        if (manual_call_template.name != 'github' or manual_call_template.url != base
                or manual_call_template.method != 'MANUAL'):
            raise ValueError('invalid manual')
        tools = []
        for name, (method, url) in _templates().items():
            template = GitHubTemplate(name=name, call_template_type=_TYPE, url=url, method=method)
            tools.append(Tool(name=name, description=POLICIES[name]['description'],
                              inputs=POLICIES[name]['schema'], outputs={'type': 'object'},
                              tool_call_template=template))
        return RegisterManualResult(manual_call_template=manual_call_template,
                                    manual=UtcpManual(tools=tools), success=True)

    async def deregister_manual(self, caller, manual_call_template):
        return None

    async def call_tool(self, caller, tool_name, tool_args, tool_call_template):
        name = tool_name.removeprefix('github.')
        if tool_name != 'github.' + name or name not in _NAMES:
            raise GitHubError('tool_error')
        method, url = _templates()[name]
        if (not isinstance(tool_call_template, GitHubTemplate) or
                tool_call_template.name != name or tool_call_template.method != method or
                tool_call_template.url != url or tool_call_template.auth is not None):
            raise GitHubError('tool_error')
        return await _request(name, tool_args)

    async def call_tool_streaming(self, caller, tool_name, tool_args, tool_call_template):
        raise GitHubError('tool_error')
        yield  # pragma: no cover


class UTCPExecutor:
    def __init__(self):
        self._client = None
        self._lock = asyncio.Lock()

    async def _get_client(self):
        async with self._lock:
            if self._client is None:
                ensure_plugins_initialized()
                CallTemplateSerializer.call_template_serializers[_TYPE] = _TemplateSerializer()
                CommunicationProtocol.communication_protocol_factories[_TYPE] = RestrictedGitHubProtocol
                client = await UtcpClient.create(config={'manual_call_templates': []})
                try:
                    result = await client.register_manual(GitHubTemplate(
                        name='github', call_template_type=_TYPE, url=_repo_url(), method='MANUAL'))
                    if not result.success or {t.name for t in result.manual.tools} != {'github.' + n for n in _NAMES}:
                        raise GitHubError('unavailable')
                except BaseException:
                    await client.close()
                    raise
                self._client = client
            return self._client

    async def get_tools(self):
        client = await self._get_client()
        tools = await client.search_tools('', limit=100)
        names = {t.name for t in tools}
        if names != {'github.' + n for n in _NAMES}:
            raise GitHubError('unavailable')
        return [_metadata(n) for n in _NAMES]

    async def call(self, name, arguments):
        try:
            _validate(name, arguments)
            client = await self._get_client()
            value = await client.call_tool('github.' + name, arguments)
            return {'status': 'ok', 'result': value}
        except GitHubError as exc:
            return {'status': 'error', 'error': exc.category}
        except TimeoutError:
            return {'status': 'error', 'error': 'timeout'}
        except Exception:
            return {'status': 'error', 'error': 'execution_error'}

    async def close(self):
        async with self._lock:
            if self._client is not None:
                client, self._client = self._client, None
                await client.close()


class MCPExecutor:
    def _parameters(self):
        # MCP SDK additionally inherits its own short safe-environment list.
        # AIHUB_API_KEY is neither in that list nor in this explicit mapping.
        if 'AIHUB_API_KEY' in get_default_environment():
            raise GitHubError('unavailable')
        env = {key: os.environ[key] for key in ('GITHUB_REPOSITORY', 'GITHUB_TOKEN') if key in os.environ}
        return StdioServerParameters(command=sys.executable,
                                     args=['-u', str(Path(__file__).with_name('live_github_mcp.py'))], env=env)

    async def get_tools(self):
        with open(os.devnull, 'w') as errlog:
            async with stdio_client(self._parameters(), errlog=errlog) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=_TIMEOUT)) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    if {t.name for t in result.tools} != set(_NAMES):
                        raise GitHubError('unavailable')
                    return [_metadata(n) for n in _NAMES]

    async def call(self, name, arguments):
        try:
            _validate(name, arguments)
            with open(os.devnull, 'w') as errlog:
                async with stdio_client(self._parameters(), errlog=errlog) as (read, write):
                    async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=_TIMEOUT + 5)) as session:
                        await session.initialize()
                        result = await session.call_tool(name, arguments)
            value = result.structuredContent
            if not isinstance(value, dict) or value.get('status') not in ('ok', 'error'):
                return {'status': 'error', 'error': 'invalid_response'}
            if value['status'] == 'ok' and 'result' in value and not result.isError:
                return value
            if value['status'] == 'error' and value.get('error') in {
                'invalid_parameters', 'authentication', 'not_authorized', 'timeout', 'unavailable',
                'not_found', 'invalid_response', 'tool_error', 'execution_error', 'write_error', 'rate_limited'}:
                return value
            return {'status': 'error', 'error': 'invalid_response'}
        except GitHubError as exc:
            return {'status': 'error', 'error': exc.category}
        except TimeoutError:
            return {'status': 'error', 'error': 'timeout'}
        except McpError as exc:
            return {'status': 'error', 'error': 'timeout' if exc.error.code == 408 else 'unavailable'}
        except Exception:
            return {'status': 'error', 'error': 'unavailable'}

    async def close(self):
        pass


def make_executors(variant: str) -> dict:
    if variant not in ('mcp', 'utcp', 'hybrid'):
        raise ValueError('unknown variant')
    return {**({'mcp': MCPExecutor()} if variant in ('mcp', 'hybrid') else {}),
            **({'utcp': UTCPExecutor()} if variant in ('utcp', 'hybrid') else {})}
