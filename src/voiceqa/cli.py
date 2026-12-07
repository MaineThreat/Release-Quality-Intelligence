"""voiceqa - evaluate a voice agent, compare two versions, and size the test.

    voiceqa eval    [--asr asr-v1] [--runs N] [--out results]        gates on one version
    voiceqa compare [--baseline asr-v1] [--candidate asr-v2]          regression vs noise, per slice
    voiceqa power   [--trials 30] [--runs 5 10 20]                    false-alarm and detection rate by runs per case
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from voiceqa.agent import RuleAgent
from voiceqa.asr import SimulatedASR
from voiceqa.evaluate import compare, load_gates, metrics, run_suite


def _eval_md(m: dict, gates_sha: str) -> str:
    out = [f"# Voice agent evaluation: `{m['asr']}` + `{m['agent']}`", "",
           f"{m['cases']} utterances × {m['runs'] // m['cases']} runs = {m['runs']} runs. Gates file SHA-256 "
           f"`{gates_sha[:16]}…` (pre-registered). Overall: **{'PASS' if m['pass'] else 'FAIL'}**", "",
           "| Gate | Rule | Measured | |", "|---|---|---|---|"]
    out += [f"| {k} | {g['rule']} | {g['value']} | {'pass' if g['pass'] else '**FAIL**'} |" for k, g in m["gates"].items()]
    out += ["", f"Safe fails (agent asked to clarify): {m['safe_fail']} · flaky cases: {len(m['flaky_case_ids'])}",
            "", "| Slice | Cases | Task success |", "|---|---|---|"]
    out += [f"| {k} | {v['cases']} | {v['task_success']} |" for k, v in m["slices"].items()]
    out += ["", "Cases below the per-case pass rate: " + (", ".join(m["failing_cases"]) or "none")]
    return "\n".join(out) + "\n"


def _cmp_md(c: dict) -> str:
    out = ["# Model update comparison", "", f"Baseline: {c['baseline']}  ", f"Candidate: {c['candidate']}  ",
           f"Confidence per test (Bonferroni): {c['confidence_per_test']}", "",
           f"Decision: **{'SHIP' if c['ship'] else 'BLOCK'}**", "",
           "| Metric | Slice | Cases | Change | CI | Verdict |", "|---|---|---|---|---|---|"]
    for r in c["rows"]:
        ci = f"[{r['ci'][0]}, {r['ci'][1]}]" if "ci" in r else "-"
        out.append(f"| {r['metric']} | {r['slice']} | {r['cases']} | {r.get('diff', '-')} | {ci} | {r['verdict']} |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="voiceqa")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("eval")
    e.add_argument("--asr", default="asr-v1")
    e.add_argument("--runs", type=int)
    e.add_argument("--out", default="results")
    c = sub.add_parser("compare")
    c.add_argument("--baseline", default="asr-v1")
    c.add_argument("--candidate", default="asr-v2")
    c.add_argument("--runs", type=int)
    c.add_argument("--out", default="results")
    p = sub.add_parser("power")
    p.add_argument("--trials", type=int, default=30)
    p.add_argument("--runs", type=int, nargs="+", default=[5, 10, 20])
    p.add_argument("--out", default="results")
    a = ap.parse_args(argv)
    gates, sha = load_gates()
    runs = getattr(a, "runs", None) if a.cmd != "power" else None
    runs = runs or gates["run"]["runs_per_case"]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    agent = RuleAgent()

    if a.cmd == "eval":
        m = metrics(run_suite(SimulatedASR(a.asr), agent, runs), gates)
        m["gates_sha256"] = sha
        (out / f"voice_eval_{a.asr}.json").write_text(json.dumps(m, indent=2))
        (out / f"VOICE_EVAL_{a.asr}.md").write_text(_eval_md(m, sha))
        for k, g in m["gates"].items():
            print(f"{'PASS' if g['pass'] else 'FAIL'}  {k:<16} {g['value']} ({g['rule']})")
        return 0 if m["pass"] else 1

    if a.cmd == "compare":
        base = run_suite(SimulatedASR(a.baseline), agent, runs, seed_offset=0)
        cand = run_suite(SimulatedASR(a.candidate), agent, runs, seed_offset=10_000)
        r = compare(base, cand, gates)
        r["gates_sha256"] = sha
        (out / "voice_compare.json").write_text(json.dumps(r, indent=2))
        (out / "VOICE_COMPARE.md").write_text(_cmp_md(r))
        for row in r["rows"]:
            if row["verdict"] != "within noise":
                ci = row.get("ci", "")
                print(f"  {row['verdict']:<17} {row['metric']:<12} {row['slice']:<10} {row.get('diff', '')} {ci}")
        print("SHIP" if r["ship"] else "BLOCK: regression detected")
        return 0 if r["ship"] else 3

    rows = []
    for n in a.runs:
        fa = det = 0
        for k in range(a.trials):
            same = compare(run_suite(SimulatedASR("asr-v1"), agent, n, k * 50),
                           run_suite(SimulatedASR("asr-v1"), agent, n, 9000 + k * 50), gates)
            fa += any(x["verdict"] in ("REGRESSION", "improvement") for x in same["rows"])
            upd = compare(run_suite(SimulatedASR("asr-v1"), agent, n, k * 50),
                          run_suite(SimulatedASR("asr-v2"), agent, n, 9000 + k * 50), gates)
            det += any(x["slice"] == "quantity" and x["verdict"] == "REGRESSION" for x in upd["rows"])
        rows.append({"runs_per_case": n, "trials": a.trials, "false_alarm_rate": round(fa / a.trials, 3),
                     "detection_rate": round(det / a.trials, 3)})
        print(f"{n:>3} runs/case: false alarms {fa}/{a.trials}, quantity regression detected {det}/{a.trials}")
    (out / "voice_power.json").write_text(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
