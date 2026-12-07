"""Flake detection, rerun policy and quarantine - the machinery behind "a red build means a real bug".

run_matrix() runs a pytest suite several times (varying run seed and test order) and records each test's outcome
per run. verdict() then applies the policy:
  * stable failures are triaged (devplat.triage) into real_bug / test_bug / environment;
  * tests that both pass and fail are flaky: they are allowed only if quarantine.toml lists them with an owner,
    ticket and unexpired date - an unquarantined flake fails the build until someone owns it;
  * build status: RED only for real_bug/test_bug, INFRA for environment-only failures, GREEN otherwise.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess  # nosec B404 - runs pytest on a path we choose
import sys
import tomllib
import xml.etree.ElementTree as ET  # nosec B405 - parses JUnit XML that our own pytest run just wrote
from pathlib import Path

from devplat.triage import RuleClassifier

ROOT = Path(__file__).resolve().parents[2]


def run_once(suite: str, run: int, reverse: bool, out: Path, env: dict | None = None) -> dict[str, dict]:
    xml = out / f"run{run}{'r' if reverse else ''}.xml"
    e = {**os.environ, **(env or {}), "FLAKE_RUN": str(run), "FLAKE_REVERSE": "1" if reverse else "0"}
    subprocess.run(
        [sys.executable, "-m", "pytest", suite, "-q", "-p", "no:cacheprovider", f"--junitxml={xml}"],  # nosec B603
        cwd=ROOT,
        env=e,
        capture_output=True,
        text=True,
        timeout=600,
    )
    res = {}
    for tc in ET.parse(xml).getroot().iter("testcase"):  # nosec B314
        tid = f"{tc.get('classname').replace('.', '/')}.py::{tc.get('name')}"
        fail = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
        res[tid] = {
            "passed": fail is None,
            "message": (fail.get("message") or "") if fail is not None else "",
            "text": fail.text or "" if fail is not None else "",
        }
    return res


def failing_frame(text: str) -> str:
    """Last 'path:line' frame of a pytest traceback (pytest prints 'path:line: ExcType')."""
    frames = [ln.split(": ")[0] for ln in text.splitlines() if ".py:" in ln and ": " in ln and not ln.startswith(" ")]
    return frames[-1] if frames else ""


def run_matrix(suite: str, runs: int, out: Path, env: dict | None = None) -> dict[str, list[dict]]:
    out.mkdir(parents=True, exist_ok=True)
    matrix: dict[str, list[dict]] = {}
    for i in range(runs):
        for tid, r in run_once(suite, i, reverse=bool(i % 2), out=out, env=env).items():
            matrix.setdefault(tid, []).append(r)
    return matrix


def build_date() -> dt.date:
    """The release candidate's date: the HEAD commit date, so a quarantine that has expired blocks new commits but
    does not retroactively turn an old build red. Falls back to today outside a git checkout."""
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs"], cwd=ROOT, capture_output=True, text=True, timeout=10)  # nosec B603 B607
        return dt.date.fromisoformat(out.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return dt.date.today()


def load_quarantine(path: Path = ROOT / "quarantine.toml", today: dt.date | None = None) -> tuple[dict, list[str]]:
    today = today or build_date()
    entries, problems = {}, []
    for e in tomllib.loads(path.read_text()).get("test", []) if path.exists() else []:
        missing = [k for k in ("id", "owner", "ticket", "expires") if not e.get(k)]
        if missing:
            problems.append(f"quarantine entry {e.get('id', '?')} is missing {', '.join(missing)}")
            continue
        if e["expires"] < today:
            problems.append(f"quarantine for {e['id']} expired on {e['expires']} (owner {e['owner']}, {e['ticket']})")
        elif (e["expires"] - today).days > 30:
            problems.append(f"quarantine for {e['id']} is longer than 30 days")
        entries[e["id"]] = e
    return entries, problems


def verdict(matrix: dict[str, list[dict]], quarantine: dict, q_problems: list[str], clf=None) -> dict:
    clf = clf or RuleClassifier()
    rows = []
    for tid, runs in sorted(matrix.items()):
        fails = [r for r in runs if not r["passed"]]
        if not fails:
            rows.append({"test": tid, "status": "stable", "fail_rate": 0.0})
            continue
        rate = len(fails) / len(runs)
        rec = {
            "message": fails[0]["message"] + "\n" + fails[0]["text"][-2000:],
            "failing_frame": failing_frame(fails[0]["text"]),
            "passed_on_rerun": len(fails) < len(runs),
            "fail_rate": rate,
        }
        label, why = clf.predict(rec)
        rows.append(
            {
                "test": tid,
                "status": label,
                "fail_rate": rate,
                "why": why,
                "quarantined": tid in quarantine,
                "message": fails[0]["message"][:160],
            }
        )
    reds = [r for r in rows if r["status"] in ("real_bug", "test_bug") and not r.get("quarantined")]
    new_flakes = [r for r in rows if r["status"] == "flaky" and not r["quarantined"]]
    infra = [r for r in rows if r["status"] == "environment"]
    if reds:
        status, code = "RED", 1
    elif new_flakes or q_problems:
        status, code = "RED (unowned flake)", 2
    elif infra:
        status, code = "INFRA", 3
    else:
        status, code = "GREEN", 0
    return {
        "status": status,
        "exit": code,
        "rows": rows,
        "quarantine_problems": q_problems,
        "new_flakes": [r["test"] for r in new_flakes],
    }


def to_markdown(v: dict, runs: int) -> str:
    lines = [
        f"# Flake and failure triage ({runs} runs, alternating test order)",
        "",
        f"**Build status: {v['status']}**",
        "",
        "| Test | Verdict | Fail rate | Quarantined | Why |",
        "|---|---|---|---|---|",
    ]
    for r in v["rows"]:
        lines.append(
            f"| `{r['test'].split('::')[-1]}` | {r['status']} | {r['fail_rate']:.0%} | "
            f"{'yes' if r.get('quarantined') else ''} | {r.get('why', '')} |"
        )
    for p in v["quarantine_problems"]:
        lines.append(f"\n- QUARANTINE: {p}")
    for t in v["new_flakes"]:
        lines.append(f"\n- NEW FLAKE (not quarantined): {t} - fix it or add an owned, dated entry to quarantine.toml")
    return "\n".join(lines) + "\n"
