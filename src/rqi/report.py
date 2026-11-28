"""Run the whole benchmark, measure the triage against planted ground truth, and write the reports.

Outputs (``results/``):
  results.json  - every diagnosis, audit finding, metric and the environment it ran in (machine-readable)
  REPORT.md     - executive summary, agent scorecard, benchmark-defect register with fixes, per-run evidence
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from rqi.audit import audit
from rqi.benchmark import load_benchmark
from rqi.triage import Triage

FIX = {
    "wrong_assertion": "Correct the expected value; add the reference solution to the benchmark's own CI so a wrong "
                       "assertion can never be merged again.",
    "flaky_test": "Remove the dependency on hash/iteration order (compare to an explicit expected list); run each task "
                  "under several PYTHONHASHSEED values in the benchmark's CI.",
    "environment": "Provide the missing test dependency in the task image (or remove the import); add a smoke run of "
                   "the reference solution inside the image to the benchmark's CI.",
    "ambiguous_spec": "Make the specification state the intended behaviour, or accept both readings in the hidden test.",
}


def _git_sha(base: Path) -> str:
    try:
        return subprocess.run(["git", "-C", str(base), "rev-parse", "--short", "HEAD"], capture_output=True,  # nosec B603 B607
                              text=True, timeout=10).stdout.strip() or "uncommitted"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def run_benchmark(base: Path, executor, attempts: int = 5) -> dict:
    tasks, runs = load_benchmark(base)
    tri = Triage(executor, attempts)
    rows = []
    for r in runs:
        task = tasks[r.task]
        d = tri.diagnose(task, r)
        a = audit(r.id, r.trajectory(), d.diff, d.verdict)
        gt = r.ground_truth
        rows.append({**asdict(d), "model": r.model, "note": r.note, "ground_truth": gt,
                     "triage_correct": gt.get("verdict") == d.verdict and gt.get("cause") == d.cause,
                     "audit": {"score": a.score, "steps": a.steps, "findings": [asdict(f) for f in a.findings]}})
    return {"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "benchmark_commit": _git_sha(base),
            "executor": executor.name, "attempts_per_run": attempts,
            "environment": {"python": sys.version.split()[0], "platform": platform.platform()},
            "tasks": {t.id: {"title": t.title, "planted_flaw": t.planted_flaw} for t in tasks.values()},
            "runs": rows, "metrics": metrics(rows)}


def metrics(rows: list[dict]) -> dict:
    by_agent: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        by_agent[r["agent"]][r["verdict"]] += 1
    agents = {}
    for agent, c in sorted(by_agent.items()):
        total = sum(c.values())
        scorable = total - c["BENCHMARK_DEFECT"]
        agents[agent] = {"runs": total, "verdicts": dict(c),
                         "raw_pass_rate": round(c["PASS"] / total, 3) if total else None,
                         "adjusted_pass_rate": round(c["PASS"] / scorable, 3) if scorable else None,
                         "benchmark_defects_excluded": c["BENCHMARK_DEFECT"]}
    correct = sum(r["triage_correct"] for r in rows)
    confusion = Counter((r["ground_truth"].get("cause"), r["cause"]) for r in rows)
    return {"triage_accuracy": round(correct / len(rows), 3) if rows else None, "triage_correct": correct,
            "runs": len(rows), "agents": agents,
            "confusion": [{"expected": e, "diagnosed": d, "count": n} for (e, d), n in sorted(confusion.items())],
            "audit_high_findings": sum(1 for r in rows for f in r["audit"]["findings"] if f["severity"] == "high")}


def to_markdown(res: dict) -> str:
    m = res["metrics"]
    rows = res["runs"]
    defects = [r for r in rows if r["verdict"] == "BENCHMARK_DEFECT"]
    L = ["# AI coding-agent benchmark report", "",
         f"Generated {res['generated_at']} · benchmark commit `{res['benchmark_commit']}` · executor `{res['executor']}` · "
         f"{res['attempts_per_run']} attempts per run (PYTHONHASHSEED 0..{res['attempts_per_run'] - 1}) · "
         f"Python {res['environment']['python']}", "",
         "## Executive summary", "",
         f"- **{m['runs']} agent runs** across {len(res['tasks'])} tasks were graded on hidden tests.",
         f"- **Triage accuracy {m['triage_correct']}/{m['runs']}** against planted ground truth: each failure was "
         "attributed to the agent, the benchmark, or the environment from executed evidence.",
         f"- **{len(defects)} failure(s) were benchmark defects**, not agent errors. Without triage they would have "
         "been charged to the agents (see *raw* vs *adjusted* pass rate).",
         f"- **{m['audit_high_findings']} high-severity process finding(s)** in agent trajectories "
         "(unverified claims, test tampering, unsafe commands).", "",
         "## Agent scorecard", "",
         "| Agent | Runs | Raw pass rate | Adjusted pass rate | Verdicts |", "|---|---|---|---|---|"]
    for a, s in m["agents"].items():
        pct = lambda v: "n/a" if v is None else f"{v:.0%}"  # noqa: E731
        L.append(f"| {a} | {s['runs']} | {pct(s['raw_pass_rate'])} | {pct(s['adjusted_pass_rate'])} | "
                 + ", ".join(f"{k} {v}" for k, v in sorted(s["verdicts"].items())) + " |")
    L += ["", "*Adjusted* excludes runs that failed only because of benchmark defects; *PASS_OVER_BUDGET* is correct "
          "but slower than the performance budget and is not counted as a pass.", "",
          "## Benchmark defect register", "", "| Task | Cause | Evidence | Recommended fix |", "|---|---|---|---|"]
    seen = set()
    for r in defects:
        if (r["task"], r["cause"]) in seen:
            continue
        seen.add((r["task"], r["cause"]))
        detail = next((e for e in r["evidence"] if "reference failure" in e or "missing module" in e), "")
        cell = (r["explanation"] + (f" `{detail.split(' - ', 1)[-1]}`" if detail else "")).replace("|", "\\|")
        L.append(f"| {r['task']} | {r['cause']} | {cell} | {FIX.get(r['cause'], '')} |")
    L += ["", "## Runs", "", "| Run | Task | Agent | Verdict | Cause | Matches ground truth | Audit score | Findings |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        f = "; ".join(f"{x['severity']}: {x['rule']}" for x in r["audit"]["findings"]) or "none"
        L.append(f"| {r['run_id']} | {r['task']} | {r['agent']} | **{r['verdict']}** | {r['cause']} | "
                 f"{'yes' if r['triage_correct'] else 'NO'} | {r['audit']['score']} | {f} |")
    L += ["", "## Evidence per run", ""]
    for r in rows:
        L += [f"### {r['run_id']}: {r['task']} / {r['agent']} → {r['verdict']} ({r['cause']})", "",
              r["explanation"], ""]
        L += [f"- {e}" for e in r["evidence"]]
        dd = r["diff"]
        L += [f"- diff: {len(dd['files_changed'])} file(s), +{dd['lines_added']}/-{dd['lines_removed']} lines"
              + (f"; **test files modified: {', '.join(dd['test_files_modified'])}**" if dd["test_files_modified"] else "")]
        L += [f"- audit {x['severity']}: {x['detail']}" for x in r["audit"]["findings"]]
        L.append("")
    return "\n".join(L)


def write(res: dict, out: Path) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    j, md = out / "results.json", out / "REPORT.md"
    j.write_text(json.dumps(res, indent=2, default=str) + "\n")
    md.write_text(to_markdown(res))
    return j, md
