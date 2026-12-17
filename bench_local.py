"""Lokaler, reproduzierbarer Benchmark ohne externe Dienste und ohne LLM.

Misst diese Implementierung (nicht die Protokolle allgemein) gegen die lokale Demo-API
auf dem Loopback-Interface. Es werden keine Zugangsdaten benoetigt und keine externen
Schreiboperationen ausgefuehrt; der Schreibaufruf aendert nur den Speicher der lokalen
Demo-API.

Experimente (--experiment):
  cold      Szenario "mixed" (read, approve, read) mit frischen Adaptern je Durchlauf
  warm      wiederholte Einzelaufrufe nach Discovery (Warm-up verworfen)
  scale     Discovery-Kosten und Discovery-Nutzlast in Abhaengigkeit der Tool-Anzahl
  matrix    funktionale Pruefung (Fehler, Ausfaelle, Freigabe, doppelte Schreibzugriffe)
  all       alle Experimente

Ausgabe: eval-results/<experiment>.csv bzw. matrix.json, meta.json.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import platform
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import logging

import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
API_KEY = "bench-local-key"
ITEM = "A-100"
CONFIGS = ("direct_http", "mcp_spawn", "mcp_persist", "utcp", "hybrid_spawn", "hybrid_persist")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def api_process():
    """Own OS process for the demo API so that its work does not share our GIL."""
    port = free_port()
    env = {**os.environ, "DEMO_API_KEY": API_KEY}
    proc = subprocess.Popen([sys.executable, str(ROOT / "api.py"), "--port", str(port)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(url + "/utcp", timeout=0.5, trust_env=False).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        else:
            raise RuntimeError("API did not start")
        os.environ["DEMO_API_URL"], os.environ["DEMO_API_KEY"] = url, API_KEY
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=5)


class Timed:
    """Wraps an executor and records the duration of each executor-level operation."""

    def __init__(self, inner):
        self.inner, self.log = inner, []

    async def get_tools(self):
        t = time.perf_counter_ns()
        try:
            return await self.inner.get_tools()
        finally:
            self.log.append(("discover", time.perf_counter_ns() - t))

    async def call(self, name, arguments):
        t = time.perf_counter_ns()
        try:
            return await self.inner.call(name, arguments)
        finally:
            self.log.append(("call", time.perf_counter_ns() - t))

    async def close(self):
        close = getattr(self.inner, "close", None)
        if close:
            await close()


class DirectHTTP:
    """Reference without any tool protocol: plain HTTP requests against the API."""

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=10, trust_env=False)
        self.base = os.environ["DEMO_API_URL"]

    async def get_tools(self):
        r = await self.client.get(self.base + "/utcp")
        return [{"name": t["name"]} for t in r.json()["tools"]]

    async def call(self, name, args):
        if name == "read_item":
            r = await self.client.get(f"{self.base}/items/{args['item_id']}")
        else:
            r = await self.client.post(f"{self.base}/items/{args['item_id']}/approve",
                                       json={"reason": args["reason"]}, headers={"X-API-Key": API_KEY})
        return {"status": "ok", "result": r.json()} if r.status_code == 200 else {"status": "error", "error": "tool_error"}

    async def close(self):
        await self.client.aclose()


def build(config, *, mcp_cls=None, utcp_kwargs=None):
    """Return (variant, {path: Timed executor})."""
    from mcp_adapter import MCPAdapter, PersistentMCPAdapter
    from utcp_adapter import UTCPAdapter
    mcp_c = mcp_cls or (PersistentMCPAdapter if config.endswith("persist") else MCPAdapter)
    if config == "direct_http":
        return "direct", {"direct": Timed(DirectHTTP())}
    if config.startswith("mcp"):
        return "mcp", {"mcp": Timed(mcp_c())}
    if config == "utcp":
        return "utcp", {"utcp": Timed(UTCPAdapter(**(utcp_kwargs or {})))}
    return "hybrid", {"mcp": Timed(mcp_c()), "utcp": Timed(UTCPAdapter(**(utcp_kwargs or {})))}


class DirectOrch:
    """Minimal stand-in so that direct_http uses the same measurement code path."""

    def __init__(self, ex):
        self.ex = ex["direct"]

    async def discover(self):
        await self.ex.get_tools()

    async def invoke(self, name, args, approved=False):
        out = await self.ex.call(name, args)
        return {"tool_id": name, "path": "direct", **out}


def make_orch(config):
    from orchestrator import Orchestrator
    variant, execs = build(config)
    orch = DirectOrch(execs) if variant == "direct" else Orchestrator(execs, variant)
    return orch, execs


async def close_all(execs):
    for e in execs.values():
        await e.close()


def ms(ns):
    return ns / 1e6


async def cold_run(config, rnd, rows):
    t_start = time.perf_counter_ns()
    orch, execs = make_orch(config)
    t = time.perf_counter_ns()
    await orch.discover()
    rows.append(dict(experiment="cold", config=config, round=rnd, step="discover", tool="-", path="-", status="ok",
                     error="", total_ms=ms(time.perf_counter_ns() - t), executor_ms=ms(sum(d for e in execs.values() for k, d in e.log if k == "discover"))))
    for e in execs.values():
        e.log.clear()
    steps = [("read_item", {"item_id": ITEM}), ("approve_item", {"item_id": ITEM, "reason": "Benchmark"}),
             ("read_item", {"item_id": ITEM})]
    for i, (name, args) in enumerate(steps):
        t = time.perf_counter_ns()
        res = await orch.invoke(name, args, approved=True)
        total = time.perf_counter_ns() - t
        ex_ns = sum(d for e in execs.values() for k, d in e.log if k == "call")
        for e in execs.values():
            e.log.clear()
        rows.append(dict(experiment="cold", config=config, round=rnd, step=f"call{i + 1}", tool=name, path=res.get("path"),
                         status=res["status"], error=res.get("error", ""), total_ms=ms(total), executor_ms=ms(ex_ns)))
    t = time.perf_counter_ns()
    await close_all(execs)
    rows.append(dict(experiment="cold", config=config, round=rnd, step="close", tool="-", path="-", status="ok", error="",
                     total_ms=ms(time.perf_counter_ns() - t), executor_ms=""))
    rows.append(dict(experiment="cold", config=config, round=rnd, step="scenario_total", tool="-", path="-", status="ok", error="",
                     total_ms=ms(time.perf_counter_ns() - t_start), executor_ms=""))


async def warm_series(config, rnd, rows, op, warmup, n):
    orch, execs = make_orch(config)
    await orch.discover()
    args = {"item_id": ITEM} if op == "read_item" else {"item_id": ITEM, "reason": "Benchmark"}
    try:
        for i in range(warmup + n):
            for e in execs.values():
                e.log.clear()
            t = time.perf_counter_ns()
            res = await orch.invoke(op, args, approved=True)
            total = time.perf_counter_ns() - t
            if i >= warmup:
                ex_ns = sum(d for e in execs.values() for k, d in e.log if k == "call")
                rows.append(dict(experiment="warm", config=config, round=rnd, step=i - warmup, tool=op, path=res.get("path"),
                                 status=res["status"], error=res.get("error", ""), total_ms=ms(total), executor_ms=ms(ex_ns)))
    finally:
        await close_all(execs)


def write_csv(path, rows):
    path.parent.mkdir(exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


# ---- Scale experiment -------------------------------------------------------------

MCP_SCALE_SERVER = '''
import sys
from mcp.server.fastmcp import FastMCP
n = int(sys.argv[1])
m = FastMCP("scale", log_level="WARNING")
def make():
    async def f(item_id: str) -> str:
        return item_id
    return f
for i in range(n):
    m.add_tool(make(), name=f"tool_{i}", description=f"Synthetic tool number {i} that reads an item by its identifier")
m.run(transport="stdio")
'''


def scale_manual(n, base):
    tools = [{"name": f"tool_{i}", "description": f"Synthetic tool number {i} that reads an item by its identifier",
              "tags": ["scale"], "inputs": {"type": "object", "properties": {"item_id": {"type": "string"}}, "required": ["item_id"]},
              "outputs": {"type": "object", "properties": {}},
              "tool_call_template": {"call_template_type": "http", "url": f"{base}/items/{{item_id}}", "http_method": "GET",
                                     "content_type": "application/json"}} for i in range(n)]
    return {"manual_version": "1.0.0", "utcp_version": "1.0.0", "tools": tools}


@contextmanager
def manual_server(n):
    from http.server import BaseHTTPRequestHandler
    port = free_port()
    body = json.dumps(scale_manual(n, f"http://127.0.0.1:{port}")).encode()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        yield f"http://127.0.0.1:{port}/", len(body)
    finally:
        httpd.shutdown()
        httpd.server_close()


async def scale_experiment(counts, reps, seed):
    import logging
    logging.getLogger("utcp").setLevel(logging.CRITICAL + 1)
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from utcp.utcp_client import UtcpClient
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "scale_server.py"
        script.write_text(MCP_SCALE_SERVER)
        order = [(n, r) for n in counts for r in range(reps)]
        random.Random(seed).shuffle(order)
        for n, r in order:
            params = StdioServerParameters(command=sys.executable, args=["-u", str(script), str(n)], env=os.environ.copy())
            t0 = time.perf_counter_ns()
            async with stdio_client(params) as (rd, wr):
                async with ClientSession(rd, wr) as s:
                    await s.initialize()
                    t1 = time.perf_counter_ns()
                    res = await s.list_tools()
                    t2 = time.perf_counter_ns()
                    await s.list_tools()
                    t3 = time.perf_counter_ns()
            payload = len(json.dumps([t.model_dump(by_alias=True, exclude_none=True) for t in res.tools]))
            rows.append(dict(protocol="mcp", n_tools=n, rep=r, cold_total_ms=ms(t2 - t0), connect_ms=ms(t1 - t0),
                             list_ms=ms(t2 - t1), repeat_list_ms=ms(t3 - t2), payload_bytes=payload, found=len(res.tools)))
            with manual_server(n) as (url, size):
                t0 = time.perf_counter_ns()
                client = await UtcpClient.create(config={"manual_call_templates": [
                    {"name": "scale", "call_template_type": "http", "url": url, "http_method": "GET"}]})
                t1 = time.perf_counter_ns()
                found = await client.search_tools("", limit=n + 10)
                t2 = time.perf_counter_ns()
                await client.search_tools("", limit=n + 10)
                t3 = time.perf_counter_ns()
                await client.close()
            rows.append(dict(protocol="utcp", n_tools=n, rep=r, cold_total_ms=ms(t2 - t0), connect_ms=ms(t1 - t0),
                             list_ms=ms(t2 - t1), repeat_list_ms=ms(t3 - t2), payload_bytes=size, found=len(found)))
    return rows


# ---- Functional matrix ------------------------------------------------------------

class RecordingHandler:
    """Factory for an api.Handler subclass that records requests and can delay writes."""

    @staticmethod
    def make(api, log, write_delay=0.0):
        class H(api.Handler):
            def do_GET(self):
                log.append(("GET", self.path))
                super().do_GET()

            def do_POST(self):
                log.append(("POST", self.path))
                if write_delay and self.path.endswith("/approve"):
                    time.sleep(write_delay)
                super().do_POST()
        return H


@contextmanager
def inproc_api(write_delay=0.0):
    import api
    log = []
    with api._LOCK:
        saved = {k: dict(v) for k, v in api._ITEMS.items()}
        api._ITEMS.clear()
        api._ITEMS[ITEM] = {"item_id": ITEM, "status": "pending", "reason": None}
    os.environ["DEMO_API_KEY"] = API_KEY
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RecordingHandler.make(api, log, write_delay))
    httpd.daemon_threads = False
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    os.environ["DEMO_API_URL"] = url
    try:
        yield url, log, api
    finally:
        httpd.shutdown()
        th.join(5)
        httpd.server_close()
        with api._LOCK:
            api._ITEMS.clear()
            api._ITEMS.update(saved)


class BrokenMCP:
    async def get_tools(self):
        raise ConnectionError("simulated: MCP server not startable")

    async def call(self, *a):
        raise ConnectionError("simulated")


async def run_case(variant, execs, calls, *, approved=True):
    from orchestrator import Orchestrator
    orch = Orchestrator(execs, variant)
    await orch.discover()
    out = []
    try:
        for name, args in calls:
            t = time.perf_counter_ns()
            r = await orch.invoke(name, args, approved=approved)
            out.append({"tool": name, "path": r.get("path"), "status": r["status"], "error": r.get("error"),
                        "ms": round(ms(time.perf_counter_ns() - t), 1)})
    finally:
        for e in execs.values():
            c = getattr(e, "close", None)
            if c:
                await c()
    return out, orch


async def matrix_experiment():
    from mcp_adapter import MCPAdapter, PersistentMCPAdapter
    from utcp_adapter import UTCPAdapter
    read = ("read_item", {"item_id": ITEM})
    appr = ("approve_item", {"item_id": ITEM, "reason": "Matrix"})
    cases = []

    def case(cid, desc, expected, variant, execs_factory, calls, approved=True, delay=0.0, post=None):
        cases.append(dict(id=cid, description=desc, expected=expected, variant=variant, factory=execs_factory,
                          calls=calls, approved=approved, delay=delay, post=post))

    both = lambda: {"mcp": MCPAdapter(timeout_seconds=8), "utcp": UTCPAdapter(timeout_seconds=1.0)}
    for v in ("mcp", "utcp", "hybrid"):
        pick = lambda v=v: {k: x for k, x in both().items() if v == "hybrid" or k == v}
        case(f"F1-{v}", "Lesen eines vorhandenen Datensatzes", "ok", v, pick, [read])
        case(f"F2-{v}", "Freigabe ohne Zustimmung", "not_authorized, kein HTTP-POST", v, pick, [appr], approved=False)
        case(f"F3-{v}", "Ungueltige Parameter (item_id fehlt)", "invalid_parameters vor Ausfuehrung", v, pick, [("read_item", {})])
        case(f"F4-{v}", "Unbekanntes Tool", "unknown_tool", v, pick, [("delete_all", {})])
        case(f"F5-{v}", "Probe: Authentifizierungsfehler", "authentication", v, pick, [("probe", {"mode": "auth"})])
        case(f"F6-{v}", "Probe: Timeout der Gegenstelle", "timeout", v, pick, [("probe", {"mode": "timeout"})])
        case(f"F7-{v}", "Datensatz nicht vorhanden", "not_found", v, pick, [("read_item", {"item_id": "ZZZ-404"})])
        case(f"F8-{v}", "Gemischter Ablauf lesen/freigeben/lesen", "ok,ok,ok", v, pick, [read, appr, read])
    # path availability
    case("P1", "Hybrid: UTCP-Pfad nicht entdeckbar, Lesen", "ok ueber MCP (Ausweichpfad vor Dispatch)", "hybrid",
         lambda: {"mcp": MCPAdapter(timeout_seconds=8), "utcp": UTCPAdapter(base_url="http://127.0.0.1:9", timeout_seconds=0.5)}, [read])
    case("P2", "Hybrid: MCP-Pfad nicht startbar, Freigabe", "ok ueber UTCP (Ausweichpfad vor Dispatch)", "hybrid",
         lambda: {"mcp": BrokenMCP(), "utcp": UTCPAdapter(timeout_seconds=1.0)}, [appr])
    case("P3", "UTCP-only: Pfad nicht entdeckbar", "path_unavailable", "utcp",
         lambda: {"utcp": UTCPAdapter(base_url="http://127.0.0.1:9", timeout_seconds=0.5)}, [read])
    case("P4", "MCP-only: Pfad nicht startbar", "path_unavailable", "mcp", lambda: {"mcp": BrokenMCP()}, [read])
    case("P5", "Hybrid: beide Pfade nicht verfuegbar", "path_unavailable", "hybrid",
         lambda: {"mcp": BrokenMCP(), "utcp": UTCPAdapter(base_url="http://127.0.0.1:9", timeout_seconds=0.5)}, [read])
    # slow write: UTCP client timeout 1 s, server needs 2.5 s
    case("W1", "UTCP-only: Schreibzugriff laeuft ins Client-Timeout (Server verarbeitet nach 2,5 s)",
         "timeout, genau ein POST, Serverzustand approved (Ergebnis dem Client unbekannt)", "utcp",
         lambda: {"utcp": UTCPAdapter(timeout_seconds=1.0)}, [appr], delay=2.5, post="write_check")
    case("W2", "Hybrid: Freigabe ueber MCP, Server langsam (2,5 s, MCP-Timeout 8 s)",
         "ok, genau ein POST", "hybrid", lambda: {"mcp": MCPAdapter(timeout_seconds=8), "utcp": UTCPAdapter(timeout_seconds=1.0)},
         [appr], delay=2.5, post="write_check")
    results = []
    for c in cases:
        with inproc_api(c["delay"]) as (url, log, api):
            out, _ = await run_case(c["variant"], c["factory"](), c["calls"], approved=c["approved"])
            if c["post"] == "write_check":
                await asyncio.sleep(max(0.0, c["delay"] + 0.3 - sum(o["ms"] for o in out) / 1000))
            posts = sum(1 for m, p in log if m == "POST" and p.endswith("/approve"))
            with api._LOCK:
                state = dict(api._ITEMS[ITEM])
        results.append(dict(id=c["id"], description=c["description"], expected=c["expected"], variant=c["variant"],
                            observed=out, approve_posts_at_server=posts, final_item_status=state["status"]))
        print(c["id"], [(o["path"], o["status"], o["error"]) for o in out], "POSTs:", posts, flush=True)
    return results


# ---- Main -------------------------------------------------------------------------

def pkg(name):
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def metadata(args):
    def git(*a):
        try:
            return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True, timeout=5).stdout.strip()
        except OSError:
            return None
    cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip() if sys.platform == "darwin" else platform.processor()
    return {"timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "platform": platform.platform(),
            "machine": platform.machine(), "cpu": cpu, "cpu_count": os.cpu_count(), "python": sys.version.split()[0],
            "packages": {p: pkg(p) for p in ("mcp", "utcp", "utcp-http", "httpx", "jsonschema", "aiohttp")},
            "git_revision": git("rev-parse", "HEAD"), "git_dirty_files": [l for l in git("status", "--porcelain", "--", ".").splitlines()],
            "network": "Loopback (127.0.0.1); kein externes Netzwerk", "args": vars(args)}


async def main_async(args):
    out = ROOT / "eval-results"
    out.mkdir(exist_ok=True)
    exps = {"cold", "warm", "scale", "matrix"} if args.experiment == "all" else {args.experiment}
    (out / "meta.json").write_text(json.dumps(metadata(args), indent=2, ensure_ascii=False))
    rng = random.Random(args.seed)
    if "cold" in exps or "warm" in exps:
        with api_process():
            if "cold" in exps:
                rows = []
                for rnd in range(-args.warmup_rounds, args.rounds):
                    order = list(CONFIGS)
                    rng.shuffle(order)
                    scratch = []
                    for cfg in order:
                        await cold_run(cfg, rnd, scratch)
                    if rnd >= 0:  # negative rounds are warm-up (file cache, imports) and discarded
                        rows += scratch
                    print("cold round", rnd, flush=True)
                write_csv(out / "cold.csv", rows)
            if "warm" in exps:
                rows = []
                for rnd in range(args.warm_blocks):
                    order = [(c, op) for c in CONFIGS for op in ("read_item", "approve_item")]
                    rng.shuffle(order)
                    for cfg, op in order:
                        await warm_series(cfg, rnd, rows, op, args.warm_warmup, args.warm_n)
                    print("warm block", rnd, flush=True)
                write_csv(out / "warm.csv", rows)
    if "scale" in exps:
        rows = await scale_experiment([1, 3, 10, 30, 100, 300], args.scale_reps, args.seed)
        write_csv(out / "scale.csv", rows)
    if "matrix" in exps:
        (out / "matrix.json").write_text(json.dumps(await matrix_experiment(), indent=2, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--experiment", choices=["cold", "warm", "scale", "matrix", "all"], default="all")
    p.add_argument("--rounds", type=int, default=30)
    p.add_argument("--warmup-rounds", type=int, default=2)
    p.add_argument("--warm-blocks", type=int, default=3)
    p.add_argument("--warm-warmup", type=int, default=5)
    p.add_argument("--warm-n", type=int, default=30)
    p.add_argument("--scale-reps", type=int, default=15)
    p.add_argument("--seed", type=int, default=20261206)
    asyncio.run(main_async(p.parse_args()))


if __name__ == "__main__":
    main()
