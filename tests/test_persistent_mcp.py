"""Tests for the persistent MCP session used as fair benchmark variant."""
import pytest

from mcp_adapter import PersistentMCPAdapter
from orchestrator import Orchestrator
from test_integration import server, ITEM, API_KEY, recorded  # noqa: F401  (fixtures)


@pytest.mark.asyncio
async def test_session_is_reused_and_results_match(server):
    adapter = PersistentMCPAdapter(timeout_seconds=8)
    try:
        tools = await adapter.get_tools()
        assert {t["name"] for t in tools} == {"read_item", "approve_item", "probe"}
        session = adapter._session
        first = await adapter.call("read_item", {"item_id": ITEM})
        second = await adapter.call("read_item", {"item_id": ITEM})
        assert first == second and first["status"] == "ok"
        assert adapter._session is session  # same subprocess and session
    finally:
        await adapter.close()
    assert adapter._session is None


@pytest.mark.asyncio
async def test_error_normalization_identical_to_spawning_adapter(server):
    adapter = PersistentMCPAdapter(timeout_seconds=8)
    try:
        assert (await adapter.call("probe", {"mode": "auth"})) == {"status": "error", "error": "authentication"}
        assert (await adapter.call("read_item", {"item_id": "ZZZ"})) == {"status": "error", "error": "not_found"}
        assert (await adapter.call("read_item", {}))["status"] == "error"
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_orchestrator_with_persistent_mcp_gates_write(server):
    adapter = PersistentMCPAdapter(timeout_seconds=8)
    orch = Orchestrator({"mcp": adapter}, "mcp")
    try:
        await orch.discover()
        before = recorded(server)
        denied = await orch.invoke("approve_item", {"item_id": ITEM, "reason": "x"})
        assert denied["error"] == "not_authorized" and recorded(server) == before
        ok = await orch.invoke("approve_item", {"item_id": ITEM, "reason": "x"}, approved=True)
        assert ok["status"] == "ok" and ok["path"] == "mcp"
    finally:
        await adapter.close()
