"""Contract tests for the orchestrator using in-memory protocol executors."""
from dataclasses import replace
from pathlib import Path
import sys

import pytest

# The project is a flat collection of modules, not an installed package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orchestrator import Orchestrator, TOOLS


class FakeExecutor:
    def __init__(self, tools=("read_item", "approve_item", "probe"), *,
                 discovery_error=None, output=None, call_error=None):
        self.tools = tools
        self.discovery_error = discovery_error
        self.output = {"status": "ok", "result": {"value": 42}} if output is None else output
        self.call_error = call_error
        self.discovery_calls = 0
        self.calls = []

    async def get_tools(self):
        self.discovery_calls += 1
        if self.discovery_error is not None:
            raise self.discovery_error
        return [{"name": name} for name in self.tools]

    async def call(self, name, arguments):
        self.calls.append((name, arguments.copy()))
        if self.call_error is not None:
            raise self.call_error
        return self.output


@pytest.fixture
def executors():
    return {"mcp": FakeExecutor(), "utcp": FakeExecutor()}


@pytest.mark.asyncio
async def test_hybrid_selects_preferred_paths(executors):
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    read = await orchestrator.invoke("read_item", {"item_id": "A-100"})
    approval = await orchestrator.invoke(
        "approve_item", {"item_id": "A-100", "reason": "reviewed"}, approved=True
    )
    assert read == {"tool_id": "read_item", "path": "utcp", "status": "ok", "result": {"value": 42}}
    assert approval == {"tool_id": "approve_item", "path": "mcp", "status": "ok", "result": {"value": 42}}
    assert executors["utcp"].calls == [("read_item", {"item_id": "A-100"})]
    assert executors["mcp"].calls == [("approve_item", {"item_id": "A-100", "reason": "reviewed"})]
    assert orchestrator.context == [read, approval]


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["mcp", "utcp"])
async def test_single_protocol_modes_use_only_that_protocol(variant, executors):
    orchestrator = Orchestrator(executors, variant=variant)
    await orchestrator.discover()
    other = "utcp" if variant == "mcp" else "mcp"
    assert executors[variant].discovery_calls == 1
    assert executors[other].discovery_calls == 0
    for name, args in [("read_item", {"item_id": "A"}),
                       ("approve_item", {"item_id": "A", "reason": "ok"})]:
        result = await orchestrator.invoke(name, args, approved=True)
        assert result["status"] == "ok"
        assert result["path"] == variant
    assert len(executors[variant].calls) == 2
    assert executors[other].calls == []


def test_unknown_variant_rejected(executors):
    with pytest.raises(ValueError, match="Unknown variant"):
        Orchestrator(executors, variant="other")


@pytest.mark.asyncio
@pytest.mark.parametrize("name,args", [
    ("read_item", {}),
    ("read_item", {"item_id": 12}),
    ("read_item", {"item_id": "bad/id"}),
    ("read_item", {"item_id": "x" * 41}),
    ("read_item", {"item_id": "A", "extra": "value"}),
    ("approve_item", {"item_id": "A", "reason": ""}),
    ("approve_item", {"item_id": "A", "reason": "x" * 201}),
    ("probe", {"mode": "unknown"}),
    ("probe", []),
])
async def test_invalid_parameters_fail_before_dispatch(name, args, executors):
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    result = await orchestrator.invoke(name, args, approved=True)
    assert result == {"tool_id": name, "path": None, "status": "error", "error": "invalid_parameters"}
    assert orchestrator.context == [result]
    assert all(not executor.calls for executor in executors.values())


@pytest.mark.asyncio
async def test_unknown_tool_and_approval_gate(executors):
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    unknown = await orchestrator.invoke("missing", {})
    denied = await orchestrator.invoke("approve_item", {"item_id": "A", "reason": "ok"})
    assert unknown == {"tool_id": "missing", "path": None, "status": "error", "error": "unknown_tool"}
    assert denied == {"tool_id": "approve_item", "path": None, "status": "error", "error": "not_authorized"}
    assert orchestrator.context == [unknown, denied]
    assert all(not executor.calls for executor in executors.values())


@pytest.mark.asyncio
async def test_discovery_required_and_failure_fails_closed(executors):
    orchestrator = Orchestrator(executors)
    before = await orchestrator.invoke("read_item", {"item_id": "A"})
    assert before["error"] == "path_unavailable"
    executors["utcp"].discovery_error = RuntimeError("unavailable")
    await orchestrator.discover()
    after = await orchestrator.invoke("read_item", {"item_id": "A"})
    assert after["path"] == "mcp" and after["status"] == "ok"
    assert executors["utcp"].calls == []
    assert executors["mcp"].calls == [("read_item", {"item_id": "A"})]
    executors["mcp"].discovery_error = RuntimeError("unavailable too")
    await orchestrator.discover()
    unavailable = await orchestrator.invoke("read_item", {"item_id": "A"})
    assert unavailable == {"tool_id": "read_item", "path": None, "status": "error", "error": "path_unavailable"}
    assert len(executors["mcp"].calls) == 1


@pytest.mark.asyncio
async def test_discovery_normalizes_qualified_names_and_requires_tool_advertisement(executors):
    executors["utcp"].tools = ("namespace.probe",)
    executors["mcp"].tools = ("namespace.read_item",)
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    assert (await orchestrator.invoke("read_item", {"item_id": "A"}))["path"] == "mcp"
    assert (await orchestrator.invoke("probe", {"mode": "ok"}))["path"] == "utcp"
    assert executors["mcp"].calls == [("read_item", {"item_id": "A"})]
    assert executors["utcp"].calls == [("probe", {"mode": "ok"})]


@pytest.mark.asyncio
async def test_only_allowed_paths_are_used_even_if_others_advertise_tool(monkeypatch, executors):
    monkeypatch.setitem(TOOLS, "read_item", replace(TOOLS["read_item"], allowed_paths=frozenset({"mcp"})))
    executors["mcp"].tools = ()
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    result = await orchestrator.invoke("read_item", {"item_id": "A"})
    assert result["error"] == "path_unavailable"
    assert all(not executor.calls for executor in executors.values())
    executors["mcp"].tools = ("read_item",)
    await orchestrator.discover()
    result = await orchestrator.invoke("read_item", {"item_id": "A"})
    assert result["path"] == "mcp" and result["status"] == "ok"
    assert not executors["utcp"].calls


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["mcp", "utcp"])
async def test_single_protocol_does_not_fall_back_on_unavailable(variant, executors):
    executors[variant].tools = ()
    orchestrator = Orchestrator(executors, variant)
    await orchestrator.discover()
    result = await orchestrator.invoke("read_item", {"item_id": "A"})
    assert result["error"] == "path_unavailable"
    assert all(not executor.calls for executor in executors.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,expected", [
    (TimeoutError("uncertain write"), "timeout"),
    (RuntimeError("write failed"), "execution_error"),
    ({"status": "error", "error": "write_error"}, "write_error"),
])
async def test_no_retry_or_fallback_after_dispatched_write(failure, expected, executors):
    primary = executors["mcp"]
    if isinstance(failure, Exception):
        primary.call_error = failure
    else:
        primary.output = failure
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    arguments = {"item_id": "A", "reason": "reviewed"}
    result = await orchestrator.invoke("approve_item", arguments, approved=True)
    assert result == {"tool_id": "approve_item", "path": "mcp", "status": "error", "error": expected}
    assert primary.calls == [("approve_item", arguments)]
    assert executors["utcp"].calls == []
    assert orchestrator.context == [result]


@pytest.mark.asyncio
async def test_read_timeout_does_not_fall_back(executors):
    executors["utcp"].call_error = TimeoutError("read timed out")
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    result = await orchestrator.invoke("read_item", {"item_id": "A"})
    assert result == {"tool_id": "read_item", "path": "utcp", "status": "error", "error": "timeout"}
    assert executors["utcp"].calls == [("read_item", {"item_id": "A"})]
    assert executors["mcp"].calls == []
    assert orchestrator.context == [result]


@pytest.mark.asyncio
@pytest.mark.parametrize("output", [None, [], "ok", {}, {"status": "pending"},
                                    {"status": "ok"}, {"result": 1}])
async def test_invalid_response_does_not_retry(output, executors):
    executors["utcp"].output = output
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    result = await orchestrator.invoke("read_item", {"item_id": "A"})
    assert result == {"tool_id": "read_item", "path": "utcp", "status": "error", "error": "invalid_response"}
    assert len(executors["utcp"].calls) == 1
    assert executors["mcp"].calls == []
    assert orchestrator.context == [result]


@pytest.mark.asyncio
async def test_normalized_result_and_error_context(executors):
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    executors["utcp"].output = {"status": "ok", "result": None, "extra": "discard"}
    ok = await orchestrator.invoke("probe", {"mode": "ok"})
    executors["utcp"].output = {"status": "error", "extra": "discard"}
    error = await orchestrator.invoke("probe", {"mode": "auth"})
    assert ok == {"tool_id": "probe", "path": "utcp", "status": "ok", "result": None}
    assert error == {"tool_id": "probe", "path": "utcp", "status": "error", "error": "tool_error"}
    assert orchestrator.context == [ok, error]


@pytest.mark.asyncio
async def test_secret_parameters_are_not_in_validation_or_exception_errors(executors):
    secret = "private-parameter-123"
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    validation = await orchestrator.invoke("read_item", {"item_id": "A", "secret": secret})
    executors["mcp"].call_error = RuntimeError(f"backend included reason: {secret}")
    execution = await orchestrator.invoke("approve_item", {"item_id": "A", "reason": secret}, approved=True)
    assert validation["error"] == "invalid_parameters"
    assert execution["error"] == "execution_error"
    assert secret not in repr([validation, execution, orchestrator.context])


@pytest.mark.asyncio
async def test_secret_parameters_are_not_in_returned_executor_error(executors):
    secret = "private-parameter-123"
    executors["mcp"].output = {"status": "error", "error": f"backend exposed: {secret}"}
    orchestrator = Orchestrator(executors)
    await orchestrator.discover()
    result = await orchestrator.invoke("approve_item", {"item_id": "A", "reason": secret}, approved=True)
    assert result["status"] == "error"
    assert secret not in repr(result)
    assert secret not in repr(orchestrator.context)
