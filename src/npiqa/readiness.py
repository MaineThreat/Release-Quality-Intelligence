"""Launch readiness: one decision from DFT review, structural coverage, build results and corrective actions,
judged against pre-registered criteria (readiness.toml, SHA-256 recorded), plus the executive report."""

from __future__ import annotations

import hashlib
import html
import tomllib
from pathlib import Path
from string import Template

from npiqa.analysis import summarize, triage, verify_actions
from npiqa.board import Board, load_board
from npiqa.builds import PHASES, generate
from npiqa.coverage import best_strategy, coverage, crossover_volume, evaluate_plan
from npiqa.dft import apply_fixes, review

CRITERIA = Path(__file__).parent / "readiness.toml"
TEMPLATE = Path(__file__).parent / "data" / "report_template.html"


def load_criteria(path: Path = CRITERIA) -> tuple[dict, str]:
    raw = Path(path).read_bytes()
    return tomllib.loads(raw.decode()), hashlib.sha256(raw).hexdigest()


def boards() -> dict[str, Board]:
    a = load_board()
    return {"A": a, "B": apply_fixes(a, review(a))}


def assess(phase: str = "PVT", data: dict | None = None) -> dict:
    """Readiness at the exit of ``phase``. PVT is built on rev A; PVT-2 on rev B with corrective actions in place."""
    cfg, sha = load_criteria()
    data = data or generate()
    board = boards()["B" if phase == "PVT-2" else "A"]
    findings = review(board)
    strat = best_strategy(board, cfg["coverage"]["annual_volume"], cfg["coverage"])
    chosen = strat["best"] or strat["max_achievable"]
    cov = coverage(board, chosen["methods"])
    s = summarize(data, phase)
    source = "PVT" if phase == "PVT-2" else phase
    rows = triage(data, source, cfg["analysis"])
    nxt = list(PHASES)[list(PHASES).index(phase) + 1] if phase != "PVT-2" else None
    verified = verify_actions(data, "PVT", "PVT-2", rows, cfg["analysis"]) if phase == "PVT-2" else []
    assigned = [r for r in rows if r["class"] != "random"]
    review_a = review(boards()["A"])                       # the design review of the board these failures were built on
    for row in rows:
        row["dft_link"] = [f.rule for f in review_a if row["ref"] in f.items] if row["class"] != "random" else []
    worst_cpk = min((c["cpk"] for c in s["capability"].values() if c["cpk"] is not None), default=None)
    high = [f for f in findings if f.severity == "high"]
    g = cfg
    gates = {
        "dft_high_open": (f"<= {g['dft']['max_open_high']}", len(high), len(high) <= g["dft"]["max_open_high"]),
        "coverage_overall": (f">= {g['coverage']['min_overall']}", cov["overall"],
                             cov["overall"] >= g["coverage"]["min_overall"]),
        "coverage_min_class": (f">= {g['coverage']['min_class']}", min(cov["by_class"].values()),
                               min(cov["by_class"].values()) >= g["coverage"]["min_class"]),
        "build_size": (f">= {g['build']['min_units']}", s["units"], s["units"] >= g["build"]["min_units"]),
        "first_pass_yield": (f">= {g['build']['min_fpy']}", s["fpy"], s["fpy"] >= g["build"]["min_fpy"]),
        "ntf_rate": (f"<= {g['build']['max_ntf_rate']}", s["ntf_rate"], s["ntf_rate"] <= g["build"]["max_ntf_rate"]),
        "min_cpk": (f">= {g['build']['min_cpk']}", worst_cpk, worst_cpk is not None and worst_cpk >= g["build"]["min_cpk"]),
        "actions_verified": ("all assigned causes", f"{sum(v['verified'] for v in verified)}/{len(assigned)}",
                             len(assigned) == sum(v["verified"] for v in verified)
                             if g["actions"]["require_verified"] else True),
    }
    gates = {k: {"rule": r, "value": v, "pass": bool(p)} for k, (r, v, p) in gates.items()}
    trend = [summarize(data, p) for p in PHASES if list(PHASES).index(p) <= list(PHASES).index(phase)]
    return {"phase": phase, "board": f"{board.name} rev {board.revision}", "board_changes": board.changes,
            "ready": all(x["pass"] for x in gates.values()), "gates": gates, "criteria_sha256": sha,
            "dft": [vars(f) for f in findings], "strategy": strat, "coverage": cov,
            "plan_evaluation": evaluate_plan(board, tuple(chosen["methods"]), cfg["coverage"]["annual_volume"]),
            "crossover_ict_fpt": crossover_volume("ICT", "FPT"), "summary": s, "triage": rows, "actions": verified,
            "trend": [{"phase": t["phase"], "units": t["units"], "fpy": t["fpy"], "ntf_rate": t["ntf_rate"]} for t in trend],
            "next_build": nxt, "issues_from": source}


def to_markdown(r: dict) -> str:
    st = "READY" if r["ready"] else "NOT READY"
    best = r["strategy"]["best"]
    out = [f"# Launch readiness: {r['board']} at {r['phase']} exit: **{st}**", "",
           f"Criteria pre-registered in `readiness.toml` (SHA-256 `{r['criteria_sha256'][:16]}…`). All data synthetic.", "",
           "## Decision gates", "", "| Gate | Rule | Measured | |", "|---|---|---|---|"]
    out += [f"| {k} | {g['rule']} | {g['value']} | {'pass' if g['pass'] else '**FAIL**'} |" for k, g in r["gates"].items()]
    out += ["", "## Build trend", "", "| Build | Units | First-pass yield | Retest-pass (NTF) per unit |",
            "|---|---|---|---|"]
    out += [f"| {t['phase']} | {t['units']} | {t['fpy']:.1%} | {t['ntf_rate']:.1%} |" for t in r["trend"]]
    out += ["", f"## Failure Pareto and root causes ({r['issues_from']} build)", "",
            "| Code | Failures | Retest pass | Root cause | Class | Owner |", "|---|---|---|---|---|---|"]
    out += [f"| {x['code']} | {x['failures']}/{x['tested']} | {x['ntf_rate']:.0%} | {x['cause']}"
            f"{' (predicted by ' + ', '.join(x['dft_link']) + ')' if x['dft_link'] else ''} | {x['class']} | {x['owner']} |"
            for x in r["triage"]]
    out += ["", "Actions by class: " + "; ".join(f"**{x['class']}**: {x['action']}" for x in
            {x["class"]: x for x in r["triage"]}.values())]
    if r["actions"]:
        out += ["", "## Corrective actions: effectiveness on the next build", "",
                "| Code | Owner | Before | After | Verified |", "|---|---|---|---|---|"]
        out += [f"| {a['code']} | {a['owner']} | {a['before']} | {a['after']} {a['note']} | "
                f"{'yes' if a['verified'] else '**no**'} |"
                for a in r["actions"]]
    out += ["", "## Schematic / DFT review", ""]
    out += [f"- **{f['severity']}** {f['rule']} {f['title']}: {', '.join(f['items'][:8])}. Fix: {f['fix']}"
            for f in r["dft"]] or ["- No open findings. Changes in this revision: " + "; ".join(r["board_changes"])]
    out += ["", "## Structural test strategy", ""]
    if best:
        out.append(f"Cheapest strategy meeting the coverage targets at {r['strategy']['volume']:,} units/year: "
                   f"**{' + '.join(best['methods'])}**, coverage {best['coverage']:.1%}, ${best['cost']:,.0f}/year.")
    else:
        m = r["strategy"]["max_achievable"]
        out.append(f"**No strategy meets the coverage targets on this revision.** Best possible: "
                   f"{' + '.join(m['methods'])}, {m['coverage']:.1%} overall, weakest class {m['min_class']:.1%}.")
    out += ["", "| Class | Coverage |", "|---|---|"] + [f"| {k} | {v:.1%} |" for k, v in r["coverage"]["by_class"].items()]
    out += ["", f"ICT becomes cheaper than flying probe above about {r['crossover_ict_fpt']:,} units/year."]
    return "\n".join(out) + "\n"


def to_html(r: dict) -> str:
    """Self-contained one-page executive report (layout in data/report_template.html)."""
    e = html.escape
    failing = sum(not g["pass"] for g in r["gates"].values())
    gate_rows = "".join(f"<tr><td>{e(k.replace('_', ' '))}</td><td>{e(str(g['rule']))}</td><td>{e(str(g['value']))}</td>"
                        f"<td class='{'p' if g['pass'] else 'f'}'>{'PASS' if g['pass'] else 'FAIL'}</td></tr>"
                        for k, g in r["gates"].items())
    trend = "".join(f"<tr><td>{t['phase']}</td><td>{t['units']}</td><td>{t['fpy']:.1%}</td><td>{t['ntf_rate']:.1%}</td></tr>"
                    for t in r["trend"])
    verified = {a["code"]: a for a in r["actions"]}
    issues = []
    for x in r["triage"]:
        if x["class"] == "random":
            continue
        link = f"<br><i>predicted by schematic review {e(', '.join(x['dft_link']))}</i>" if x["dft_link"] else ""
        status = "verified" if verified.get(x["code"], {}).get("verified") else "open"
        issues.append(f"<tr><td>{e(x['code'])}</td><td>{x['failures']}</td><td>{e(x['cause'])}{link}</td>"
                      f"<td>{e(x['owner'])}</td><td>{status}</td></tr>")
    best, top = r["strategy"]["best"], r["strategy"]["max_achievable"]
    strategy = (f"{' + '.join(best['methods'])} · {best['coverage']:.1%} coverage · ${best['cost']:,.0f}/yr" if best else
                f"No strategy meets the coverage targets on this revision; best possible {' + '.join(top['methods'])}, "
                f"weakest defect class at {top['min_class']:.1%}")
    dft = "".join(f"<li><b>{e(f['severity'])}</b> {e(f['title'])}: {e(', '.join(f['items'][:6]))}</li>" for f in r["dft"])
    return Template(TEMPLATE.read_text()).substitute(
        board=e(r["board"]), phase=e(r["phase"]), banner_colour="#1d7a46" if r["ready"] else "#a12a22",
        banner="READY FOR PRODUCTION RELEASE" if r["ready"] else f"NOT READY: {failing} of {len(r['gates'])} gates fail",
        gate_rows=gate_rows, trend=trend, strategy=e(strategy), dft=dft or "<li>No open findings</li>",
        issues_from=e(r["issues_from"]), issues="".join(issues), sha=r["criteria_sha256"][:16])
