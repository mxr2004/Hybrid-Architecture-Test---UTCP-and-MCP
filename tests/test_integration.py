"""End-to-end tests: real loopback API, MCP stdio server and UTCP SDK."""
from copy import deepcopy
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import socket
import threading
from types import SimpleNamespace

import pytest
import pytest_asyncio

# The application is a flat collection of modules, not an installed package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import api
from mcp_adapter import MCPAdapter
from orchestrator import Orchestrator
from utcp_adapter import UTCPAdapter


API_KEY = "integration-demo-key"
WRONG_KEY = "integration-wrong-key"
ITEM = "A-100"


@pytest.fixture
def server(monkeypatch):
    """Run the actual Handler on an OS-assigned loopback port, with isolated state.

    The handler's environment is isolated from the clients' environment so a
    deliberately wrong client key can be tested against the real auth check.
    """
    requests = []
    requests_lock = threading.Lock()

    class RecordingHandler(api.Handler):
        def record(self):
            with requests_lock:
                requests.append((self.command, self.path, self.headers.get("X-API-Key")))

        def do_GET(self):
            self.record()
            super().do_GET()

        def do_POST(self):
            self.record()
            super().do_POST()

    with api._LOCK:
        old_items = deepcopy(api._ITEMS)
        api._ITEMS.clear()
        api._ITEMS[ITEM] = {"item_id": ITEM, "status": "pending", "reason": None}
    monkeypatch.setattr(api, "os", SimpleNamespace(environ={"DEMO_API_KEY": API_KEY}))
    monkeypatch.setenv("DEMO_API_KEY", API_KEY)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RecordingHandler)
    # Wait for in-flight timeout requests to finish on server_close.
    httpd.daemon_threads = False
    monkeypatch.setenv("DEMO_API_URL", f"http://127.0.0.1:{httpd.server_address[1]}")
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(requests=requests, lock=requests_lock)
    finally:
        httpd.shutdown()
        thread.join(timeout=5)
        httpd.server_close()
        with api._LOCK:
            api._ITEMS.clear()
            api._ITEMS.update(old_items)
        assert not thread.is_alive()


def recorded(server):
    with server.lock:
        return list(server.requests)


@pytest_asyncio.fixture
async def executors(server):
    clients = {"mcp": MCPAdapter(timeout_seconds=8),
               "utcp": UTCPAdapter(timeout_seconds=1)}
    try:
        yield clients
    finally:
        await clients["utcp"].close()


@pytest.mark.asyncio
async def test_real_discovery_and_fail_closed_before_discovery(server, executors):
    orchestrator = Orchestrator(executors, "hybrid")
    before = await orchestrator.invoke("read_item", {"item_id": ITEM})
    assert before["error"] == "path_unavailable"
    assert recorded(server) == []

    # Query both actual SDKs, including the MCP schemas and UTCP's flat schema.
    for client in executors.values():
        tools = await client.get_tools()
        assert {t["name"].split(".")[-1] for t in tools} == {"read_item", "approve_item", "probe"}
        for tool in tools:
            assert tool["inputSchema"]["type"] == "object"
    await orchestrator.discover()
    assert orchestrator.available == {"mcp": {"read_item", "approve_item", "probe"},
                                      "utcp": {"read_item", "approve_item", "probe"}}
    assert any(method == "GET" and path == "/utcp" for method, path, _ in recorded(server))


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["mcp", "utcp", "hybrid"])
async def test_operations_and_approval_gate(server, executors, variant):
    orchestrator = Orchestrator(executors, variant)
    await orchestrator.discover()
    read_path = "utcp" if variant == "hybrid" else variant
    approve_path = "mcp" if variant == "hybrid" else variant
    read = await orchestrator.invoke("read_item", {"item_id": ITEM})
    assert (read["status"], read["path"]) == ("ok", read_path)
    assert read["result"]["item"] == {"item_id": ITEM, "status": "pending", "reason": None}
    probe = await orchestrator.invoke("probe", {"mode": "ok"})
    assert (probe["status"], probe["path"], probe["result"]) == (
        "ok", read_path, {"mode": "ok", "status": "ok"})

    args = {"item_id": ITEM, "reason": "reviewed"}
    before = recorded(server)
    denied = await orchestrator.invoke("approve_item", args)
    assert (denied["status"], denied["error"], denied["path"]) == ("error", "not_authorized", None)
    assert recorded(server) == before  # Not even an HTTP request was sent.
    unchanged = await orchestrator.invoke("read_item", {"item_id": ITEM})
    assert unchanged["result"]["item"]["status"] == "pending"

    approved = await orchestrator.invoke("approve_item", args, approved=True)
    assert (approved["status"], approved["path"]) == ("ok", approve_path)
    assert approved["result"]["item"] == {"item_id": ITEM, "status": "approved", "reason": "reviewed"}
    reread = await orchestrator.invoke("read_item", {"item_id": ITEM})
    assert reread["result"]["item"] == approved["result"]["item"]
    assert ("POST", f"/items/{ITEM}/approve", API_KEY) in recorded(server)


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["mcp", "utcp", "hybrid"])
async def test_invalid_and_error_responses(server, executors, variant):
    orchestrator = Orchestrator(executors, variant)
    await orchestrator.discover()
    snapshot = recorded(server)
    for name, args, expected in [
        ("unknown", {}, "unknown_tool"),
        ("read_item", {"item_id": "../bad"}, "invalid_parameters"),
        ("read_item", {"item_id": ITEM, "extra": True}, "invalid_parameters"),
        ("approve_item", {"item_id": ITEM}, "invalid_parameters"),
        ("probe", {"mode": "wrong"}, "invalid_parameters"),
    ]:
        result = await orchestrator.invoke(name, args, approved=True)
        assert (result["status"], result["path"], result["error"]) == ("error", None, expected)
    assert recorded(server) == snapshot
    # Whitespace-only reasons must be rejected before dispatch.
    whitespace = await orchestrator.invoke(
        "approve_item", {"item_id": ITEM, "reason": "   "}, approved=True)
    assert (whitespace["status"], whitespace["path"], whitespace["error"]) == (
        "error", None, "invalid_parameters")
    assert recorded(server) == snapshot
    path = "utcp" if variant == "hybrid" else variant
    for mode, category in [("auth", "authentication"), ("timeout", "timeout")]:
        result = await orchestrator.invoke("probe", {"mode": mode})
        assert (result["status"], result["path"], result["error"]) == ("error", path, category)
    missing = await orchestrator.invoke("read_item", {"item_id": "not-found"})
    assert (missing["status"], missing["path"], missing["error"]) == ("error", path, "not_found")


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["mcp", "utcp", "hybrid"])
async def test_real_api_rejects_wrong_key(server, monkeypatch, executors, variant):
    # Set before discovery: UTCP captures credentials when creating its SDK client.
    monkeypatch.setenv("DEMO_API_KEY", WRONG_KEY)
    orchestrator = Orchestrator(executors, variant)
    await orchestrator.discover()
    result = await orchestrator.invoke("approve_item", {"item_id": ITEM, "reason": "reviewed"}, approved=True)
    assert (result["status"], result["path"], result["error"]) == (
        "error", "mcp" if variant == "hybrid" else variant, "authentication")
    assert ("POST", f"/items/{ITEM}/approve", WRONG_KEY) in recorded(server)
    read = await orchestrator.invoke("read_item", {"item_id": ITEM})
    assert read["result"]["item"]["status"] == "pending"
    assert WRONG_KEY not in repr(orchestrator.context)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["mcp", "utcp"])
async def test_hybrid_uses_available_real_path(server, executors, path):
    # Hybrid uses the other protocol if the preferred one is not configured.
    orchestrator = Orchestrator({path: executors[path]}, "hybrid")
    await orchestrator.discover()
    assert orchestrator.available[path] == {"read_item", "approve_item", "probe"}
    for name, args in [("read_item", {"item_id": ITEM}),
                       ("approve_item", {"item_id": ITEM, "reason": "fallback"})]:
        result = await orchestrator.invoke(name, args, approved=True)
        assert (result["status"], result["path"]) == ("ok", path)


@pytest.mark.asyncio
async def test_failed_discovery_fails_closed_and_hybrid_uses_mcp(server, executors):
    # Reserve, but do not listen on, a second port: connections are refused.
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        dead_url = f"http://127.0.0.1:{unused.getsockname()[1]}"
        broken = UTCPAdapter(base_url=dead_url, timeout_seconds=1)
        try:
            orchestrator = Orchestrator({"mcp": executors["mcp"], "utcp": broken}, "hybrid")
            await orchestrator.discover()
            assert orchestrator.available["utcp"] == set()
            assert "read_item" in orchestrator.available["mcp"]
            result = await orchestrator.invoke("read_item", {"item_id": ITEM})
            assert (result["status"], result["path"]) == ("ok", "mcp")
            assert result["result"]["item"]["status"] == "pending"
        finally:
            await broken.close()
