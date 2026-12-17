"""GitHub MCP SDK server. Talks directly to GitHub over restricted HTTPS."""
from __future__ import annotations
import logging
logging.disable(logging.CRITICAL)  # SDK errors can include arguments or remote data
import json
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, CallToolRequest, ListToolsRequest, ServerResult
from live_github import _request, _validate, GitHubError, POLICIES

mcp = FastMCP('github', log_level='ERROR')


def _result(value):
    return CallToolResult(content=[TextContent(type='text', text=json.dumps(value))],
                          structuredContent=value, isError=value['status'] == 'error')


async def _invoke(name, args):
    try:
        return _result({'status': 'ok', 'result': await _request(name, args)})
    except GitHubError as exc:
        return _result({'status': 'error', 'error': exc.category})
    except Exception:
        return _result({'status': 'error', 'error': 'execution_error'})


@mcp.tool()
async def github_get_repo() -> CallToolResult:
    """Get the configured repository."""
    return await _invoke('github_get_repo', {})


@mcp.tool()
async def github_get_issue(number: int) -> CallToolResult:
    """Get one issue in the configured repository."""
    return await _invoke('github_get_issue', {'number': number})


@mcp.tool()
async def github_create_issue(title: str, body: str) -> CallToolResult:
    """Create an issue in the configured repository."""
    return await _invoke('github_create_issue', {'title': title, 'body': body})


@mcp.tool()
async def github_list_issues(state: str = 'open', limit: int = 10) -> CallToolResult:
    """List issues in the configured repository."""
    return await _invoke('github_list_issues', {'state': state, 'limit': limit})


@mcp.tool()
async def github_get_issue_comments(number: int) -> CallToolResult:
    """List comments of one issue."""
    return await _invoke('github_get_issue_comments', {'number': number})


@mcp.tool()
async def github_list_branches() -> CallToolResult:
    """List branches."""
    return await _invoke('github_list_branches', {})


@mcp.tool()
async def github_list_commits(limit: int = 10) -> CallToolResult:
    """List recent commits."""
    return await _invoke('github_list_commits', {'limit': limit})


@mcp.tool()
async def github_get_readme() -> CallToolResult:
    """Get README metadata."""
    return await _invoke('github_get_readme', {})


@mcp.tool()
async def github_list_labels() -> CallToolResult:
    """List labels."""
    return await _invoke('github_list_labels', {})


@mcp.tool()
async def github_list_pulls(state: str = 'open') -> CallToolResult:
    """List pull requests."""
    return await _invoke('github_list_pulls', {'state': state})


@mcp.tool()
async def github_add_comment(number: int, body: str) -> CallToolResult:
    """Comment on an issue."""
    return await _invoke('github_add_comment', {'number': number, 'body': body})


@mcp.tool()
async def github_close_issue(number: int) -> CallToolResult:
    """Close an issue."""
    return await _invoke('github_close_issue', {'number': number})


# Validate raw arguments before FastMCP/Pydantic can coerce or drop fields.
_sdk_handler = mcp._mcp_server.request_handlers[CallToolRequest]
_sdk_list_handler = mcp._mcp_server.request_handlers[ListToolsRequest]
async def _safe_list_handler(request):
    response = await _sdk_list_handler(request)
    for tool in response.root.tools:
        if tool.name in POLICIES:
            tool.inputSchema = POLICIES[tool.name]['schema']
    return response

async def _safe_handler(request):
    try:
        _validate(request.params.name, request.params.arguments or {})
    except GitHubError as exc:
        return ServerResult(_result({'status': 'error', 'error': exc.category}))
    try:
        response = await _sdk_handler(request)
        if isinstance(response.root, CallToolResult) and response.root.isError:
            content = response.root.structuredContent
            if not isinstance(content, dict) or content.get('status') != 'error':
                return ServerResult(_result({'status': 'error', 'error': 'invalid_parameters'}))
        return response
    except Exception:
        return ServerResult(_result({'status': 'error', 'error': 'execution_error'}))
mcp._mcp_server.request_handlers[CallToolRequest] = _safe_handler
mcp._mcp_server.request_handlers[ListToolsRequest] = _safe_list_handler

if __name__ == '__main__':
    mcp.run(transport='stdio')
