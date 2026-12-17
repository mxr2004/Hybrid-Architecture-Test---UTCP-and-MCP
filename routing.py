"""Protocol selector shared by the demo and the live orchestrator.

Pure function: no I/O, deterministic. Selection considers admissibility
(allowed_paths, variant) and availability (successful discovery) before any
dispatch; it never reacts to the outcome of a call.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping


def select_path(*, tool: str, preferred: str, allowed_paths: Collection[str], executors: Collection[str],
                available: Mapping[str, Collection[str]], variant: str) -> str | None:
    """Return the path to dispatch on, or None if no admissible and available path exists."""
    candidates = sorted(p for p in allowed_paths
                        if p in executors and tool in available.get(p, ())
                        and (variant == "hybrid" or p == variant))
    if not candidates:
        return None
    return preferred if preferred in candidates else candidates[0]
