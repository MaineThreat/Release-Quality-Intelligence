"""npiqa - NPI launch readiness: DFT review, structural test strategy, build data analysis, readiness and reports.

    npiqa review    [--rev A|B]                    schematic / DFT findings
    npiqa coverage  [--rev A|B] [--volume N]       coverage by method and class; cheapest strategy meeting the targets
    npiqa analyze   [--phase PVT]                  yield, Pareto, Cpk, root-cause triage
    npiqa readiness [--phase PVT|PVT-2] [--out D]  gates + executive report (Markdown, HTML, JSON); exit 4 if not ready
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from npiqa.analysis import summarize, triage
from npiqa.builds import GROUND_TRUTH, PHASES, generate
from npiqa.coverage import best_strategy, evaluate_plan
from npiqa.dft import review
from npiqa.readiness import assess, boards, load_criteria, to_html, to_markdown


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="npiqa")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("review", "coverage"):
        p = sub.add_parser(name)
        p.add_argument("--rev", choices=["A", "B"], default="A")
        if name == "coverage":
            p.add_argument("--volume", type=int)
    a_ = sub.add_parser("analyze")
    a_.add_argument("--phase", choices=list(PHASES), default="PVT")
    r_ = sub.add_parser("readiness")
    r_.add_argument("--phase", choices=["PVT", "PVT-2"], default="PVT")
    r_.add_argument("--out", default="results")
    a = ap.parse_args(argv)
    cfg, _ = load_criteria()

    if a.cmd == "review":
        for f in review(boards()[a.rev]):
            print(f"{f.severity.upper():<7}{f.rule}  {f.title}: {', '.join(f.items)}")
        return 0
    if a.cmd == "coverage":
        b = boards()[a.rev]
        s = best_strategy(b, a.volume or cfg["coverage"]["annual_volume"], cfg["coverage"])
        best = s["best"]
        top = s["max_achievable"]
        print(f"rev {a.rev} at {s['volume']:,} units/yr: " + (
            f"{' + '.join(best['methods'])}  coverage {best['coverage']:.1%}  ${best['cost']:,.0f}" if best else
            f"no strategy meets the targets; best possible {' + '.join(top['methods'])} "
            f"weakest class {top['min_class']:.1%}"))
        for row in evaluate_plan(b, tuple((best or top)["methods"]), s["volume"]):
            print(f"  {row['method']:<6} marginal {row['marginal_coverage']:.1%}  "
                  f"unique detects {row['unique']:>3}  ${row['cost']:,.0f}")
        return 0
    if a.cmd == "analyze":
        d = generate()
        s = summarize(d, a.phase)
        print(f"{a.phase}: {s['units']} units, first-pass yield {s['fpy']:.1%}, NTF {s['ntf_rate']:.1%}")
        rows = triage(d, a.phase, cfg["analysis"])
        for r in rows:
            mark = "ok" if GROUND_TRUTH[r["code"]] == r["class"] else "MISMATCH"
            print(f"  {r['code']:<18} {r['failures']:>3}  {r['class']:<11} {r['cause']}  [{mark} vs planted]")
        return 0
    r = assess(a.phase)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"npi_readiness_{a.phase}"
    (out / f"{stem}.json").write_text(json.dumps(r, indent=2, default=str))
    (out / f"{stem.upper()}.md").write_text(to_markdown(r))
    (out / f"{stem}.html").write_text(to_html(r))
    for k, g in r["gates"].items():
        print(f"{'PASS' if g['pass'] else 'FAIL'}  {k:<20} {g['value']} ({g['rule']})")
    print("READY" if r["ready"] else "NOT READY")
    return 0 if r["ready"] else 4


if __name__ == "__main__":
    sys.exit(main())
