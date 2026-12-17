"""V3: MCP-stdio-Server fuer die erweiterte Ticket-API (v3_backend.py). Gleiche Fehlerabbildung wie mcp_server.py."""
from __future__ import annotations

import json
import logging
import os
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolRequest, CallToolResult, ServerResult, TextContent

mcp = FastMCP("v3-tickets", log_level="WARNING")
logging.getLogger("httpx").setLevel(logging.WARNING)


class APIError(Exception):
    def __init__(self, code, status=None):
        self.code, self.status = code, status
        super().__init__(code)


def _api_url():
    url = os.environ.get("DEMO_API_URL", "http://127.0.0.1:8766").rstrip("/")
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise APIError("configuration_error")
    return url


async def _request(method, path, body=None):
    headers = {"Accept": "application/json"}
    key = os.environ.get("DEMO_API_KEY")
    if key:
        headers["X-API-Key"] = key
    try:
        async with httpx.AsyncClient(timeout=10.0, trust_env=False) as c:
            r = await c.request(method, _api_url() + path, headers=headers, json=body)
    except httpx.TimeoutException:
        raise APIError("timeout") from None
    except (httpx.HTTPError, ValueError):
        raise APIError("unavailable") from None
    if not 200 <= r.status_code < 300:
        code = "auth" if r.status_code in (401, 403) else "timeout" if r.status_code in (408, 504) else \
            "unavailable" if r.status_code in (502, 503) else "http_error"
        raise APIError(code, r.status_code)
    try:
        return r.json()
    except ValueError:
        raise APIError("invalid_response") from None


def _q(v):
    if not v or v in (".", ".."):
        raise APIError("invalid_request")
    return quote(v, safe="")


def _result(data, *, error=False):
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
                          structuredContent=data, isError=error)


async def _run(coro):
    try:
        return _result({"result": await coro})
    except APIError as exc:
        e: dict[str, Any] = {"code": exc.code}
        if exc.status is not None:
            e["http_status"] = exc.status
        return _result({"error": e}, error=True)
    except Exception:
        return _result({"error": {"code": "internal_error"}}, error=True)


@mcp.tool()
async def list_tickets(status: str) -> CallToolResult:
    """Tickets nach Status auflisten (open, closed oder all); liefert Kurzangaben."""
    return await _run(_request("GET", "/tickets/status/" + _q(status)))


@mcp.tool()
async def read_ticket(ticket_id: str) -> CallToolResult:
    """Ein Ticket mit Beschreibung und Kommentaren lesen."""
    return await _run(_request("GET", "/tickets/" + _q(ticket_id)))


@mcp.tool()
async def search_tickets(query: str) -> CallToolResult:
    """Tickets nach einem einzelnen Stichwort in Titel oder Beschreibung suchen."""
    return await _run(_request("GET", "/search/" + _q(query)))


@mcp.tool()
async def list_users() -> CallToolResult:
    """Alle Nutzer mit Zahl ihrer offenen Tickets auflisten."""
    return await _run(_request("GET", "/users"))


@mcp.tool()
async def read_user(user_id: str) -> CallToolResult:
    """Einen Nutzer lesen."""
    return await _run(_request("GET", "/users/" + _q(user_id)))


@mcp.tool()
async def add_comment(ticket_id: str, text: str) -> CallToolResult:
    """Ein Ticket kommentieren."""
    return await _run(_request("POST", f"/tickets/{_q(ticket_id)}/comments", {"text": text}))


@mcp.tool()
async def assign_ticket(ticket_id: str, user_id: str) -> CallToolResult:
    """Ein Ticket einem Nutzer zuweisen."""
    return await _run(_request("POST", f"/tickets/{_q(ticket_id)}/assign", {"user_id": user_id}))


@mcp.tool()
async def close_ticket(ticket_id: str, resolution: str) -> CallToolResult:
    """Ein Ticket mit einer Loesung schliessen; erfordert Freigabe."""
    return await _run(_request("POST", f"/tickets/{_q(ticket_id)}/close", {"resolution": resolution}))


@mcp.tool()
async def delete_ticket(ticket_id: str) -> CallToolResult:
    """Ein Ticket endgueltig loeschen; erfordert Freigabe."""
    return await _run(_request("POST", f"/tickets/{_q(ticket_id)}/delete", {"confirm": True}))


@mcp.tool()
async def send_notification(user_id: str, text: str) -> CallToolResult:
    """Eine Benachrichtigung an einen Nutzer senden; erfordert Freigabe."""
    return await _run(_request("POST", "/notify", {"user_id": user_id, "text": text}))


_sdk = mcp._mcp_server.request_handlers[CallToolRequest]


async def _safe(request):
    try:
        response = await _sdk(request)
        r = response.root
        if isinstance(r, CallToolResult) and r.isError:
            s = r.structuredContent
            if not isinstance(s, dict) or not isinstance(s.get("error"), dict):
                return ServerResult(_result({"error": {"code": "invalid_request"}}, error=True))
        return response
    except Exception:
        return ServerResult(_result({"error": {"code": "internal_error"}}, error=True))


mcp._mcp_server.request_handlers[CallToolRequest] = _safe

if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    mcp.run(transport="stdio")
