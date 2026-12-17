"""No network: all GitHub responses are mocked, including in the MCP child."""
import os
from pathlib import Path
import sys

import httpx
import pytest
from mcp import StdioServerParameters, ClientSession
from mcp.client.stdio import stdio_client

import live_github as gh
from live_orchestrator import LiveOrchestrator


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY', 'test-owner/test.repo')
    monkeypatch.setenv('GITHUB_TOKEN', 'github-test-secret')
    monkeypatch.setenv('AIHUB_API_KEY', 'aihub-test-secret')
    # Fail closed if any test accidentally tries to use the real HTTP transport.
    async def blocked(*args, **kwargs):
        raise AssertionError('network access is forbidden in tests')
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', blocked)


@pytest.fixture
def mocked_http(monkeypatch):
    requests = []
    options = []
    statuses = {'status': 200, 'json': None}
    real_init = httpx.AsyncClient.__init__
    def init(self, *args, **kwargs):
        options.append(kwargs.copy())
        real_init(self, *args, **kwargs)
    async def request(self, method, url, **kwargs):
        requests.append((method, url, kwargs))
        data = statuses['json']
        if data is None:
            data = {'full_name': 'test-owner/test.repo'} if url.endswith('/test.repo') else {'number': 7, 'title': 'Example'}
        return httpx.Response(statuses['status'], json=data, request=httpx.Request(method, url))
    monkeypatch.setattr(httpx.AsyncClient, '__init__', init)
    monkeypatch.setattr(httpx.AsyncClient, 'request', request)
    return requests, options, statuses


# The child executes the real MCP stdio server; only HTTP is replaced. It
# asserts the AI credential never crossed the process boundary.
_CHILD = r'''
import os, runpy, sys, httpx
assert 'AIHUB_API_KEY' not in os.environ
async def blocked(*a, **kw): raise AssertionError('network disabled')
httpx.AsyncHTTPTransport.handle_async_request = blocked
async def request(self, method, url, **kw):
    assert kw['headers']['Authorization'] == 'Bearer github-test-secret'
    base = 'https://api.github.com/repos/test-owner/test.repo'
    assert (method, url) in [('GET', base), ('GET', base+'/issues/7'), ('POST', base+'/issues')]
    if method == 'POST': assert kw['json'] == {'title': 'Example', 'body': 'content'}
    data = {'full_name': 'test-owner/test.repo'} if url == base else {'number': 7, 'title': 'Example'}
    return httpx.Response(200, json=data, request=httpx.Request(method, url))
httpx.AsyncClient.request = request
runpy.run_path(sys.argv[1], run_name='__main__')
'''


@pytest.fixture
def mock_mcp_child(monkeypatch):
    original = gh.MCPExecutor._parameters
    def params(self):
        p = original(self)
        assert 'AIHUB_API_KEY' not in p.env
        return StdioServerParameters(command=sys.executable,
            args=['-u', '-c', _CHILD, str(Path(gh.__file__).with_name('live_github_mcp.py'))], env=p.env)
    monkeypatch.setattr(gh.MCPExecutor, '_parameters', params)


@pytest.mark.asyncio
async def test_real_sdk_paths_discovery_and_identical_results(mocked_http, mock_mcp_child):
    executors = gh.make_executors('hybrid')
    cases = [('github_get_repo', {}, {'full_name': 'test-owner/test.repo'}),
             ('github_get_issue', {'number': 7}, {'number': 7, 'title': 'Example'}),
             ('github_create_issue', {'title': 'Example', 'body': 'content'}, {'number': 7, 'title': 'Example'})]
    try:
        for executor in executors.values():
            assert {x['name'] for x in await executor.get_tools()} == set(gh.POLICIES)
            for name, args, expected in cases:
                assert await executor.call(name, args) == {'status': 'ok', 'result': expected}
        reqs, options, _ = mocked_http
        assert [(m, u) for m, u, _ in reqs] == [
            ('GET', 'https://api.github.com/repos/test-owner/test.repo'),
            ('GET', 'https://api.github.com/repos/test-owner/test.repo/issues/7'),
            ('POST', 'https://api.github.com/repos/test-owner/test.repo/issues')]
        assert reqs[-1][2]['json'] == {'title': 'Example', 'body': 'content'}
        assert all(x['follow_redirects'] is False and x['trust_env'] is False for x in options)
        assert all(x['transport']._pool._retries == 0 for x in options)
    finally:
        for executor in executors.values():
            await executor.close()


@pytest.mark.asyncio
async def test_stdio_server_rejects_raw_unvalidated_arguments(mock_mcp_child):
    executor = gh.MCPExecutor()
    with open(os.devnull, 'w') as errlog:
        async with stdio_client(executor._parameters(), errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {t.name: t.inputSchema for t in tools.tools} == {
                    n: p['schema'] for n, p in gh.POLICIES.items()}
                for name, args in [('github_get_repo', {'extra': 1}),
                                   ('github_get_issue', {'number': True}),
                                   ('github_create_issue', {'title': ' ', 'body': ''})]:
                    result = await session.call_tool(name, args)
                    assert result.isError
                    assert result.structuredContent == {'status': 'error', 'error': 'invalid_parameters'}


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', ['mcp', 'utcp'])
async def test_validation_no_request(variant, mocked_http, mock_mcp_child):
    executor = gh.make_executors(variant)[variant]
    try:
        for name, args in [('github_get_repo', {'extra': 1}), ('github_get_issue', {'number': True}),
                           ('github_get_issue', {'number': 0}), ('github_get_issue', {'number': '1/../2'}),
                           ('github_create_issue', {'title': ' ', 'body': ''}),
                           ('github_create_issue', {'title': 'ok', 'body': '' , 'url': 'https://evil'})]:
            assert (await executor.call(name, args))['error'] == 'invalid_parameters'
        assert (await executor.call('unknown', {}))['error'] == 'tool_error'
        assert not mocked_http[0]
    finally:
        await executor.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('repo', ['x/../secret', 'a/..', 'a/b?x=1', 'a/b#x', 'a/b/c', 'a%2fb/c', '', 'https://evil/x', 'a/ b'])
async def test_invalid_repo_fails_closed(repo, monkeypatch, mocked_http):
    monkeypatch.setenv('GITHUB_REPOSITORY', repo)
    with pytest.raises(gh.GitHubError):
        await gh._request('github_get_repo', {})
    assert not mocked_http[0]


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', ['mcp', 'utcp'])
async def test_missing_token_never_sends_request(variant, monkeypatch, mocked_http, mock_mcp_child):
    monkeypatch.delenv('GITHUB_TOKEN')
    executor = gh.make_executors(variant)[variant]
    try:
        assert await executor.call('github_get_repo', {}) == {'status': 'error', 'error': 'authentication'}
        assert not mocked_http[0]
    finally:
        await executor.close()


@pytest.mark.asyncio
async def test_invalid_repo_result_and_no_leaking_default_environment(monkeypatch, mocked_http):
    mocked_http[2]['json'] = {'unexpected': 'remote body'}
    executor = gh.UTCPExecutor()
    try:
        assert await executor.call('github_get_repo', {}) == {'status': 'error', 'error': 'invalid_response'}
    finally:
        await executor.close()
    monkeypatch.setattr(gh, 'get_default_environment', lambda: {'AIHUB_API_KEY': 'secret'})
    with pytest.raises(gh.GitHubError):
        gh.MCPExecutor()._parameters()


@pytest.mark.asyncio
@pytest.mark.parametrize('status,category', [(301, 'tool_error'), (401, 'authentication'), (403, 'not_authorized'),
                                            (404, 'not_found'), (429, 'rate_limited'), (503, 'unavailable')])
async def test_http_failure_no_retry_and_no_body_in_error(status, category, mocked_http, caplog):
    reqs, _, behavior = mocked_http
    behavior.update(status=status, json={'message': 'sensitive remote body'})
    executor = gh.UTCPExecutor()
    try:
        result = await executor.call('github_create_issue', {'title': 'Example', 'body': 'secret body'})
        assert result == {'status': 'error', 'error': category}
        assert len(reqs) == 1
        assert 'sensitive remote body' not in caplog.text
        assert 'github-test-secret' not in caplog.text
        assert 'secret body' not in caplog.text
    finally:
        await executor.close()


@pytest.mark.asyncio
async def test_http_timeout_does_not_retry(monkeypatch):
    calls = []
    async def timeout(self, method, url, **kwargs):
        calls.append(method)
        raise httpx.ReadTimeout('sensitive remote body')
    monkeypatch.setattr(httpx.AsyncClient, 'request', timeout)
    x = gh.UTCPExecutor()
    try:
        assert await x.call('github_create_issue', {'title': 'a', 'body': 'b'}) == {'status': 'error', 'error': 'timeout'}
        assert calls == ['POST']
    finally:
        await x.close()


@pytest.mark.asyncio
async def test_tampered_utcp_template_rejected(mocked_http):
    protocol = gh.RestrictedGitHubProtocol()
    template = gh.GitHubTemplate(name='github_get_repo', call_template_type=gh._TYPE,
                                 method='GET', url='https://evil.example/')
    with pytest.raises(gh.GitHubError):
        await protocol.call_tool(None, 'github.github_get_repo', {}, template)
    assert not mocked_http[0]


@pytest.mark.asyncio
async def test_real_discovery_approval_and_secret_hygiene(mocked_http, mock_mcp_child):
    orchestrator = LiveOrchestrator(gh.make_executors('hybrid'), 'hybrid')
    try:
        await orchestrator.discover()
        value = await orchestrator.invoke('github_get_repo', {})
        assert value['path'] == 'utcp' and value['result']['full_name'] == 'test-owner/test.repo'
        denied = await orchestrator.invoke('github_create_issue', {'title': 'Example', 'body': 'content'})
        assert denied['error'] == 'not_authorized'
        assert len(mocked_http[0]) == 1
        approved = await orchestrator.invoke('github_create_issue', {'title': 'Example', 'body': 'content'}, approved=True)
        assert approved['path'] == 'mcp' and approved['status'] == 'ok'
        assert 'content' not in repr(orchestrator.events)
    finally:
        await orchestrator.close()


def test_factory():
    assert set(gh.make_executors('mcp')) == {'mcp'}
    assert set(gh.make_executors('utcp')) == {'utcp'}
    assert set(gh.make_executors('hybrid')) == {'mcp', 'utcp'}
    with pytest.raises(ValueError): gh.make_executors('other')
