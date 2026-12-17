"""MCP stdio server for the demo HTTP API.

Contract: GET /items/{item_id}; POST /items/{item_id}/approve with JSON
{"reason": ...}; POST /probe with JSON {"mode": ...}. Authentication is
X-API-Key from DEMO_API_KEY. Success bodies are JSON (204 means null).
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolRequest, CallToolResult, ServerResult, TextContent

mcp = FastMCP("demo-api", log_level="WARNING")
# httpx INFO logs contain request URLs, which can include sensitive item IDs.
logging.getLogger("httpx").setLevel(logging.WARNING)
_HTTP_TIMEOUT_SECONDS = 10.0


class APIError(Exception):
    def __init__(self, code: str, status: int | None = None) -> None:
        self.code = code
        self.status = status
        super().__init__(code)


def _api_url() -> str:
    url = os.environ.get("DEMO_API_URL", "http://127.0.0.1:8765").rstrip("/")
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment):
            raise ValueError
        _ = parsed.port
    except ValueError:
        raise APIError("configuration_error") from None
    return url


async def _request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    headers = {"Accept": "application/json"}
    api_key = os.environ.get("DEMO_API_KEY")
    if api_key:
        headers["X-API-Key"] = api_key
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS, trust_env=False) as client:
            response = await client.request(method, _api_url() + path, headers=headers, json=body)
    except httpx.TimeoutException:
        raise APIError("timeout") from None
    except (httpx.HTTPError, ValueError):
        raise APIError("unavailable") from None
    status = response.status_code
    if not 200 <= status < 300:
        if status in (401, 403):
            code = "auth"
        elif status in (408, 504):
            code = "timeout"
        elif status in (502, 503):
            code = "unavailable"
        else:
            code = "http_error"
        raise APIError(code, status)
    if status == 204:
        return None
    try:
        return response.json()
    except ValueError:
        raise APIError("invalid_response") from None


def _item_path(item_id: str) -> str:
    if not item_id or item_id in (".", ".."):
        raise APIError("invalid_request")
    return "/items/" + quote(item_id, safe="")


def _result(data: dict[str, Any], *, error: bool = False) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
        structuredContent=data,
        isError=error,
    )


async def _invoke(operation: str, **arguments: str) -> CallToolResult:
    try:
        if operation == "read_item":
            value = await _request("GET", _item_path(arguments["item_id"]))
        elif operation == "approve_item":
            value = await _request("POST", _item_path(arguments["item_id"]) + "/approve", {"reason": arguments["reason"]})
        else:
            value = await _request("POST", "/probe", {"mode": arguments["mode"]})
        return _result({"result": value})
    except APIError as exc:
        error: dict[str, Any] = {"code": exc.code}
        if exc.status is not None:
            error["http_status"] = exc.status
        return _result({"error": error}, error=True)
    except Exception:
        # Never serialize exception text or traceback: it may contain secrets.
        return _result({"error": {"code": "internal_error"}}, error=True)


@mcp.tool()
async def read_item(item_id: str) -> CallToolResult:
    """Read an item from the demo API by its ID."""
    return await _invoke("read_item", item_id=item_id)


@mcp.tool()
async def approve_item(item_id: str, reason: str) -> CallToolResult:
    """Approve an item in the demo API, providing a reason."""
    return await _invoke("approve_item", item_id=item_id, reason=reason)


@mcp.tool()
async def probe(mode: str) -> CallToolResult:
    """Run the demo API probe in the specified mode."""
    return await _invoke("probe", mode=mode)


# FastMCP's input validation and unknown-tool errors may include client-supplied
# values in their text. Wrap its SDK handler so those failures are also safe,
# structured MCP errors, without bypassing SDK schema validation.
_sdk_call_handler = mcp._mcp_server.request_handlers[CallToolRequest]


async def _safe_call_handler(request: CallToolRequest) -> ServerResult:
    try:
        response = await _sdk_call_handler(request)
        result = response.root
        if isinstance(result, CallToolResult) and result.isError:
            structured = result.structuredContent
            if not isinstance(structured, dict) or not isinstance(structured.get("error"), dict):
                return ServerResult(_result({"error": {"code": "invalid_request"}}, error=True))
        return response
    except Exception:
        return ServerResult(_result({"error": {"code": "internal_error"}}, error=True))


mcp._mcp_server.request_handlers[CallToolRequest] = _safe_call_handler


if __name__ == "__main__":
    # SDK validation warnings can contain client-supplied tool names or values.
    logging.disable(logging.CRITICAL)
    mcp.run(transport="stdio")
