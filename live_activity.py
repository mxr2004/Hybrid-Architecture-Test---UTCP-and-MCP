"""Process-local, in-memory activity feed for live tool calls.

Records only metadata: kind, tool id, protocol path, variant, state, error
category and timings. Never inputs, results, prompts or secrets. The feed is
volatile (lost on restart) and is a display aid, not an audit trail or a
measurement source; benchmark numbers come from the benchmark report.
"""
from __future__ import annotations

import secrets
import threading
import time
from datetime import datetime, timezone

MAX_ENTRIES = 1000


class ActivityFeed:
    def __init__(self):
        self._lock = threading.Lock()
        self._entries: list[dict] = []
        self._seq = 0
        self._source = None
        self._epoch = secrets.token_urlsafe(8)

    def begin_run(self, source: str, reset: bool = True):
        """Select the source of following entries; clear when asked or on change."""
        with self._lock:
            if reset or self._source != source:
                self._entries = []
                self._epoch = secrets.token_urlsafe(8)
            self._source = source

    def begin(self, kind: str, tool_id, path, variant) -> int:
        with self._lock:
            self._seq += 1
            self._entries.append({
                'seq': self._seq, 'kind': kind, 'tool_id': tool_id, 'path': path,
                'variant': variant, 'state': 'running', 'error': None,
                'started_at': datetime.now(timezone.utc).isoformat(),
                'duration_ms': None, '_t0': time.perf_counter_ns()})
            del self._entries[:-MAX_ENTRIES]
            return self._seq

    def finish(self, seq: int, status: str, error=None, duration_ms=None):
        with self._lock:
            for entry in reversed(self._entries):
                if entry['seq'] == seq and entry['state'] == 'running':
                    if duration_ms is None:
                        duration_ms = (time.perf_counter_ns() - entry['_t0']) / 1_000_000
                    entry['state'] = 'ok' if status == 'ok' else 'error'
                    entry['error'] = error if status != 'ok' else None
                    entry['duration_ms'] = duration_ms
                    return

    def record(self, kind, tool_id, path, variant, status, error, duration_ms):
        """Entry that was never running (e.g. rejected before dispatch)."""
        self.finish(self.begin(kind, tool_id, path, variant), status, error, duration_ms)

    def snapshot(self) -> dict:
        now = time.perf_counter_ns()
        with self._lock:
            entries = []
            for e in self._entries:
                item = {k: v for k, v in e.items() if k != '_t0'}
                if e['state'] == 'running':
                    item['elapsed_ms'] = (now - e['_t0']) / 1_000_000
                entries.append(item)
            return {'source': self._source, 'epoch': self._epoch, 'entries': entries,
                    'running': any(e['state'] == 'running' for e in entries)}


FEED = ActivityFeed()
