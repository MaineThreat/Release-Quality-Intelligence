"""Defect-seed harness: measure the HelpDesk test suite by how many deliberately planted defects it catches.

For a clean baseline and then each seed in ``helpdesk.seeds.SEEDS``, the API/unit/property suite (pytest) and,
optionally, the browser suite (Node Playwright) run with ``HELPDESK_SEED`` set. A seed is *caught* when at least one
test fails. The gate: the baseline passes and every seed is caught (detection rate 100%).
"""

from __future__ import annotations

import json
import os

# Runs this repository's own test suites and parses the JUnit file pytest just wrote.
import subprocess  # nosec B404
import sys
import tempfile
import xml.etree.ElementTree as ET  # nosec B405
from pathlib import Path

from helpdesk.seeds import SEEDS

ROOT = Path(__file__).resolve().parents[2]


def _pytest(seed: str | None) -> list[str]:
    env = {**os.environ, "HELPDESK_SEED": seed or ""}
    with tempfile.TemporaryDirectory() as d:
        junit = Path(d) / "j.xml"
        subprocess.run([sys.executable, "-m", "pytest", "tests_helpdesk", "-q", "-p", "no:cacheprovider",  # nosec B603
                        f"--junitxml={junit}"], cwd=ROOT, env=env, capture_output=True, check=False)
        failed = []
        for tc in ET.parse(junit).getroot().iter("testcase"):  # nosec B314
            if tc.find("failure") is not None or tc.find("error") is not None:
                failed.append(f"{tc.get('classname', '').split('.')[-1]}::{tc.get('name')}")
        return failed


def _ui(seed: str | None) -> list[str]:
    env = {**os.environ, "HELPDESK_SEED": seed or "", "PYTHON": sys.executable}
    p = subprocess.run(["node", "tests_helpdesk/ui/console.test.cjs"], cwd=ROOT, env=env,  # nosec B603 B607
                       capture_output=True, text=True, check=False)
    fails = [ln[5:].split(" - ")[0] for ln in p.stdout.splitlines() if ln.startswith("FAIL ")]
    return [f"ui::{f}" for f in fails] or ([f"ui::exit {p.returncode}"] if p.returncode else [])


def run(ui: bool = False) -> dict:
    def both(seed):
        return _pytest(seed) + (_ui(seed) if ui else [])

    baseline = both(None)
    rows = []
    for name, desc in SEEDS.items():
        caught_by = both(name)
        rows.append({"seed": name, "defect": desc, "caught": bool(caught_by), "caught_by": caught_by})
    caught = sum(r["caught"] for r in rows)
    return {"suites": ["pytest tests_helpdesk"] + (["node ui"] if ui else []), "baseline_failures": baseline,
            "seeds": rows, "detection_rate": round(caught / len(rows), 3),
            "pass": not baseline and caught == len(rows)}


def to_markdown(r: dict) -> str:
    out = ["# Defect-seed report", "", f"Suites: {', '.join(r['suites'])}. Baseline failures: "
           f"{len(r['baseline_failures'])}. Detection rate **{r['detection_rate']:.0%}** "
           f"({'PASS' if r['pass'] else 'FAIL'}).", "", "| Seed | Planted defect | Caught | Tests that failed |",
           "|---|---|---|---|"]
    for s in r["seeds"]:
        shown = ", ".join(f"`{t}`" for t in s["caught_by"][:4]) + (f" +{len(s['caught_by']) - 4} more"
                                                                  if len(s["caught_by"]) > 4 else "")
        out.append(f"| `{s['seed']}` | {s['defect']} | {'yes' if s['caught'] else '**NO**'} | {shown or '-'} |")
    return "\n".join(out) + "\n"


def main(out: Path, ui: bool) -> int:
    r = run(ui)
    out.mkdir(parents=True, exist_ok=True)
    (out / "seeds.json").write_text(json.dumps(r, indent=2))
    (out / "SEED_REPORT.md").write_text(to_markdown(r))
    print(f"baseline failures {len(r['baseline_failures'])} · detection rate {r['detection_rate']:.0%}")
    for s in r["seeds"]:
        print(f"  {'caught' if s['caught'] else 'MISSED':<7} {s['seed']:<20} {len(s['caught_by'])} failing tests")
    return 0 if r["pass"] else 1
