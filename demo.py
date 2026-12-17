"""Ausführbare Beispielabläufe für MCP-only, UTCP-only und Hybrid."""
from __future__ import annotations

import argparse
import asyncio
import json

from mcp_adapter import MCPAdapter
from utcp_adapter import UTCPAdapter
from orchestrator import Orchestrator


async def run(args: argparse.Namespace) -> int:
    executors = {}
    if args.variant in ("hybrid", "mcp"):
        executors["mcp"] = MCPAdapter()
    if args.variant in ("hybrid", "utcp"):
        executors["utcp"] = UTCPAdapter()
    agent = Orchestrator(executors, args.variant)
    await agent.discover()
    scenarios = {
        "read": [("read_item", {"item_id": "A-100"})],
        "controlled": [("approve_item", {"item_id": "A-100", "reason": "Demonstration"})],
        "mixed": [("read_item", {"item_id": "A-100"}),
                  ("approve_item", {"item_id": "A-100", "reason": "Demonstration"}),
                  ("read_item", {"item_id": "A-100"})],
        "invalid": [("read_item", {})],
        "auth": [("probe", {"mode": "auth"})],
        "timeout": [("probe", {"mode": "timeout"})],
    }
    failures = 0
    try:
        for name, arguments in scenarios[args.scenario]:
            result = await agent.invoke(name, arguments, approved=args.approve)
            print(json.dumps(result, ensure_ascii=False))
            failures += result["status"] != "ok"
            if failures and args.scenario == "mixed":
                break
    finally:
        for executor in executors.values():
            close = getattr(executor, "close", None)
            if close:
                await close()
    return 1 if failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=["hybrid", "mcp", "utcp"], default="hybrid")
    parser.add_argument("--scenario", choices=["read", "controlled", "mixed", "invalid", "auth", "timeout"], default="read")
    parser.add_argument("--approve", action="store_true", help="Freigabe der zustandsverändernden Demooperation")
    raise SystemExit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
