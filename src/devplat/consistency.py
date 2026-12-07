"""Cross-surface consistency harness.

`run()` starts a fresh server per surface, replays api/scenarios.json through the raw API, the generated client, the
CLI (subprocess) and the MCP server (subprocess), normalises each result, and reports
  * drift      - a surface's result differs from the raw API's for the same step, and
  * mismatch   - a result differs from the scenario's `expect` (the product contract).
`parity()` checks statically that every field and operation in surfaces.toml exists on every surface.
Both are used by `plat-qa consistency` and by the release gate.
"""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404 - runs our own CLI / MCP modules with fixed argv
import sys
import tomllib
from pathlib import Path

import httpx

from devplat import schema
from devplat.client import ApiError, Client
from devplat.errors import ERRORS
from devplat.live import live_server

HERE = Path(__file__).parent
SCENARIOS = HERE / "api" / "scenarios.json"
SURFACES = HERE / "surfaces.toml"
ROOT = HERE.parent.parent
TF_SRC = ROOT / "terraform-provider-devplat" / "internal" / "provider"
PY = sys.executable
ID = re.compile(r"^prj_[a-z0-9]{8}$")
TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
ROUTES = {
    "list_projects": ("GET", "/v1/projects"),
    "create_project": ("POST", "/v1/projects"),
    "get_project": ("GET", "/v1/projects/{id}"),
    "update_project": ("PATCH", "/v1/projects/{id}"),
    "delete_project": ("DELETE", "/v1/projects/{id}"),
}


def normalise(kind: str, payload) -> dict:
    """Make results comparable across surfaces: drop generated values but keep whether they were well-formed."""
    if kind == "error":
        return {"error": payload["code"], "message": payload["message"]}
    if payload is None or (isinstance(payload, dict) and ("deleted" in payload or payload == {})):
        return {"deleted": True}
    if isinstance(payload, dict) and "projects" in payload:
        return {"names": [p["name"] for p in payload["projects"]]}
    if isinstance(payload, list):
        return {"names": [p["name"] for p in payload]}
    out = {k: v for k, v in payload.items() if k not in ("id", "created_at")}
    out["id_ok"] = bool(ID.match(payload.get("id", "")))
    out["created_at_ok"] = bool(TS.match(payload.get("created_at", "")))
    return out


# --- surface adapters: each returns (kind, payload, raw_object) where raw_object keeps ids for @N references ---------


class ApiSurface:
    name = "api"

    def __init__(self, base: str, token: str, env: dict | None = None):
        self.http = httpx.Client(base_url=base, headers={"Authorization": f"Bearer {token}"}, timeout=10)

    def call(self, op: str, args: dict):
        method, path = ROUTES[op]
        args = dict(args)
        path = path.replace("{id}", args.pop("project_id", ""))
        r = self.http.request(method, path, json=args if method in ("POST", "PATCH") else None)
        if r.status_code >= 400:
            return "error", r.json()["error"]
        return "ok", r.json() if r.content else None

    def close(self):
        self.http.close()


class ClientSurface:
    name = "client"

    def __init__(self, base: str, token: str, env: dict | None = None):
        self.c = Client(base, token)

    def call(self, op: str, args: dict):
        args = dict(args)
        try:
            if op == "create_project":
                out = self.c.create_project(args.pop("name"), args.pop("region"), **args)
            elif op == "list_projects":
                out = self.c.list_projects()
            else:
                out = getattr(self.c, op)(args.pop("project_id"), **args)
        except ApiError as e:
            return "error", {"code": e.code, "message": e.message}
        return "ok", out

    def close(self):
        pass


class CliSurface:
    name = "cli"

    def __init__(self, base: str, token: str, env: dict | None = None):
        self.env = {**(env or {}), "PLATFORM_URL": base, "PLATFORM_TOKEN": token}

    def call(self, op: str, args: dict):
        import os

        args = dict(args)
        action = op.split("_")[0]
        argv = [PY, "-m", "devplat.cli", "--output", "json", "projects", action]
        if op == "create_project":
            argv += [args.pop("name"), "--region", args.pop("region")]
        elif "project_id" in args:
            argv.append(args.pop("project_id"))
        for k, v in args.items():
            argv += [f"--{k}", str(v)]
        p = subprocess.run(argv, capture_output=True, text=True, env={**os.environ, **self.env}, timeout=30)  # nosec B603
        if p.returncode != 0:
            return "error", json.loads(p.stderr)["error"]
        return "ok", json.loads(p.stdout)

    def close(self):
        pass


class McpSurface:
    name = "mcp"

    def __init__(self, base: str, token: str, env: dict | None = None):
        import os

        self.p = subprocess.Popen(
            [PY, "-m", "devplat.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,  # nosec B603
            text=True,
            env={**os.environ, **(env or {}), "PLATFORM_URL": base, "PLATFORM_TOKEN": token},
        )
        self.n = 0
        init = self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "qa"}})
        assert init["result"]["protocolVersion"] == "2024-11-05"
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")

    def rpc(self, method: str, params: dict) -> dict:
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def call(self, op: str, args: dict):
        res = self.rpc("tools/call", {"name": op, "arguments": args})["result"]
        payload = json.loads(res["content"][0]["text"])
        return ("error", payload["error"]) if res.get("isError") else ("ok", payload)

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)


ADAPTERS = {"api": ApiSurface, "client": ClientSurface, "cli": CliSurface, "mcp": McpSurface}


def _resolve(args: dict, raw: list) -> dict:
    out = {}
    for k, v in args.items():
        if isinstance(v, str) and v.startswith("@"):
            idx, field = v[1:].split(".")
            v = raw[int(idx)][field]
        out[k] = v
    return out


def run_surface(surface: str, scenarios: list[dict], env: dict | None = None) -> list[list[dict]]:
    """Run all scenarios on one surface against its own fresh server; return normalised results per step."""
    token = "consistency-token"
    with live_server({**(env or {}), "PLATFORM_TOKEN": token}) as base:
        adapter = ADAPTERS[surface](base, token, env)
        try:
            results = []
            for sc in scenarios:
                raw, norm = [], []
                for step in sc["steps"]:
                    kind, payload = adapter.call(step["op"], _resolve(step["args"], raw))
                    raw.append(payload if isinstance(payload, dict) else {})
                    norm.append(normalise(kind, payload))
                results.append(norm)
            return results
        finally:
            adapter.close()


def expectation_problems(expect: dict, got: dict) -> list[str]:
    probs = []
    for k, v in expect.items():
        if k == "names_start":  # other scenarios share the server, so only the newest entries are checked
            if got.get("names", [])[: len(v)] != v:
                probs.append(f"newest projects: expected {v}, got {got.get('names', [])[: len(v)]}")
        elif got.get(k) != v:
            probs.append(f"{k}: expected {v!r}, got {got.get(k)!r}")
    if "error" in expect and "error" in got:
        catalog = ERRORS[got["error"]][1]
        if "{" not in catalog and got.get("message") != catalog:
            probs.append(f"message is not the catalog text: {got.get('message')!r}")
    if "error" not in expect and "error" in got:
        probs.append(f"unexpected error {got['error']}: {got.get('message')}")
    if "id_ok" in got and not (got["id_ok"] and got["created_at_ok"]):
        probs.append("id or created_at malformed")
    return probs


def run(surfaces=("api", "client", "cli", "mcp"), env: dict | None = None) -> dict:
    data = json.loads(SCENARIOS.read_text())
    scenarios = data["scenarios"]
    per = {s: run_surface(s, scenarios, env) for s in surfaces}
    findings = []
    for i, sc in enumerate(scenarios):
        for j, step in enumerate(sc["steps"]):
            ref = per["api"][i][j]
            for s in surfaces:
                got = per[s][i][j]
                if s != "api" and got != ref:
                    diff = sorted(k for k in set(got) | set(ref) if got.get(k) != ref.get(k))
                    findings.append(
                        {
                            "type": "drift",
                            "scenario": sc["name"],
                            "step": j,
                            "surface": s,
                            "fields": diff,
                            "api": {k: ref.get(k) for k in diff},
                            "got": {k: got.get(k) for k in diff},
                        }
                    )
                for p in expectation_problems(step.get("expect", {}), got):
                    findings.append({"type": "mismatch", "scenario": sc["name"], "step": j, "surface": s, "problem": p})
    steps = sum(len(sc["steps"]) for sc in scenarios)
    return {
        "surfaces": list(surfaces),
        "scenarios": len(scenarios),
        "steps": steps,
        "comparisons": steps * len(surfaces),
        "findings": findings,
    }


def parity() -> list[str]:
    """Static check: every field/operation in surfaces.toml exists on every surface it claims."""
    from devplat.cli import build_parser
    from devplat.mcp_server import tool_defs

    m = tomllib.loads(SURFACES.read_text())
    spec = schema.load_spec()
    problems = []
    tools = {t["name"]: t for t in tool_defs(spec)}
    parser = build_parser()
    proj = next(a for a in parser._subparsers._group_actions[0].choices["projects"]._actions if a.dest == "action")
    cli_actions = proj.choices
    tf_src = "\n".join(p.read_text() for p in TF_SRC.glob("*.go")) if TF_SRC.exists() else ""
    html = (HERE / "console" / "index.html").read_text()
    spec_fields = set(schema.resolve(spec, {"$ref": "#/components/schemas/ProjectCreate"})["properties"])
    spec_ops = {op["operationId"] for _, _, op in schema.operations(spec)}
    for missing in spec_fields - set(m["fields"]):
        problems.append(f"field {missing} is in the spec but not in surfaces.toml")
    for missing in spec_ops - set(m["operations"]):
        problems.append(f"operation {missing} is in the spec but not in surfaces.toml")
    create_dests = {a.dest for a in cli_actions["create"]._actions}
    for where in m["fields"].values():
        if where["cli"] not in create_dests:
            problems.append(f"CLI `projects create` has no {where['cli']} argument")
        if where["mcp"] not in tools["create_project"]["inputSchema"]["properties"]:
            problems.append(f"MCP create_project has no {where['mcp']} parameter")
        if f'tfsdk:"{where["terraform"]}"' not in tf_src:
            problems.append(f"Terraform provider has no {where['terraform']} attribute")
        if f'id="{where["console"]}"' not in html:
            problems.append(f"Console form has no #{where['console']} field")
    for op, where in m["operations"].items():
        if where["cli"] not in cli_actions:
            problems.append(f"CLI has no `projects {where['cli']}` for {op}")
        if where["mcp"] not in tools:
            problems.append(f"MCP has no {where['mcp']} tool for {op}")
        if not where["console"] and not where.get("gap"):
            problems.append(f"{op} is missing from the Console without a recorded gap")
    return problems


def to_markdown(rep: dict, parity_problems: list[str]) -> str:
    lines = [
        "# Cross-surface consistency",
        "",
        f"{rep['scenarios']} scenarios, {rep['steps']} steps, {len(rep['surfaces'])} surfaces "
        f"({', '.join(rep['surfaces'])}): {rep['comparisons']} results compared.",
        "",
    ]
    if not rep["findings"] and not parity_problems:
        lines.append("No drift: every surface behaved identically and matched the documented contract.")
    for f in rep["findings"]:
        if f["type"] == "drift":
            lines.append(
                f"- DRIFT {f['surface']} - {f['scenario']} (step {f['step']}): API {f['api']} vs {f['surface']} {f['got']}"
            )
        else:
            lines.append(f"- CONTRACT {f['surface']} - {f['scenario']} (step {f['step']}): {f['problem']}")
    for p in parity_problems:
        lines.append(f"- PARITY {p}")
    return "\n".join(lines) + "\n"
