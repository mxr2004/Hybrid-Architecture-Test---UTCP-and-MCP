"""Protokollunabhängige Registry, Auswahl und Ausführung für den Prototyp.

Adapter liefern discovery-Metadaten und normalisierte {status, result/error}-Werte.
Kein generischer Agent oder produktionsfähige Sicherheitslösung.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Protocol

from jsonschema import Draft202012Validator

from routing import select_path


class Executor(Protocol):
    async def get_tools(self) -> list[dict[str, Any]]: ...
    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ToolPolicy:
    name: str
    description: str
    schema: dict[str, Any]
    preferred: str
    allowed_paths: frozenset[str]
    mutating: bool = False
    requires_approval: bool = False


def object_schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required,
            "additionalProperties": False}


ITEM = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,40}$"}
TOOLS = {
    "read_item": ToolPolicy(
        "read_item", "Einen Beispieldatensatz lesen",
        object_schema({"item_id": ITEM}, ["item_id"]), "utcp", frozenset({"mcp", "utcp"})),
    "approve_item": ToolPolicy(
        "approve_item", "Einen Beispieldatensatz mit Begründung freigeben",
        object_schema({"item_id": ITEM, "reason": {"type": "string", "minLength": 1, "maxLength": 200, "pattern": "\\S"}},
                      ["item_id", "reason"]), "mcp", frozenset({"mcp", "utcp"}),
        mutating=True, requires_approval=True),
    "probe": ToolPolicy(
        "probe", "Fehler- und Authentifizierungsszenarien demonstrieren",
        object_schema({"mode": {"type": "string", "enum": ["ok", "auth", "timeout"]}}, ["mode"]),
        "utcp", frozenset({"mcp", "utcp"})),
}


class Orchestrator:
    def __init__(self, executors: dict[str, Executor], variant: str = "hybrid") -> None:
        if variant not in {"hybrid", "mcp", "utcp"}:
            raise ValueError("Unknown variant")
        self.executors = executors
        self.variant = variant
        self.available: dict[str, set[str]] = {}
        self.context: list[dict[str, Any]] = []
        self._unconfirmed_writes: set[tuple[str, str]] = set()

    async def discover(self) -> None:
        """Only successful discovery makes a path available; failures fail closed."""
        self.available = {}
        paths = self.executors if self.variant == "hybrid" else {self.variant: self.executors.get(self.variant)}
        for path, executor in paths.items():
            if executor is None:
                continue
            try:
                metadata = await executor.get_tools()
                self.available[path] = {entry["name"].split(".")[-1] for entry in metadata
                                        if isinstance(entry.get("name"), str)}
            except Exception:
                self.available[path] = set()

    async def invoke(self, name: str, arguments: dict[str, Any], *, approved: bool = False) -> dict[str, Any]:
        def finish(path: str | None, status: str, **fields: Any) -> dict[str, Any]:
            result = {"tool_id": name, "path": path, "status": status, **fields}
            self.context.append(result)
            return result

        policy = TOOLS.get(name)
        if policy is None:
            return finish(None, "error", error="unknown_tool")
        if not Draft202012Validator(policy.schema).is_valid(arguments):
            return finish(None, "error", error="invalid_parameters")
        if policy.requires_approval and not approved:
            return finish(None, "error", error="not_authorized")
        path = select_path(tool=name, preferred=policy.preferred, allowed_paths=policy.allowed_paths,
                           executors=self.executors, available=self.available, variant=self.variant)
        if path is None:
            return finish(None, "error", error="path_unavailable")
        # Selection is deterministic. No fallback after a dispatched operation;
        # in particular, an ambiguous timeout must never repeat a write.
        key = (name, json.dumps(arguments, sort_keys=True))
        if policy.mutating:
            if key in self._unconfirmed_writes:
                # Idempotency guard: an earlier identical write has an unknown outcome.
                return finish(None, "error", error="write_error")
            self._unconfirmed_writes.add(key)
        try:
            output = await self.executors[path].call(name, arguments)
            if not isinstance(output, dict) or output.get("status") not in {"ok", "error"}:
                return finish(path, "error", error="invalid_response")
            if output["status"] == "error":
                # Only predefined categories cross the trust boundary; arbitrary
                # backend messages can contain credentials or personal data.
                categories = {"invalid_parameters", "authentication", "not_authorized",
                              "timeout", "unavailable", "not_found", "invalid_response",
                              "tool_error", "execution_error", "write_error"}
                category = output.get("error")
                if category in {"invalid_parameters", "authentication", "not_authorized", "not_found"}:
                    self._unconfirmed_writes.discard(key)  # rejected: nothing was written
                return finish(path, "error", error=category if isinstance(category, str) and category in categories else "tool_error")
            if "result" not in output:
                return finish(path, "error", error="invalid_response")
            self._unconfirmed_writes.discard(key)
            return finish(path, "ok", result=output["result"])
        except TimeoutError:
            return finish(path, "error", error="timeout")
        except Exception:
            return finish(path, "error", error="execution_error")
