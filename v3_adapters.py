"""V3: Adapter fuer die erweiterte Ticket-API. Erben von den V1-Adaptern; V1-Quellen bleiben unveraendert."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from jsonschema import Draft202012Validator
from utcp.utcp_client import UtcpClient

import v3_backend
from mcp_adapter import PersistentMCPAdapter
from utcp_adapter import AdapterError, UTCPAdapter
from v3_tools import UTCP_PATH_ARGS, V3_TOOLS

_VALIDATORS = {n: Draft202012Validator(p.schema) for n, p in V3_TOOLS.items()}


class V3MCPAdapter(PersistentMCPAdapter):
    def __init__(self, *, timeout_seconds: float = 30.0) -> None:
        super().__init__(timeout_seconds=timeout_seconds)
        self._server_path = Path(__file__).resolve().with_name("v3_mcp_server.py")


class V3UTCPAdapter(UTCPAdapter):
    def __init__(self, *, base_url: str | None = None, timeout_seconds: float = 5.0) -> None:
        super().__init__(base_url=base_url, timeout_seconds=timeout_seconds)

    async def _get_client(self):
        if self._client is None:
            async with self._lock:
                if self._client is None:
                    config = {"variables": {"demo_DEMO_API_KEY": os.getenv("DEMO_API_KEY", "")},
                              "manual_call_templates": [{"name": "demo", "call_template_type": "http",
                                                         "url": self._base_url + "/utcp", "http_method": "GET"}]}
                    client = await asyncio.wait_for(UtcpClient.create(config=config), self._timeout)
                    tools = await client.search_tools("", limit=100)
                    port = urlsplit(self._base_url).port
                    expected = {t["name"]: t["tool_call_template"]["url"] for t in v3_backend.manual(port)["tools"]}
                    actual = {t.name.split(".")[-1]: t.tool_call_template.url for t in tools}
                    if actual != expected:
                        await client.close()
                        raise AdapterError("unavailable", "UTCP manual unavailable or invalid")
                    self._client = client
        return self._client

    async def get_tools(self) -> list[dict[str, Any]]:
        try:
            client = await self._get_client()
            tools = await asyncio.wait_for(client.search_tools("", limit=100), self._timeout)
        except asyncio.TimeoutError:
            raise AdapterError("timeout", "UTCP discovery timed out") from None
        except aiohttp.ClientError:
            raise AdapterError("unavailable", "UTCP discovery failed") from None
        out = []
        for t in tools:
            name = t.name.split(".")[-1]
            if name in V3_TOOLS:
                props = V3_TOOLS[name].schema["properties"]
                out.append({"name": name, "description": t.description,
                            "inputSchema": {"type": "object", "properties": props, "required": list(props),
                                            "additionalProperties": False}})
        return out

    async def _invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in _VALIDATORS:
            raise AdapterError("tool_error", "Unknown tool")
        if not isinstance(arguments, dict) or not _VALIDATORS[name].is_valid(arguments):
            raise AdapterError("invalid_parameters", "Invalid tool arguments")
        if V3_TOOLS[name].mutating and not os.getenv("DEMO_API_KEY"):
            raise AdapterError("authentication", "Authentication failed")
        path_args = UTCP_PATH_ARGS[name]
        args = {k: arguments[k] for k in path_args}
        body = {k: v for k, v in arguments.items() if k not in path_args}
        if V3_TOOLS[name].mutating:
            args["body"] = body or {"confirm": "yes"}
        try:
            client = await self._get_client()
            result = await asyncio.wait_for(client.call_tool("demo." + name, args), self._timeout)
            if not isinstance(result, dict):
                raise AdapterError("invalid_response", "Invalid API response")
            return result
        except asyncio.TimeoutError:
            raise AdapterError("timeout", "Operation timed out") from None
        except aiohttp.ClientResponseError as exc:
            cat = {400: "invalid_parameters", 401: "authentication", 403: "authentication", 404: "not_found",
                   408: "timeout", 504: "timeout"}.get(exc.status, "tool_error")
            raise AdapterError(cat, "API request failed") from None
        except aiohttp.ClientError:
            raise AdapterError("unavailable", "API transport failed") from None
