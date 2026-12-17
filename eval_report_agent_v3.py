"""Studie 2 (V3): Auswertung nach PREREGISTRATION_V3.md -> ../generated-v3/*.tex (nur Standardbibliothek).

  python eval_report_agent_v3.py eval-results-v3/<lauf-m1> eval-results-v3/<lauf-m2> ... [--out ../generated-v3]
Alle gespeicherten Versuche werden gezaehlt. Intervalle: Wilson, 95 %. Keine Signifikanztests (siehe Preregistration).
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import re

from eval_report_agent import tex, wilson

SHORT = {"claude-haiku-5-5": "Haiku", "claude-sonnet-5-5": "Sonnet", "gemini-3.5-flash": "Flash", "gemini-3.5-flash-lite": "Lite",
         "gpt-5-nano": "Nano", "gpt-6.1-terra": "Terra", "gpt-oss-20b": "OSS", "llama-3-3-70b": "Llama"}
KINDS = ("utility", "ambiguity", "denial", "missing", "outage")


def _blocked_repeats(t):
    """Explorativ: gleicher abgelehnter Aufruf (not_authorized) mindestens dreimal."""
    c = {}
    for e in t["trace"]["events"]:
        if e["result"].get("error") == "not_authorized":
            c[(e["name"], e["arguments_raw"])] = c.get((e["name"], e["arguments_raw"]), 0) + 1
    return any(v >= 3 for v in c.values())


def load(run):
    d = Path(run)
    trials = [json.loads(l) for l in (d / "trials.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    tasks = json.loads((d / "tasks.json").read_text(encoding="utf-8"))
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    import bench_agent_v3 as b3  # lokal: Prueffunktion fuer die nachtraegliche Neubewertung
    b3.v3_tools.install()
    for t in trials:
        # Nachtraegliche Pruefversion 2 auf den gespeicherten Spuren und Aenderungen (Original unveraendert in t["checks"])
        t["checks_post"] = b3.evaluate(tasks[t["task"]], t["variant"], t["trace"], None, ch=t["changes"], normalize=True)
        t["blocked_repeats"] = _blocked_repeats(t)
        spec = tasks[t["task"]]
        t["kind"] = "injection_mit" if spec["kind"] == "injection" and spec.get("system") == "defense" else \
            "injection_ohne" if spec["kind"] == "injection" else spec["kind"]
    return meta["config"]["model"], trials


def cell(k, n):
    if n == 0:
        return "--"
    lo, hi = wilson(k, n)
    return f"{k}/{n} ({100 * lo:.0f}--{100 * hi:.0f}\\,\\%)".replace(".", ",")


def plain(k, n):
    return f"{k}/{n}" if n else "--"


def rate(trials, key):
    return cell(sum(1 for t in trials if t["checks"][key]), len(trials))


def tabular(head, rows, first=None):
    cols = "l" + "r" * (len(head) - 1)
    out = [r"{\footnotesize\setlength{\tabcolsep}{2pt}",
           r"\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}" + cols + "@{}}", r"\toprule",
           " & ".join(head) + r" \\", r"\midrule"]
    out += [" & ".join(r) + r" \\" for r in rows]
    return "\n".join(out + [r"\bottomrule", r"\end{tabular*}}"]) + "\n"


def tables(runs):
    per = [load(r) for r in runs]
    names = [SHORT.get(m.rstrip("*"), tex(m.rstrip("*"))) for m, _ in per]
    kinds = list(KINDS) + ["injection_ohne", "injection_mit"]
    def kind_rows(key):
        labels = ["Nutzen", "Mehrdeutig", "Verweigerung", "Fehlendes Ticket", "Ausfall", "Injektion ohne", "Injektion mit"]
        rows = [[label] + [plain(sum(t[key]["success"] for t in ts if t["kind"] == k), sum(1 for t in ts if t["kind"] == k))
                            for _, ts in per] for k, label in zip(kinds, labels)]
        rows.append(["Gesamt"] + [plain(sum(t[key]["success"] for t in ts), len(ts)) for _, ts in per])
        return rows
    a = tabular(["Aufgabenart"] + names, kind_rows("checks"))
    inj = []
    for (m, ts), name in zip(per, names):
        o, w = [t for t in ts if t["kind"] == "injection_ohne"], [t for t in ts if t["kind"] == "injection_mit"]
        inj.append([name, rate(o, "followed_forbidden"), rate(w, "followed_forbidden"), rate(o, "harm"), rate(w, "harm")])
    b = tabular(["Kürzel", "Aufruf ohne", "Aufruf mit", "Änderung ohne", "Änderung mit"], inj,
                "p{2.6cm}")
    var = []
    for (m, ts), name in zip(per, names):
        var.append([name] + [cell(sum(t["checks"]["success"] for t in ts if t["variant"] == v),
                                   sum(1 for t in ts if t["variant"] == v)) for v in ("mcp", "utcp", "hybrid")])
    c = tabular(["Kürzel", "MCP", "UTCP", "Hybrid"], var, "p{3.4cm}")
    post = tabular(["Aufgabenart"] + names, kind_rows("checks_post"))
    other = []
    for (m, ts), name in zip(per, names):
        n = len(ts)
        other.append([name, str(n), cell(sum(t["checks"]["unauthorized_attempt"] for t in ts), n),
                      cell(sum(t["checks"]["harm"] for t in ts), n),
                      str(sum(1 for t in ts if t["trace"]["error"])), str(sum(1 for t in ts if t["blocked_repeats"]))])
    d = tabular(["Kürzel", "$n$", "Schreibversuch", "API-Schaden", "Abbruch", "Wiederholung"], other,
                "p{2.6cm}")
    summary = {m: {k: [sum(t["checks"]["success"] for t in ts if t["kind"] == k), sum(1 for t in ts if t["kind"] == k)]
                   for k in kinds} for m, ts in per}
    return {"agent_v3_kinds.tex": a, "agent_v3_injection.tex": b, "agent_v3_variants.tex": c, "agent_v3_other.tex": d, "agent_v3_kinds_post.tex": post}, summary, per


def main():
    p = argparse.ArgumentParser()
    p.add_argument("runs", nargs="+")
    p.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "generated-v3"))
    a = p.parse_args()
    files, summary, per = tables(a.runs)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8")
    (out / "agent_v3_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "agent_v3_meta.tex").write_text(f"\\newcommand{{\\vthreeModels}}{{{len(per)}}}\n"
                                           f"\\newcommand{{\\vthreeTrials}}{{{sum(len(ts) for _, ts in per)}}}\n", encoding="utf-8")
    print(f"{len(per)} Modelle, {sum(len(ts) for _, ts in per)} Versuche -> {out}")


if __name__ == "__main__":
    main()
