"""Wertet die Rohdaten aus eval-results/ aus (Tabellen als LaTeX, Abbildungen als PDF).

Benoetigt numpy und matplotlib (siehe requirements-eval.txt); der Benchmark selbst nicht.
Aufruf: python eval_report.py [--out ../generated]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics as st
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RES = ROOT / "eval-results"
LABEL = {"direct_http": "Direkt-HTTP (Referenz)", "mcp_spawn": "MCP, Prozess je Aufruf", "mcp_persist": "MCP, persistente Sitzung",
         "utcp": "UTCP", "hybrid_spawn": "Hybrid, MCP-Prozess je Aufruf", "hybrid_persist": "Hybrid, persistente MCP-Sitzung"}
ORDER = list(LABEL)
PLOT_LABEL = {"direct_http": "Direkt-HTTP", "mcp_spawn": "MCP\nProzess je Aufruf", "mcp_persist": "MCP\npersistent",
              "utcp": "UTCP", "hybrid_spawn": "Hybrid\nMCP Prozess je Aufruf", "hybrid_persist": "Hybrid\nMCP persistent"}


def q(values, p):
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def boot_ci(values, seed=1, n=2000):
    rng = random.Random(seed)
    meds = sorted(st.median(rng.choices(values, k=len(values))) for _ in range(n))
    return meds[int(0.025 * n)], meds[int(0.975 * n)]


def summarize(values):
    lo, hi = boot_ci(values)
    return dict(n=len(values), median=st.median(values), q1=q(values, .25), q3=q(values, .75), p95=q(values, .95),
                mean=st.fmean(values), sd=st.stdev(values) if len(values) > 1 else 0.0, min=min(values), max=max(values),
                ci_lo=lo, ci_hi=hi)


def read(name):
    with (RES / name).open() as f:
        return list(csv.DictReader(f))


def fmt(x, d=1):
    return f"{x:.{d}f}".replace(".", ",")


def table_rows(groups, order, d=1):
    out = []
    for k in order:
        if k not in groups:
            continue
        s = summarize(groups[k])
        out.append(f"{LABEL.get(k, k)} & {s['n']} & {fmt(s['median'], d)} & {fmt(s['q1'], d)}--{fmt(s['q3'], d)} & "
                   f"{fmt(s['ci_lo'], d)}--{fmt(s['ci_hi'], d)} & {fmt(s['p95'], d)} & {fmt(s['max'], d)} \\\\")
    return "\n".join(out)


HEAD = ("\\begin{tabular}{p{4.2cm}rrrrrr}\n\\toprule\nKonfiguration & $n$ & Median & IQR & 95\\,\\%-KI Median & p95 & Max \\\\\n\\midrule\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT.parent / "generated"))
    out = Path(ap.parse_args().out)
    out.mkdir(exist_ok=True)
    summary = {}

    cold = read("cold.csv")
    for step, fname, cap in (("scenario_total", "cold_total", "Gesamtdauer des Szenarios"), ("discover", "cold_discover", "Discovery-Dauer")):
        g = defaultdict(list)
        for r in cold:
            if r["step"] == step:
                g[r["config"]].append(float(r["total_ms"]))
        summary[fname] = {k: summarize(v) for k, v in g.items()}
        (out / f"{fname}.tex").write_text(HEAD + table_rows(g, ORDER) + "\n\\bottomrule\n\\end{tabular}\n")
    # per-call, cold, by tool
    g = defaultdict(list)
    for r in cold:
        if r["step"].startswith("call") and r["status"] == "ok":
            g[(r["config"], r["tool"])].append(float(r["total_ms"]))
    summary["cold_calls"] = {f"{k[0]}|{k[1]}": summarize(v) for k, v in g.items()}
    rate = defaultdict(lambda: [0, 0])
    for r in cold:
        if r["step"].startswith("call") or r["step"] == "discover":
            rate[r["config"]][1] += 1
            rate[r["config"]][0] += r["status"] == "ok"
    summary["cold_success"] = {k: v for k, v in rate.items()}

    warm = read("warm.csv")
    for op in ("read_item", "approve_item"):
        g = defaultdict(list)
        ov = defaultdict(list)
        for r in warm:
            if r["tool"] == op and r["status"] == "ok":
                g[r["config"]].append(float(r["total_ms"]))
                ov[r["config"]].append(float(r["total_ms"]) - float(r["executor_ms"]))
        summary[f"warm_{op}"] = {k: summarize(v) for k, v in g.items()}
        summary[f"warm_overhead_{op}"] = {k: summarize(v) for k, v in ov.items()}
        (out / f"warm_{op}.tex").write_text(HEAD.replace("Konfiguration", "Konfiguration") + table_rows(g, ORDER, 2) + "\n\\bottomrule\n\\end{tabular}\n")
        (out / f"warm_overhead_{op}.tex").write_text(HEAD + table_rows(ov, ORDER, 3) + "\n\\bottomrule\n\\end{tabular}\n")
    # Block-Mediane: die Konfidenzintervalle oben poolen alle Aufrufe und behandeln sie als unabhaengig;
    # die Streuung zwischen den Bloecken (Spalte "round" in warm.csv) zeigt, wie gut diese Annahme traegt.
    blocks = defaultdict(lambda: defaultdict(list))
    for r in warm:
        if r["status"] == "ok":
            blocks[(r["tool"], r["config"])][r["round"]].append(float(r["total_ms"]))
    rows = []
    for op in ("read_item", "approve_item"):
        for cfg in ORDER:
            if (op, cfg) in blocks:
                meds = [st.median(blocks[(op, cfg)][b]) for b in sorted(blocks[(op, cfg)], key=int)]
                summary.setdefault("warm_block_medians", {})[f"{op}/{cfg}"] = meds
                d = 1 if min(meds) >= 10 else 2
                rows.append(f"{op.replace('_', chr(92) + '_')} & {LABEL[cfg]} & " + " & ".join(fmt(m, d) for m in meds)
                            + f" & {fmt((max(meds) - min(meds)) / st.median(meds) * 100, 0)}\\,\\% \\\\")
    (out / "warm_blocks.tex").write_text("\\begin{tabular}{p{2.2cm}p{4.6cm}rrrr}\n\\toprule\n"
        "Operation & Konfiguration & Block 1 & Block 2 & Block 3 & Spanne \\\\\n\\midrule\n" + "\n".join(rows) + "\n\\bottomrule\n\\end{tabular}\n")
    wrate = defaultdict(lambda: [0, 0])
    for r in warm:
        wrate[r["config"]][1] += 1
        wrate[r["config"]][0] += r["status"] == "ok"
    summary["warm_success"] = dict(wrate)

    scale = read("scale.csv")
    rows = []
    sg = defaultdict(list)
    for r in scale:
        sg[(r["protocol"], int(r["n_tools"]))].append(r)
    for n in sorted({k[1] for k in sg}):
        cells = [str(n)]
        for proto in ("mcp", "utcp"):
            rs = sg[(proto, n)]
            c = summarize([float(r["cold_total_ms"]) for r in rs])
            lst = summarize([float(r["repeat_list_ms"]) for r in rs])
            cells += [fmt(c["median"], 1), fmt(lst["median"], 2), f"{int(rs[0]['payload_bytes']) / 1024:.1f}".replace(".", ",")]
        rows.append(" & ".join(cells) + " \\\\")
    (out / "scale.tex").write_text("\\begin{tabular}{rrrrrrr}\n\\toprule\n & \\multicolumn{3}{c}{MCP} & \\multicolumn{3}{c}{UTCP} \\\\\n"
                                   "\\cmidrule(lr){2-4}\\cmidrule(lr){5-7}\n$N$ & Kalt (ms) & Wdh. (ms) & KiB & Kalt (ms) & Wdh. (ms) & KiB \\\\\n\\midrule\n"
                                   + "\n".join(rows) + "\n\\bottomrule\n\\end{tabular}\n")
    summary["scale"] = {f"{k[0]}|{k[1]}": {"cold_total_ms": summarize([float(r["cold_total_ms"]) for r in v]),
                                           "payload_bytes": int(v[0]["payload_bytes"])} for k, v in sg.items()}
    (RES / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib fehlt: nur Tabellen erzeugt")
        return
    plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": .3})

    def box(ax, groups, title, xlabel, log=True):
        keys = [k for k in ORDER if k in groups]
        ax.boxplot([groups[k] for k in keys], orientation="horizontal", whis=(5, 95), showfliers=True, flierprops={"markersize": 2},
                   medianprops={"color": "black"})
        ax.set_yticks(range(1, len(keys) + 1), [PLOT_LABEL[k] for k in keys])
        ax.invert_yaxis()
        if log:
            ax.set_xscale("log")
        ax.set_xlabel(xlabel)
        ax.set_title(title, fontsize=9)

    fig, axs = plt.subplots(1, 2, figsize=(10, 4.2), sharey=True)
    for ax, step, t in ((axs[0], "discover", "Discovery"), (axs[1], "scenario_total", "Gesamtes Szenario (lesen, freigeben, lesen)")):
        g = defaultdict(list)
        for r in cold:
            if r["step"] == step:
                g[r["config"]].append(float(r["total_ms"]))
        box(ax, g, t, "Dauer in ms (logarithmisch)")
    fig.tight_layout()
    fig.savefig(out / "fig_cold.pdf")
    fig, axs = plt.subplots(1, 2, figsize=(10, 4.2), sharey=True)
    for ax, op in zip(axs, ("read_item", "approve_item")):
        g = defaultdict(list)
        for r in warm:
            if r["tool"] == op and r["status"] == "ok":
                g[r["config"]].append(float(r["total_ms"]))
        box(ax, g, f"Einzelaufruf {op} (nach Discovery)", "Dauer in ms (logarithmisch)")
    fig.tight_layout()
    fig.savefig(out / "fig_warm.pdf")
    fig, axs = plt.subplots(1, 2, figsize=(10, 3.4))
    for proto, style in (("mcp", "o-"), ("utcp", "s--")):
        ns = sorted({k[1] for k in sg if k[0] == proto})
        axs[0].plot(ns, [st.median(float(r["cold_total_ms"]) for r in sg[(proto, n)]) for n in ns], style, label=proto.upper())
        axs[1].plot(ns, [int(sg[(proto, n)][0]["payload_bytes"]) / 1024 for n in ns], style, label=proto.upper())
    for ax, yl in zip(axs, ("Discovery (kalt), Median in ms", "Beschreibungsnutzlast in KiB")):
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlabel("Anzahl Tools $N$")
        ax.set_ylabel(yl)
        ax.legend()
    fig.tight_layout()
    fig.savefig(out / "fig_scale.pdf")
    print("fertig:", out)


if __name__ == "__main__":
    main()
