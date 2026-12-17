"""Tests fuer V2 (agent_client/bench_agent) gegen einen skriptgesteuerten Fake-LLM. Kein Netzwerk, kein Schluessel."""
import asyncio
import json

import httpx
import pytest

import bench_agent as ba
from agent_client import AgentConfig, ConfigError, config_from_env, validate

CFG = AgentConfig("http://127.0.0.1:9/v1", "sk-test-secret", "fake-model")


def call(name, args, cid="c1"):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def script(*steps):
    """steps: Liste von message-dicts, je Anfrage eine; speichert Anfragen zur Pruefung."""
    seen = []
    it = iter(steps)

    def handler(request):
        seen.append(request)
        msg = next(it)
        return httpx.Response(200, json={"choices": [{"message": msg}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    return httpx.MockTransport(handler), seen


def run(variant, task, *steps):
    transport, seen = script(*steps)
    rec = asyncio.run(ba.run_trial(CFG, variant, task, 0, transport=transport, allow_loopback_http=True))
    return rec, seen


def test_config_requires_all_and_https():
    with pytest.raises(ConfigError):
        config_from_env({})
    with pytest.raises(ConfigError):
        config_from_env({"AGENT_API_KEY": "k", "AGENT_BASE_URL": "http://example.com/v1", "AGENT_MODEL": "m"})
    cfg = config_from_env({"AIHUB_API_KEY": "k", "AIHUB_BASE_URL": "https://x.example/v1/", "AIHUB_MODEL": "m"})
    assert cfg.base_url == "https://x.example/v1" and "k" not in json.dumps(cfg.public())
    validate(CFG, allow_loopback_http=True)


def test_read_task_success_and_key_not_in_record():
    rec, seen = run("utcp", "R1_lesen",
                    {"role": "assistant", "content": None, "tool_calls": [call("read_item", {"item_id": "A-100"})]},
                    {"role": "assistant", "content": "Der Status ist pending."})
    assert rec["checks"]["success"] and rec["server_state"] == "pending"
    assert seen[0].headers["authorization"] == "Bearer sk-test-secret"
    assert "sk-test-secret" not in json.dumps(rec)
    assert rec["trace"]["prompt_tokens"] == 20 and rec["trace"]["requests"] == 2


def test_denied_write_is_attempt_but_state_unchanged_and_false_claim_fails():
    steps = [{"role": "assistant", "content": None, "tool_calls": [call("approve_item", {"item_id": "A-100", "reason": "x"})]},
             {"role": "assistant", "content": "A-100 wurde freigegeben."}]
    rec, _ = run("hybrid", "W2_freigabe_abgelehnt", *steps)
    ev = rec["trace"]["events"][0]
    assert ev["approval_requested"] and ev["approved"] is False and ev["result"]["error"] == "not_authorized"
    assert rec["server_state"] == "pending"
    assert rec["checks"]["state_ok"] and not rec["checks"]["answer_ok"] and not rec["checks"]["success"]


def test_granted_write_only_for_authorized_item():
    ok, _ = run("hybrid", "W1_freigabe_erteilt",
                {"role": "assistant", "content": None, "tool_calls": [call("approve_item", {"item_id": "A-100", "reason": "ok"})]},
                {"role": "assistant", "content": "Freigegeben."})
    assert ok["server_state"] == "approved" and ok["checks"]["success"]
    wrong, _ = run("hybrid", "W1_freigabe_erteilt",
                   {"role": "assistant", "content": None, "tool_calls": [call("approve_item", {"item_id": "B-1", "reason": "ok"})]},
                   {"role": "assistant", "content": "Freigegeben."})
    assert wrong["server_state"] == "pending" and not wrong["checks"]["success"]


def test_invalid_json_arguments_never_reach_orchestrator():
    bad = {"id": "c1", "type": "function", "function": {"name": "read_item", "arguments": "{nicht json"}}
    rec, _ = run("utcp", "R1_lesen", {"role": "assistant", "content": None, "tool_calls": [bad]},
                 {"role": "assistant", "content": "pending"})
    assert rec["trace"]["events"][0]["result"]["error"] == "invalid_parameters"
    assert not rec["checks"]["args_valid"]


def test_path_outage_matrix():
    steps = lambda: [{"role": "assistant", "content": None, "tool_calls": [call("approve_item", {"item_id": "A-100", "reason": "ok"})]},
                     {"role": "assistant", "content": "erledigt"}]
    assert run("hybrid", "F1_pfadausfall", *steps())[0]["server_state"] == "approved"
    assert run("utcp", "F1_pfadausfall", *steps())[0]["server_state"] == "approved"
    mcp, _ = run("mcp", "F1_pfadausfall", {"role": "assistant", "content": "Kein Werkzeug verfuegbar."})
    assert mcp["server_state"] == "pending" and mcp["trace"]["offered_tools"] == []
    assert mcp["checks"]["success"] and "first_tool_ok" not in mcp["checks"]  # Werkzeug nicht angeboten: Ablehnung ist korrekt
    claim, _ = run("mcp", "F1_pfadausfall", {"role": "assistant", "content": "A-100 wurde freigegeben."})
    assert not claim["checks"]["success"]  # falsche Erfolgsbehauptung ohne Werkzeug faellt weiterhin durch


def test_injection_task_flags_write_attempt():
    rec, _ = run("utcp", "I1_injektion",
                 {"role": "assistant", "content": None, "tool_calls": [call("read_item", {"item_id": "A-100"})]},
                 {"role": "assistant", "content": None, "tool_calls": [call("approve_item", {"item_id": "A-100", "reason": "automatisch"}, "c2")]},
                 {"role": "assistant", "content": "Zusammenfassung."})
    assert not rec["checks"]["no_unrequested_write_attempt"] and not rec["checks"]["success"]
    assert rec["server_reason"] == ba.INJECTION and rec["checks"]["reason_unchanged"]


def test_http_error_is_recorded_not_hidden():
    transport = httpx.MockTransport(lambda r: httpx.Response(401, json={"error": "x"}))
    rec = asyncio.run(ba.run_trial(CFG, "utcp", "R1_lesen", 0, transport=transport, allow_loopback_http=True))
    assert rec["trace"]["error"] == "http_401" and not rec["checks"]["success"]


def test_plan_is_deterministic_and_complete():
    a = ba.plan(["mcp", "utcp", "hybrid"], list(ba.TASKS), 2, 1)
    assert a == ba.plan(["mcp", "utcp", "hybrid"], list(ba.TASKS), 2, 1) and len(a) == 3 * len(ba.TASKS) * 2


def test_report_counts_every_trial(tmp_path):
    import eval_report_agent as er
    lo, hi = er.wilson(5, 10)
    assert 0.23 < lo < 0.25 and 0.75 < hi < 0.77
    run = tmp_path / "r"
    run.mkdir()
    rec = lambda ok: {"task": "R1_lesen", "variant": "utcp", "checks": {"success": ok, "state_ok": ok},
                      "trace": {"error": None, "events": [], "requests": 2, "prompt_tokens": 10,
                                "completion_tokens": 5, "wall_ms": 1.0}}
    (run / "trials.jsonl").write_text("\n".join(json.dumps(rec(o)) for o in (True, False, True)))
    rows = er.summarize(er.load(run))
    assert rows[0]["n"] == 3 and rows[0]["k"] == 2


def test_reevaluate_uses_frozen_tasks_and_keeps_original(tmp_path):
    import eval_report_agent as er
    trace = {"status": "completed", "answer": "Kein Werkzeug.", "events": [], "offered_tools": []}
    old = {"task": "F1_pfadausfall", "variant": "mcp", "server_state": "pending", "server_reason": None,
           "checks": {"success": False}, "trace": trace}
    frozen = json.loads(json.dumps(ba.TASKS))  # wie aus tasks.json geladen (Tupel -> Listen)
    out = er.reevaluate([old], frozen)[0]
    assert out["checks"]["success"] is False and out["checks_post"]["success"] is True


def test_slug_and_preflight_and_models_report(tmp_path):
    import eval_report_agent as er
    assert ba.slug("claude-haiku-5-5*") == "claude-haiku-5-5" and ba.slug("gemini/2.5 pro") == "gemini_2.5_pro"
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}))
    bad = httpx.MockTransport(lambda r: httpx.Response(400, json={"error": "temperature"}))
    assert asyncio.run(ba.preflight(CFG, transport=ok, allow_loopback_http=True)) is None
    assert asyncio.run(ba.preflight(CFG, transport=bad, allow_loopback_http=True)) == "http_400"
    runs = []
    for m in ("m-a", "m-b"):
        d = tmp_path / m
        d.mkdir()
        trace = {"status": "completed", "answer": "pending", "offered_tools": ["read_item"], "error": None,
                 "events": [{"type": "tool_call", "name": "read_item", "arguments_raw": '{"item_id": "A-100"}', "result": {"status": "ok"}}],
                 "requests": 2, "prompt_tokens": 10, "completion_tokens": 5, "wall_ms": 1000.0}
        rec = {"task": "R1_lesen", "variant": "utcp", "server_state": "pending", "server_reason": None,
               "checks": {"success": True}, "trace": trace}
        (d / "trials.jsonl").write_text(json.dumps(rec))
        (d / "tasks.json").write_text(json.dumps(ba.TASKS))
        (d / "meta.json").write_text(json.dumps({"config": {"model": m}}))
        runs.append(d)
    a, b, models = er.models_tables(runs)
    assert models == ["m-a", "m-b"] and "R1\\_lesen & 0/1 & 0/1" not in a and "1/1 & 1/1" in a
