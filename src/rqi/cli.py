"""rqi - Release Quality Intelligence.

    rqi bench   [--executor local|docker] [--out results]   run, triage and audit every recorded agent run
    rqi analyze PATH [--json]                               first-look analysis of an unfamiliar repository
    rqi validate                                            check the benchmark's own integrity
    rqi seeds   [--ui] [--out results]                      defect-seed detection rate of the HelpDesk tests
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rqi")
    ap.add_argument("--benchmark", default=str(ROOT / "benchmark"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bench", help="run, triage and audit every recorded agent run")
    b.add_argument("--executor", choices=["local", "docker"], default="local")
    b.add_argument("--image", default="rqi-bench-env:latest")
    b.add_argument("--attempts", type=int, default=5)
    b.add_argument("--out", default=str(ROOT / "results"))
    b.add_argument("--min-triage-accuracy", type=float, default=1.0,
                   help="exit non-zero if triage accuracy against ground truth is below this")
    a = sub.add_parser("analyze", help="analyse an unfamiliar repository")
    a.add_argument("path")
    a.add_argument("--json", action="store_true")
    sub.add_parser("validate", help="check the benchmark's own integrity")
    sd = sub.add_parser("seeds", help="measure the HelpDesk test suite against planted defects")
    sd.add_argument("--ui", action="store_true", help="also run the browser suite (needs node + playwright)")
    sd.add_argument("--out", default=str(ROOT / "results"))
    args = ap.parse_args(argv)
    base = Path(args.benchmark)

    if args.cmd == "bench":
        from rqi.executor import DockerExecutor, LocalExecutor
        from rqi.report import run_benchmark, write

        ex = DockerExecutor(args.image) if args.executor == "docker" else LocalExecutor()
        res = run_benchmark(base, ex, args.attempts)
        j, md = write(res, Path(args.out))
        m = res["metrics"]
        print(f"triage accuracy {m['triage_correct']}/{m['runs']} · report {md} · data {j}")
        for r in res["runs"]:
            print(f"  {r['run_id']} {r['task']:<11} {r['agent']:<8} {r['verdict']:<20} {r['cause']:<16} "
                  f"{'ok' if r['triage_correct'] else 'MISMATCH'}  audit {r['audit']['score']}")
        return 0 if (m["triage_accuracy"] or 0) >= args.min_triage_accuracy else 1

    if args.cmd == "analyze":
        from rqi.analyze import analyze, to_markdown

        rep = analyze(Path(args.path))
        print(json.dumps(asdict(rep), indent=2) if args.json else to_markdown(rep))
        return 0

    if args.cmd == "validate":
        from rqi.benchmark import load_benchmark

        tasks, runs = load_benchmark(base)
        print(f"ok: {len(tasks)} tasks, {len(runs)} runs")
        return 0
    if args.cmd == "seeds":
        from rqi.seeds import main as seeds_main

        return seeds_main(Path(args.out), args.ui)
    return 2


if __name__ == "__main__":
    sys.exit(main())
