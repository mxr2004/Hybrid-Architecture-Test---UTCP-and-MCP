"""Simple async MCP client for the companion stdio server.

    adapter = MCPAdapter()
    tools = await adapter.get_tools()  # list of MCP tool metadata dictionaries
    result = await adapter.call("read_item", {"item_id": "123"})

call returns {"status": "ok", "result": ...} or
{"status": "error", "error": category}. Tool failures use the server's
structured MCP isError response; connection failures are also normalized.
MCPAdapter opens and closes its own MCP subprocess and session per operation.
PersistentMCPAdapter keeps one subprocess and session open until close() and
exists as a fairer comparison variant for the benchmark (bench_local.py). Both
subprocesses receive only DEMO_API_URL and DEMO_API_KEY (plus the SDK's safe defaults).
"""

from __future__ import annotations

from datetime import timedelta
import asyncio
from contextlib import AsyncExitStack
import os
from pathlib import Path
import sys
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError


_FORWARDED_ENV = ("DEMO_API_URL", "DEMO_API_KEY")


def _child_env() -> dict[str, str]:
    """Only the variables the server needs; the SDK adds its own safe defaults (PATH, HOME, ...)."""
    return {k: os.environ[k] for k in _FORWARDED_ENV if k in os.environ}


class MCPAdapter:
    """Launch the local FastMCP server and communicate via MCP over stdio."""

    def __init__(self, *, timeout_seconds: float = 30.0) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._timeout = timedelta(seconds=timeout_seconds)
        self._server_path = Path(__file__).resolve().with_name("mcp_server.py")

    def _parameters(self) -> StdioServerParameters:
        return StdioServerParameters(
            command=sys.executable,
            args=["-u", str(self._server_path)],
            env=_child_env(),
        )

    async def get_tools(self) -> list[dict[str, Any]]:
        """List server tools, including their MCP JSON input schemas."""
        async with stdio_client(self._parameters()) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=self._timeout) as session:
                await session.initialize()
                result = await session.list_tools()
                return [tool.model_dump(by_alias=True, exclude_none=True) for tool in result.tools]

    async def call(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call a tool and normalize its MCP result for the orchestrator."""
        try:
            async with stdio_client(self._parameters()) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=self._timeout) as session:
                    await session.initialize()
                    result = await session.call_tool(tool_name, arguments)
        except TimeoutError:
            return {"status": "error", "error": "timeout"}
        except McpError as exc:
            category = "timeout" if exc.error.code == 408 else "unavailable"
            return {"status": "error", "error": category}
        except Exception:
            # Avoid leaking transport exception details, URLs, or credentials.
            return {"status": "error", "error": "unavailable"}

        return _normalize(result)


def _normalize(result: Any) -> dict[str, Any]:
    data = result.structuredContent
    if not isinstance(data, dict):
        return {"status": "error", "error": "invalid_response"}
    if result.isError:
        details = data.get("error")
        if not isinstance(details, dict):
            return {"status": "error", "error": "invalid_response"}
        code = details.get("code")
        mapping = {"auth": "authentication", "timeout": "timeout",
                   "unavailable": "unavailable", "invalid_request": "invalid_parameters",
                   "configuration_error": "unavailable", "invalid_response": "invalid_response",
                   "internal_error": "tool_error"}
        if code == "http_error":
            category = {400: "invalid_parameters", 404: "not_found"}.get(
                details.get("http_status"), "tool_error")
        else:
            category = mapping.get(code, "invalid_response") if isinstance(code, str) else "invalid_response"
        return {"status": "error", "error": category}
    if "result" not in data:
        return {"status": "error", "error": "invalid_response"}
    return {"status": "ok", "result": data["result"]}


class PersistentMCPAdapter(MCPAdapter):
    """Reuses one stdio subprocess and one initialized session for all operations.

    Discovery and calls share the connection, so process start and initialize
    are paid once. Opened lazily; the owning task must call close(). Errors that
    indicate a broken connection discard the session so a later call reconnects.
    """

    def __init__(self, *, timeout_seconds: float = 30.0) -> None:
        super().__init__(timeout_seconds=timeout_seconds)
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._lock = asyncio.Lock()

    async def _ensure(self) -> ClientSession:
        async with self._lock:
            if self._session is None:
                stack = AsyncExitStack()
                try:
                    read, write = await stack.enter_async_context(stdio_client(self._parameters()))
                    session = await stack.enter_async_context(
                        ClientSession(read, write, read_timeout_seconds=self._timeout))
                    await session.initialize()
                except BaseException:
                    await stack.aclose()
                    raise
                self._stack, self._session = stack, session
            return self._session

    async def get_tools(self) -> list[dict[str, Any]]:
        session = await self._ensure()
        result = await session.list_tools()
        return [tool.model_dump(by_alias=True, exclude_none=True) for tool in result.tools]

    async def call(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            session = await self._ensure()
            result = await session.call_tool(tool_name, arguments)
        except TimeoutError:
            return {"status": "error", "error": "timeout"}
        except McpError as exc:
            category = "timeout" if exc.error.code == 408 else "unavailable"
            return {"status": "error", "error": category}
        except Exception:
            await self.close()
            return {"status": "error", "error": "unavailable"}
        return _normalize(result)

    async def close(self) -> None:
        async with self._lock:
            stack, self._stack, self._session = self._stack, None, None
        if stack is not None:
            try:
                await stack.aclose()
            except Exception:
                pass
