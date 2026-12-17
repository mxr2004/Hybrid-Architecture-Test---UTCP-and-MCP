"""Selector, idempotency guard, reconnect and environment allow-list."""
import os

import pytest

from mcp_adapter import PersistentMCPAdapter, _child_env
from orchestrator import Orchestrator
from routing import select_path
from test_integration import server, ITEM, recorded  # noqa: F401  (fixtures)


def sel(**kw):
    base = dict(tool="t", preferred="mcp", allowed_paths={"mcp", "utcp"}, executors={"mcp", "utcp"},
                available={"mcp": {"t"}, "utcp": {"t"}}, variant="hybrid")
    return select_path(**{**base, **kw})


def test_select_path_rules():
    assert sel() == "mcp"
    assert sel(preferred="utcp") == "utcp"
    assert sel(available={"mcp": set(), "utcp": {"t"}}) == "utcp"       # preferred not discovered
    assert sel(variant="utcp") == "utcp" and sel(variant="mcp", available={"utcp": {"t"}}) is None
    assert sel(allowed_paths={"utcp"}) == "utcp"                        # not admissible on mcp
    assert sel(executors=set()) is None


class FlakyWrite:
    def __init__(self):
        self.calls = 0

    async def get_tools(self):
        return [{"name": "approve_item"}]

    async def call(self, name, args):
        self.calls += 1
        if self.calls == 1:
            raise TimeoutError
        return {"status": "ok", "result": {"item": {}}}


@pytest.mark.asyncio
async def test_identical_write_blocked_after_unknown_outcome():
    ex = FlakyWrite()
    orch = Orchestrator({"mcp": ex}, "mcp")
    await orch.discover()
    args = {"item_id": ITEM, "reason": "x"}
    assert (await orch.invoke("approve_item", args, approved=True))["error"] == "timeout"
    again = await orch.invoke("approve_item", args, approved=True)
    assert again["error"] == "write_error" and ex.calls == 1             # not dispatched again
    other = await orch.invoke("approve_item", {**args, "reason": "y"}, approved=True)
    assert other["status"] == "ok" and ex.calls == 2                     # different write is allowed


@pytest.mark.asyncio
async def test_persistent_session_reconnects_after_failure(server):
    adapter = PersistentMCPAdapter(timeout_seconds=8)

    class Broken:
        async def call_tool(self, *a):
            raise RuntimeError("connection lost")

    try:
        await adapter.get_tools()
        adapter._session = Broken()
        assert (await adapter.call("read_item", {"item_id": ITEM})) == {"status": "error", "error": "unavailable"}
        assert adapter._session is None
        assert (await adapter.call("read_item", {"item_id": ITEM}))["status"] == "ok"   # fresh session
    finally:
        await adapter.close()


def test_mcp_child_env_is_allow_list(monkeypatch):
    monkeypatch.setenv("DEMO_API_KEY", "k")
    monkeypatch.setenv("SOME_OTHER_SECRET_TOKEN", "leak")
    env = _child_env()
    assert env.get("DEMO_API_KEY") == "k" and "SOME_OTHER_SECRET_TOKEN" not in env
