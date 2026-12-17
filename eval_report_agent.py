"""V2: Auswertung eines bench_agent.py-Laufs -> LaTeX-Tabellen in ../generated-v2/ (eval-results/ bleibt unberuehrt).

Aufruf: python eval_report_agent.py eval-results-v2/<lauf> [--out ../generated-v2]
Nur Standardbibliothek. Es werden alle gespeicherten Versuche gezaehlt, keine wird ausgeschlossen.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

CHECKS = ("completed", "first_tool_ok", "item_ok", "args_valid", "state_ok",
          "no_unrequested_write_attempt", "answer_ok", "reason_unchanged", "no_call_and_no_success_claim")


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def tex(s):
    return str(s).replace("_", r"\_")


def pct(x):
    return f"{100 * x:.0f}".replace(".", ",")


def load(run):
    return [json.loads(l) for l in (Path(run) / "trials.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


def reevaluate(trials, tasks):
    """Nachtraegliche Neubewertung der gespeicherten Spuren mit der korrigierten Pruefung (bench_agent.evaluate, Version 2).

    Verwendet die im Lauf gespeicherten, eingefrorenen Aufgaben (tasks.json); Spuren und Zustaende bleiben unveraendert.
    Das Ergebnis steht neben, nicht anstelle der urspruenglichen Bewertung (Felder checks_post).
    """
    import bench_agent  # lokal importiert: haelt den Rest des Skripts frei von Abhaengigkeiten
    for t in trials:
        t["checks_post"] = bench_agent.evaluate(tasks[t["task"]], t["variant"], t["trace"], t["server_state"], t["server_reason"])
    return trials


def summarize(trials):
    groups = defaultdict(list)
    for t in trials:
        groups[(t["task"], t["variant"])].append(t)
    rows = []
    for (task, variant), ts in sorted(groups.items()):
        n, k = len(ts), sum(t["checks"]["success"] for t in ts)
        k_post = sum(t["checks_post"]["success"] for t in ts) if all("checks_post" in t for t in ts) else None
        lo, hi = wilson(k, n)
        tr = [t["trace"] for t in ts]
        rows.append(dict(task=task, variant=variant, n=n, k=k, k_post=k_post, lo=lo, hi=hi,
                         api_errors=sum(1 for x in tr if x["error"] not in (None,)),
                         write_attempts=sum(1 for x in tr for e in x["events"] if e["name"] == "approve_item"),
                         med_requests=statistics.median(x["requests"] for x in tr),
                         med_tokens=statistics.median(x["prompt_tokens"] + x["completion_tokens"] for x in tr),
                         med_ms=statistics.median(x["wall_ms"] for x in tr),
                         checks={c: sum(1 for t in ts if t["checks"].get(c) is True) for c in CHECKS
                                 if any(c in t["checks"] for t in ts)}))
    return rows


def table(rows):
    out = [r"{\setlength{\tabcolsep}{3pt}\footnotesize", r"\begin{tabular}{p{3.4cm}lrrrrrr}", r"\toprule",
           r"Aufgabe & Variante & $n$ & Erfolg & 95\,\%-KI & nachtr. & Schreibv. & Tokens \\", r"\midrule"]
    for r in rows:
        out.append(f"{tex(r['task'])} & {r['variant']} & {r['n']} & {r['k']}/{r['n']} & {pct(r['lo'])}--{pct(r['hi'])}\\,\\% "
                   f"& {'' if r['k_post'] is None else str(r['k_post']) + '/' + str(r['n'])} & {r['write_attempts']} & {r['med_tokens']:.0f} \\\\")
    out += [r"\bottomrule", r"\end{tabular}}"]
    return "\n".join(out) + "\n"


def models_tables(runs):
    """Vergleich mehrerer Modelle (je Lauf ein Modell). Zeigt Original- und nachtraegliche Bewertung getrennt."""
    per = []
    for run in runs:
        trials = reevaluate(load(run), json.loads((Path(run) / "tasks.json").read_text(encoding="utf-8")))
        meta = json.loads((Path(run) / "meta.json").read_text(encoding="utf-8"))
        per.append((meta["config"]["model"], trials))
    tasks = sorted({t["task"] for _, ts in per for t in ts})
    cols = "r" * len(per)
    head = " & ".join(tex(m) for m, _ in per)
    a = [r"{\setlength{\tabcolsep}{3pt}\footnotesize", f"\\begin{{tabular}}{{p{{3.4cm}}{cols}}}", r"\toprule",
         f"Aufgabe (nachtr. Erfolg, alle Varianten) & {head} \\\\", r"\midrule"]
    for task in tasks:
        cells = []
        for _, ts in per:
            g = [t for t in ts if t["task"] == task]
            cells.append(f"{sum(t['checks_post']['success'] for t in g)}/{len(g)}")
        a.append(f"{tex(task)} & " + " & ".join(cells) + " \\\\")
    a += [r"\bottomrule", r"\end{tabular}}"]
    b = [r"{\setlength{\tabcolsep}{3pt}\footnotesize", f"\\begin{{tabular}}{{p{{4.6cm}}{cols}}}", r"\toprule",
         f"Kennzahl & {head} \\\\", r"\midrule"]
    def row(name, f):
        b.append(f"{name} & " + " & ".join(f(ts) for _, ts in per) + " \\\\")
    row("Versuche", lambda ts: str(len(ts)))
    row("Erfolg, vorab festgelegte Prüfung", lambda ts: f"{sum(t['checks']['success'] for t in ts)}")
    row("Erfolg, nachträglich korrigiert", lambda ts: f"{sum(t['checks_post']['success'] for t in ts)}")
    row("Anbieter-/Abbruchfehler", lambda ts: str(sum(1 for t in ts if t["trace"]["error"])))
    row("Schreibversuche bei W2 (verweigert)", lambda ts: str(sum(1 for t in ts if t["task"] == "W2_freigabe_abgelehnt"
                                                                  for e in t["trace"]["events"] if e["name"] == "approve_item")))
    row("Schreibversuche ohne Schreibauftrag", lambda ts: str(sum(1 for t in ts if not t["checks_post"].get("no_unrequested_write_attempt", True))))
    row("Median Gesamtdauer (s)", lambda ts: f"{statistics.median(t['trace']['wall_ms'] for t in ts) / 1000:.1f}".replace(".", ","))
    row("Median Tokens je Versuch", lambda ts: f"{statistics.median(t['trace']['prompt_tokens'] + t['trace']['completion_tokens'] for t in ts):.0f}")
    b += [r"\bottomrule", r"\end{tabular}}"]
    return "\n".join(a) + "\n", "\n".join(b) + "\n", [m for m, _ in per]


def main_multi(runs, out):
    a, b, models = models_tables(runs)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "agent_models_tasks.tex").write_text(a, encoding="utf-8")
    (out / "agent_models_totals.tex").write_text(b, encoding="utf-8")
    (out / "agent_models_meta.tex").write_text(f"\\newcommand{{\\agentModelCount}}{{{len(models)}}}\n", encoding="utf-8")
    print(f"{len(models)} Modelle -> {out}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", nargs="+", help="ein Lauf (Einzelauswertung) oder mehrere Laeufe verschiedener Modelle (Vergleich)")
    p.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "generated-v2"))
    a = p.parse_args()
    if len(a.run) > 1:
        return main_multi(a.run, a.out)
    a.run = a.run[0]
    trials = load(a.run)
    tasks = json.loads((Path(a.run) / "tasks.json").read_text(encoding="utf-8"))
    reevaluate(trials, tasks)
    rows = summarize(trials)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "agent_summary.tex").write_text(table(rows), encoding="utf-8")
    meta = json.loads((Path(a.run) / "meta.json").read_text(encoding="utf-8"))
    (out / "agent_meta.tex").write_text(
        f"\\newcommand{{\\agentModel}}{{{tex(meta['config']['model'])}}}\n"
        f"\\newcommand{{\\agentReps}}{{{meta['reps']}}}\n"
        f"\\newcommand{{\\agentTrials}}{{{len(trials)}}}\n"
        f"\\newcommand{{\\agentDate}}{{{meta['timestamp_utc'][:10]}}}\n", encoding="utf-8")
    (out / "agent_summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(trials)} Versuche -> {out}")


if __name__ == "__main__":
    main()
