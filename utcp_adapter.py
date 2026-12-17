"""UTCP SDK adapter for the local demo API.

Dependencies: utcp==1.2.0, utcp-http==1.1.15. The service exposes its
UTCP manual at /utcp. The SDK HTTP transport expects POST payloads in a
single 'body' argument; this adapter maps the flat public operations to it.

    adapter = UTCPAdapter()  # DEMO_API_URL and DEMO_API_KEY from environment
    tools = await adapter.get_tools()
    result = await adapter.call('read_item', {'item_id': 'A-100'})
    # {'status': 'ok', 'result': {'item': ...}}
    # {'status': 'error', 'error': 'authentication' | 'timeout' | ...}
    await adapter.close()

Alternatively await read_item(item_id), approve_item(item_id, reason), or
probe(mode): these return the raw success object or raise AdapterError, whose
category and message fields contain no credentials. Timeouts of write calls
are ambiguous; callers must not automatically retry a dispatched write.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
from typing import Any
from urllib.parse import urlsplit

# SDK loggers may contain raw HTTP bodies, IDs, and credentials. Suppress
# both namespaces before importing the SDK; adapter errors are sanitized.
logging.getLogger("utcp").setLevel(logging.CRITICAL + 1)
logging.getLogger("utcp_http").setLevel(logging.CRITICAL + 1)

import aiohttp
from utcp.utcp_client import UtcpClient


class AdapterError(Exception):
    def __init__(self, category: str, message: str):
        self.category = category
        self.message = message
        super().__init__(message)


from jsonschema import Draft202012Validator
from orchestrator import TOOLS

# Single source of truth: the registry in orchestrator.py. The adapter validates
# independently of the orchestrator (defense in depth) but does not redefine schemas.
_SCHEMAS = {name: policy.schema["properties"] for name, policy in TOOLS.items()}
_VALIDATORS = {name: Draft202012Validator(policy.schema) for name, policy in TOOLS.items()}


def _validate(name: str, arguments: Any) -> None:
    if name not in _SCHEMAS:
        raise AdapterError("tool_error", "Unknown tool")
    if not isinstance(arguments, dict) or not _VALIDATORS[name].is_valid(arguments):
        raise AdapterError("invalid_parameters", "Invalid tool arguments")


class UTCPAdapter:
    def __init__(self, *, base_url: str | None = None, timeout_seconds: float = 1.0):
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        url = (base_url or os.getenv("DEMO_API_URL", "http://127.0.0.1:8765")).rstrip("/")
        parsed = urlsplit(url)
        try:
            loopback = parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname or "").is_loopback
            port = parsed.port
        except ValueError:
            loopback, port = False, None
        if (parsed.scheme != "http" or not loopback or port is None or parsed.path
                or parsed.query or parsed.fragment or parsed.username or parsed.password):
            raise ValueError("DEMO_API_URL must be an HTTP loopback origin with an explicit port")
        self._base_url = url
        self._timeout = timeout_seconds
        self._client = None
        self._lock = asyncio.Lock()

    async def _get_client(self):
        if self._client is None:
            async with self._lock:
                if self._client is None:
                    # SDK scopes template variables to the manual name ('demo').
                    config = {"variables": {"demo_DEMO_API_KEY": os.getenv("DEMO_API_KEY", "")},
                              "manual_call_templates": [{"name": "demo", "call_template_type": "http",
                                                         "url": self._base_url + "/utcp", "http_method": "GET"}]}
                    client = await asyncio.wait_for(UtcpClient.create(config=config), self._timeout)
                    # create() may succeed even if discovery failed. Fail closed,
                    # and only trust a manual for this exact local server/paths.
                    tools = await client.search_tools("", limit=100)
                    port = urlsplit(self._base_url).port
                    root = f"http://127.0.0.1:{port}"
                    expected = {"read_item": root + "/items/{item_id}",
                                "approve_item": root + "/items/{item_id}/approve",
                                "probe": root + "/probe"}
                    actual = {tool.name.split(".")[-1]: tool.tool_call_template.url for tool in tools}
                    if actual != expected:
                        await client.close()
                        raise AdapterError("unavailable", "UTCP manual unavailable or invalid")
                    self._client = client
        return self._client

    async def get_tools(self) -> list[dict[str, Any]]:
        """Discover actual registered SDK tools and expose the flat adapter schema."""
        try:
            client = await self._get_client()
            tools = await asyncio.wait_for(client.search_tools("", limit=100), self._timeout)
        except asyncio.TimeoutError:
            raise AdapterError("timeout", "UTCP discovery timed out") from None
        except aiohttp.ClientError:
            raise AdapterError("unavailable", "UTCP discovery failed") from None
        result = []
        for tool in tools:
            name = tool.name.split(".")[-1]
            if name not in _SCHEMAS:
                continue
            props = _SCHEMAS[name]
            result.append({"name": name, "description": tool.description,
                           "inputSchema": {"type": "object", "properties": props,
                                           "required": list(props), "additionalProperties": False}})
        return result

    async def _invoke(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        _validate(name, arguments)
        if name == "approve_item":
            if not os.getenv("DEMO_API_KEY"):
                raise AdapterError("authentication", "Authentication failed")
            args = {"item_id": arguments["item_id"], "body": {"reason": arguments["reason"]}}
        elif name == "probe":
            args = {"body": {"mode": arguments["mode"]}}
        else:
            args = arguments
        try:
            client = await self._get_client()
            result = await asyncio.wait_for(client.call_tool("demo." + name, args), self._timeout)
            if not isinstance(result, dict):
                raise AdapterError("invalid_response", "Invalid API response")
            return result
        except asyncio.TimeoutError:
            raise AdapterError("timeout", "Operation timed out") from None
        except aiohttp.ClientResponseError as exc:
            category = {400: "invalid_parameters", 401: "authentication", 403: "authentication", 404: "not_found",
                        408: "timeout", 504: "timeout"}.get(exc.status, "tool_error")
            # Do not echo remote error bodies, URLs, request headers, or credentials.
            raise AdapterError(category, "API request failed") from None
        except aiohttp.ClientError:
            raise AdapterError("unavailable", "API transport failed") from None

    async def read_item(self, item_id: str) -> dict[str, Any]:
        return await self._invoke("read_item", {"item_id": item_id})

    async def approve_item(self, item_id: str, reason: str) -> dict[str, Any]:
        return await self._invoke("approve_item", {"item_id": item_id, "reason": reason})

    async def probe(self, mode: str) -> dict[str, Any]:
        return await self._invoke("probe", {"mode": mode})

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            return {"status": "ok", "result": await self._invoke(name, arguments)}
        except AdapterError as exc:
            return {"status": "error", "error": exc.category}
        except Exception:
            return {"status": "error", "error": "execution_error"}

    async def close(self) -> None:
        async with self._lock:
            if self._client is not None:
                client, self._client = self._client, None
                await client.close()


if __name__ == "__main__":
    async def demo():
        adapter = UTCPAdapter()
        try:
            print(json.dumps(await adapter.get_tools(), ensure_ascii=False))
            print(json.dumps(await adapter.call("read_item", {"item_id": "A-100"}), ensure_ascii=False))
        finally:
            await adapter.close()
    asyncio.run(demo())
