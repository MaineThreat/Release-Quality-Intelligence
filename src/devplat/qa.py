"""`plat-qa` - test strategy tooling for the DevPlat surfaces.

plat-qa consistency [--seed S]     cross-surface drift (exit 1 on drift)
plat-qa specdiff [--proposal P]    breaking-change gate + ripple map (exit 1 if the gate fails)
plat-qa testgen [--write]          generate the AI-first suites, review them, score them by mutation
plat-qa flake [--runs N]           run the planted-failure demo suite, triage, apply quarantine (exit 1/2/3)
plat-qa triage                     score failure triage on the labelled set
plat-qa explore [--seed S]         copy lint, design tokens, docs-vs-product, upgrade path (exit 1 on findings)
plat-qa release-check              evaluate release_gates.toml (exit 5 = not ready)
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import tomllib
from pathlib import Path

from devplat import consistency, explore, flake, schema, specdiff, testgen, triage
from devplat.seeds import MUTANTS, SEEDS, active_seeds

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
GENERATED = ROOT / "tests_platform" / "generated" / "test_generated_reviewed.py"
GATES = HERE / "release_gates.toml"


def _write(out: Path, name: str, text: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(text)


def cmd_consistency(a) -> int:
    env = {"PLAT_SEED": a.seed} if a.seed else None
    rep = consistency.run(env=env)
    par = consistency.parity()
    md = consistency.to_markdown(rep, par)
    print(md)
    _write(a.out, "consistency.md", md)
    return 1 if rep["findings"] or par else 0


def cmd_specdiff(a) -> int:
    base = schema.load_spec(schema.BASELINE_PATH)
    if a.proposal:
        p = specdiff.load_proposal(a.proposal)
        new, title, log = p["spec"], p["title"], p["changelog"]
    else:
        new, title, log = schema.load_spec(), "Current spec vs released 1.0.0", ""
    rows = specdiff.ripple(specdiff.diff(base, new))
    ok, problems = specdiff.gate(base, new, log)
    md = specdiff.to_markdown(title, rows, ok, problems)
    print(md)
    _write(a.out, f"specdiff-{a.proposal or 'current'}.md", md)
    return 0 if ok else 1


def testgen_report(work: Path) -> dict:
    rep = {}
    for mode in ("draft", "reviewed"):
        src = testgen.generate(mode)
        rv = testgen.review(src)
        ms = testgen.mutation_score(src, work)
        rep[mode] = {"tests": ms["tests"], "weak": sum(r["weak"] for r in rv), "review": rv, "mutation": ms}
    return rep


def cmd_testgen(a) -> int:
    if a.write:
        GENERATED.parent.mkdir(parents=True, exist_ok=True)
        GENERATED.write_text(testgen.generate("reviewed"))
        print(f"wrote {GENERATED}")
    rep = testgen_report(a.out / "generated")
    lines = [
        "# AI-first test generation: draft vs reviewed",
        "",
        "| Suite | Tests | Green on correct build | Weak tests (reviewer) | Mutants killed | Score |",
        "|---|---|---|---|---|---|",
    ]
    for mode, r in rep.items():
        m = r["mutation"]
        lines.append(
            f"| {mode} | {r['tests']} | {'yes' if not m['baseline_failures'] else 'NO'} | {r['weak']} | "
            f"{m['killed']}/{m['mutants']} | {m['score']:.0%} |"
        )
    lines += ["", "Surviving mutants (bugs the suite would ship):"]
    for mode, r in rep.items():
        for row in r["mutation"]["rows"]:
            if not row["killed"]:
                lines.append(f"- {mode}: {row['mutant']} - {row['description']}")
    lines += ["", "Reviewer findings on the draft suite:"]
    for t in rep["draft"]["review"]:
        lines.append(f"- `{t['test']}`: " + "; ".join(t["issues"]))
    md = "\n".join(lines) + "\n"
    print(md)
    _write(a.out, "testgen.md", md)
    fresh = testgen.generate("reviewed")
    if GENERATED.exists() and GENERATED.read_text() != fresh:
        print("committed generated suite is stale: run `plat-qa testgen --write`")
        return 1
    return 0


def cmd_flake(a) -> int:
    env = {"DEMO_BUILD": "rc", "PYTHONPATH": str(ROOT / "src")}
    m = flake.run_matrix("tests_flaky_demo", a.runs, a.out / "flake-runs", env=env)
    q, qp = flake.load_quarantine(today=dt.date.fromisoformat(a.today) if a.today else None)
    v = flake.verdict(m, q, qp)
    md = flake.to_markdown(v, a.runs)
    print(md)
    _write(a.out, "flake.md", md)
    return v["exit"]


def cmd_triage(a) -> int:
    e = triage.evaluate(triage.RuleClassifier(), triage.load_labeled())
    lines = [
        f"# Failure triage - {e['classifier']} on {e['n']} labelled failures",
        "",
        f"Accuracy {e['accuracy']:.0%}; real bugs dismissed as flaky/environment: {e['missed_real_bugs']}",
        "",
        "| Label | Precision | Recall |",
        "|---|---|---|",
    ]
    lines += [f"| {k} | {v['precision']:.0%} | {v['recall']:.0%} |" for k, v in e["per_label"].items()]
    lines += ["", "Misclassified:"] + [f"- {w['id']}: {w['label']} -> {w['predicted']} ({w['why']})" for w in e["wrong"]]
    md = "\n".join(lines) + "\n"
    print(md)
    _write(a.out, "triage.md", md)
    return 0


def cmd_explore(a) -> int:
    res = explore.run_all({"PLAT_SEED": a.seed} if a.seed else None)
    lines = ["# Exploratory-derived checks", ""]
    for k, v in res.items():
        lines.append(f"- {k}: {'OK' if not v else f'{len(v)} finding(s)'}")
        lines += [f"  - {x}" for x in v]
    md = "\n".join(lines) + "\n"
    print(md)
    _write(a.out, "explore.md", md)
    return 1 if any(res.values()) else 0


def release_check(out: Path) -> dict:
    g = tomllib.loads(GATES.read_text())
    rows = []

    def gate(name, ok, value, rule):
        rows.append({"gate": name, "ok": bool(ok), "value": value, "rule": rule})

    import subprocess  # nosec B404
    import sys

    p = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(ROOT / "tests_platform" / "test_contract.py")],  # nosec B603
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=600,
    )
    gate(
        "contract tests",
        p.returncode == 0,
        p.stdout.strip().splitlines()[-1] if p.stdout.strip() else p.returncode,
        f"failures <= {g['contract']['max_failures']}",
    )
    rep = consistency.run()
    par = consistency.parity()
    gate(
        "cross-surface drift",
        len(rep["findings"]) <= g["consistency"]["max_drift"],
        f"{len(rep['findings'])} in {rep['comparisons']} results",
        f"<= {g['consistency']['max_drift']}",
    )
    gate(
        "surface parity",
        len(par) <= g["consistency"]["max_parity_gaps"],
        len(par),
        f"<= {g['consistency']['max_parity_gaps']}",
    )
    ok, probs = specdiff.gate(schema.load_spec(schema.BASELINE_PATH), schema.load_spec())
    gate("breaking changes declared", ok, "; ".join(probs) or "none undeclared", "major bump + changelog")
    src = GENERATED.read_text() if GENERATED.exists() else ""
    weak = sum(r["weak"] for r in testgen.review(src))
    ms = testgen.mutation_score(src, out / "generated")
    gate(
        "generated suite mutation score",
        ms["score"] >= g["ai_tests"]["min_mutation_score"] and not ms["baseline_failures"],
        f"{ms['killed']}/{ms['mutants']}",
        f">= {g['ai_tests']['min_mutation_score']:.0%}",
    )
    gate("weak generated tests", weak <= g["ai_tests"]["max_weak_tests"], weak, f"<= {g['ai_tests']['max_weak_tests']}")
    q, qp = flake.load_quarantine()
    gate(
        "quarantine bounded and owned",
        len(q) <= g["flakes"]["max_quarantined"] and not qp,
        f"{len(q)} entries; {'; '.join(qp) or 'all owned and in date'}",
        f"<= {g['flakes']['max_quarantined']}, none expired",
    )
    e = triage.evaluate(triage.RuleClassifier(), triage.load_labeled())
    gate(
        "triage accuracy",
        e["accuracy"] >= g["triage"]["min_accuracy"],
        f"{e['accuracy']:.0%}",
        f">= {g['triage']['min_accuracy']:.0%}",
    )
    gate(
        "real bugs dismissed by triage",
        e["missed_real_bugs"] <= g["triage"]["max_missed_real_bugs"],
        e["missed_real_bugs"],
        f"<= {g['triage']['max_missed_real_bugs']}",
    )
    x = explore.run_all()
    for key, name in (
        ("error copy", "max_copy_issues"),
        ("design tokens", "max_token_issues"),
        ("docs vs product", "max_docs_mismatches"),
        ("upgrade path", "max_upgrade_issues"),
    ):
        gate(key, len(x[key]) <= g["exploratory"][name], len(x[key]), f"<= {g['exploratory'][name]}")
    return {
        "ready": all(r["ok"] for r in rows),
        "rows": rows,
        "gates_sha256": hashlib.sha256(GATES.read_bytes()).hexdigest(),
    }


def cmd_release(a) -> int:
    if active_seeds() or os.environ.get("PLAT_MUTANT"):
        print("refusing to run the release check with PLAT_SEED or PLAT_MUTANT set")
        return 2
    r = release_check(a.out)
    lines = [
        f"# DevPlat release check: {'READY' if r['ready'] else 'NOT READY'}",
        "",
        f"Gates file SHA-256 `{r['gates_sha256']}`. Terraform acceptance and Playwright suites are separate "
            "required CI jobs.",
        "",
        "| Gate | Result | Value | Rule |",
        "|---|---|---|---|",
    ]
    lines += [f"| {x['gate']} | {'PASS' if x['ok'] else '**FAIL**'} | {x['value']} | {x['rule']} |" for x in r["rows"]]
    md = "\n".join(lines) + "\n"
    print(md)
    _write(a.out, "release-check.md", md)
    _write(a.out, "release-check.json", json.dumps(r, indent=2))
    return 0 if r["ready"] else 5


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="plat-qa", description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("results/platform"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("consistency")
    c.add_argument("--seed", choices=sorted(SEEDS))
    s = sub.add_parser("specdiff")
    s.add_argument("--proposal", choices=sorted(p.stem for p in specdiff.PROPOSALS.glob("*.json")))
    t = sub.add_parser("testgen")
    t.add_argument("--write", action="store_true")
    f = sub.add_parser("flake")
    f.add_argument("--runs", type=int, default=6)
    f.add_argument("--today", help="evaluate quarantine expiry as of this date (YYYY-MM-DD)")
    sub.add_parser("triage")
    e = sub.add_parser("explore")
    e.add_argument("--seed", choices=sorted(SEEDS))
    sub.add_parser("release-check")
    sub.add_parser("mutants").set_defaults(cmd="mutants")
    a = ap.parse_args(argv)
    if a.cmd == "mutants":
        for k, v in {**SEEDS, **MUTANTS}.items():
            print(f"{k:28} {v}")
        return 0
    return {
        "consistency": cmd_consistency,
        "specdiff": cmd_specdiff,
        "testgen": cmd_testgen,
        "flake": cmd_flake,
        "triage": cmd_triage,
        "explore": cmd_explore,
        "release-check": cmd_release,
    }[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
