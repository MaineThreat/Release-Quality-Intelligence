"""helpdesk - run or evaluate the support-ticket service.

    helpdesk serve [--host 127.0.0.1] [--port 8000] [--db helpdesk.sqlite]   needs HELPDESK_AGENT_TOKEN
    helpdesk eval  [--out results]                                          AI triage evaluation + gates
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="helpdesk")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--db", default=":memory:")
    e = sub.add_parser("eval")
    e.add_argument("--out", default="results")
    args = ap.parse_args(argv)

    if args.cmd == "serve":
        import uvicorn

        from helpdesk.api import create_app
        from helpdesk.service import HelpDesk

        uvicorn.run(create_app(HelpDesk(args.db)), host=args.host, port=args.port, log_level="warning")
        return 0

    from helpdesk.evaluate import evaluate, to_markdown
    from helpdesk.triage import KeywordModel

    m = evaluate(KeywordModel())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "triage_eval.json").write_text(json.dumps(m, indent=2))
    (out / "TRIAGE_EVAL.md").write_text(to_markdown(m))
    for k, g in m["gates"].items():
        print(f"{'PASS' if g['pass'] else 'FAIL'}  {k:<24} {g['value']} (>= {g['threshold']})")
    return 0 if m["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
