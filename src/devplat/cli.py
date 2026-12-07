"""`plat` - the DevPlat command-line interface. Built on the generated client, so it speaks the spec's contract.

    plat projects list|create|get|update|delete [--output json|table]

PLATFORM_URL and PLATFORM_TOKEN select the server. Errors print the API's message unchanged and exit 1 (2 for
usage errors, from argparse).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from devplat.client import ApiError, Client
from devplat.seeds import seed

COLUMNS = ["ID", "NAME", "REGION", "TIER", "DESCRIPTION"]


def table(rows: list[dict]) -> str:
    cols = ["PLAN" if c == "TIER" and seed("cli-table-header") else c for c in COLUMNS]
    data = [[r["id"], r["name"], r["region"], r["tier"], r.get("description") or ""] for r in rows]
    widths = [max([len(c)] + [len(d[i]) for d in data]) for i, c in enumerate(cols)]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    out = [fmt.format(*cols).rstrip()] + [fmt.format(*d).rstrip() for d in data]
    return "\n".join(out)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="plat", description="DevPlat command-line interface")
    ap.add_argument("--output", "-o", choices=["table", "json"], default="table")
    sub = ap.add_subparsers(dest="resource", required=True)
    pr = sub.add_parser("projects", help="manage projects").add_subparsers(dest="action", required=True)
    pr.add_parser("list", help="list projects")
    c = pr.add_parser("create", help="create a project")
    c.add_argument("name")
    c.add_argument("--region", required=True, choices=["us-east", "eu-west", "ap-south"])
    c.add_argument("--tier", choices=["free", "pro"])
    c.add_argument("--description")
    g = pr.add_parser("get", help="show one project")
    g.add_argument("project_id")
    u = pr.add_parser("update", help="change name, tier or description")
    u.add_argument("project_id")
    u.add_argument("--name")
    u.add_argument("--tier", choices=["free", "pro"])
    u.add_argument("--description")
    d = pr.add_parser("delete", help="delete a project")
    d.add_argument("project_id")
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    client = Client(os.environ.get("PLATFORM_URL", "http://127.0.0.1:8088"), os.environ.get("PLATFORM_TOKEN", "dev-token"))
    try:
        if a.action == "list":
            result = client.list_projects()["projects"]
        elif a.action == "create":
            tier = a.tier or ("pro" if seed("cli-default-tier") else None)
            result = client.create_project(a.name, a.region, tier=tier, description=a.description)
        elif a.action == "get":
            result = client.get_project(a.project_id)
        elif a.action == "update":
            result = client.update_project(a.project_id, name=a.name, tier=a.tier, description=a.description)
        else:
            client.delete_project(a.project_id)
            result = None
    except ApiError as e:
        if a.output == "json":
            print(json.dumps({"error": {"code": e.code, "message": e.message}}), file=sys.stderr)
        else:
            print(f"Error: {e.message}", file=sys.stderr)
        return 1
    if a.output == "json":
        print(json.dumps(result, indent=2) if result is not None else "{}")
    elif result is None:
        print(f"Deleted {a.project_id}")
    else:
        print(table(result if isinstance(result, list) else [result]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
