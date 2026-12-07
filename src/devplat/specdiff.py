"""OpenAPI breaking-change detection and ripple map.

diff(old, new) classifies every change between two specs as BREAKING or compatible, from the point of view of an
existing client (generated client, CLI, MCP agent, Terraform configuration). ripple() then uses surfaces.toml to list
what has to change on each surface, and gate() applies the release rule:
  * any breaking change needs a major version bump and a CHANGELOG entry naming it, and
  * a breaking change to a Terraform-managed attribute also needs a provider schema-version bump + state upgrader.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from devplat import schema

HERE = Path(__file__).parent
PROPOSALS = HERE / "api" / "proposals"


def _schemas(spec):
    return spec["components"]["schemas"]


def _props(spec, name):
    return _schemas(spec).get(name, {}).get("properties", {})


def diff(old: dict, new: dict) -> list[dict]:
    out = []

    def add(kind, where, detail, breaking):
        out.append({"kind": kind, "where": where, "detail": detail, "breaking": breaking})

    old_ops = {(m, p): op for m, p, op in schema.operations(old)}
    new_ops = {(m, p): op for m, p, op in schema.operations(new)}
    for k in old_ops.keys() - new_ops.keys():
        add("operation-removed", f"{k[0].upper()} {k[1]}", old_ops[k]["operationId"], True)
    for k in new_ops.keys() - old_ops.keys():
        add("operation-added", f"{k[0].upper()} {k[1]}", new_ops[k]["operationId"], False)
    for k in old_ops.keys() & new_ops.keys():
        for code in set(old_ops[k]["responses"]) - set(new_ops[k]["responses"]):
            add("response-removed", f"{k[0].upper()} {k[1]}", f"status {code}", code.startswith("2"))
        for code in set(new_ops[k]["responses"]) - set(old_ops[k]["responses"]):
            add("response-added", f"{k[0].upper()} {k[1]}", f"status {code}", code.startswith("2"))

    request = {"ProjectCreate", "ProjectUpdate"}
    for name, osch in _schemas(old).items():
        nsch = _schemas(new).get(name)
        if nsch is None:
            add("schema-removed", name, "", True)
            continue
        op, np_ = osch.get("properties", {}), nsch.get("properties", {})
        is_req = name in request
        for f in op.keys() - np_.keys():
            # removing a response field breaks readers; removing a request field breaks writers that send it
            add("field-removed", f"{name}.{f}", "", True)
        for f in np_.keys() - op.keys():
            required = f in nsch.get("required", [])
            add(
                "field-added", f"{name}.{f}", "required" if required else "optional", is_req and required
            )  # new required input breaks existing callers; a new output field does not
        for f in op.keys() & np_.keys():
            a, b = op[f], np_[f]
            if a.get("type") != b.get("type"):
                add("type-changed", f"{name}.{f}", f"{a.get('type')} -> {b.get('type')}", True)
            ae, be = set(a.get("enum", [])), set(b.get("enum", []))
            if ae and be:
                if ae - be:
                    add("enum-narrowed", f"{name}.{f}", f"removed {sorted(ae - be)}", True)
                if be - ae:
                    # new values a client may receive but not understand: breaking for responses only
                    add("enum-widened", f"{name}.{f}", f"added {sorted(be - ae)}", not is_req)
            if is_req:
                if b.get("maxLength", 10**9) < a.get("maxLength", 10**9) or b.get("minLength", 0) > a.get("minLength", 0):
                    add(
                        "constraint-tightened",
                        f"{name}.{f}",
                        f"length {a.get('minLength', 0)}-{a.get('maxLength')} -> "
                        f"{b.get('minLength', 0)}-{b.get('maxLength')}",
                        True,
                    )
                elif b.get("maxLength", 10**9) > a.get("maxLength", 10**9):
                    add(
                        "constraint-relaxed", f"{name}.{f}", f"maxLength {a.get('maxLength')} -> {b.get('maxLength')}", False
                    )
                if a.get("pattern") != b.get("pattern") and b.get("pattern"):
                    add("pattern-changed", f"{name}.{f}", f"{a.get('pattern')} -> {b.get('pattern')}", True)
            if a.get("default") != b.get("default"):
                add("default-changed", f"{name}.{f}", f"{a.get('default')} -> {b.get('default')}", True)
            if a.get("nullable") and not b.get("nullable") and not is_req:
                add("nullability-tightened", f"{name}.{f}", "", False)
            if b.get("nullable") and not a.get("nullable"):
                add("nullability-relaxed", f"{name}.{f}", "", not is_req)
        newly_required = set(nsch.get("required", [])) - set(osch.get("required", [])) - (np_.keys() - op.keys())
        for f in newly_required:
            add("field-now-required", f"{name}.{f}", "", is_req)
    return out


def ripple(changes: list[dict]) -> list[dict]:
    m = tomllib.loads((HERE / "surfaces.toml").read_text())
    rows = []
    for c in changes:
        field = c["where"].split(".")[-1] if "." in c["where"] else None
        surf = m["fields"].get(field) if field else None
        if not surf:
            if c["kind"].startswith("operation"):
                rows.append(
                    {
                        **c,
                        "actions": [
                            "regenerate client (python -m devplat.codegen)",
                            "add CLI command",
                            "MCP tool appears automatically",
                            "Terraform: decide resource/data source",
                            "Console: add or record a gap in surfaces.toml",
                        ],
                    }
                )
            else:
                rows.append({**c, "actions": ["regenerate client", "review consumers"]})
            continue
        acts = ["regenerate client (python -m devplat.codegen) and commit"]
        acts.append(f"CLI flag --{surf['cli']}: update choices/help and docs examples")
        acts.append(f"MCP param {surf['mcp']}: schema regenerates; update tool description if semantics changed")
        tf = f"Terraform attribute {surf['terraform']}"
        if c["breaking"]:
            tf += ": bump resource schema version, add a state upgrader, note it in the provider CHANGELOG"
        elif c["kind"] == "default-changed" or "nullab" in c["kind"]:
            tf += ": update Default/null handling to match, or every existing config shows a diff"
        else:
            tf += ": add/adjust attribute"
        acts.append(tf)
        acts.append(f"Console #{surf['console']}: update control, validation hint and empty/error copy")
        if c["kind"] in ("default-changed",):
            acts.append("update scenarios.json defaults (Console and Terraform tests read them)")
        rows.append({**c, "actions": acts})
    return rows


def gate(old: dict, new: dict, changelog: str = "") -> tuple[bool, list[str]]:
    changes = diff(old, new)
    breaking = [c for c in changes if c["breaking"]]
    problems = []
    ov, nv = (int(s["info"]["version"].split(".")[0]) for s in (old, new))
    if breaking and nv <= ov:
        problems.append(
            f"{len(breaking)} breaking change(s) but the major version did not change "
            f"({old['info']['version']} -> {new['info']['version']})"
        )
    for c in breaking:
        if c["where"] not in changelog:
            problems.append(f"breaking change {c['kind']} at {c['where']} is not in the changelog")
    return not problems, problems


def load_proposal(name: str) -> dict:
    """A proposal is the current spec plus a list of JSON-pointer-ish edits; see api/proposals/*.json."""
    spec = schema.load_spec()
    p = json.loads((PROPOSALS / f"{name}.json").read_text())
    for edit in p["edits"]:
        node = spec
        *parents, last = edit["path"].split("/")
        for part in parents:
            node = node[part]
        if edit.get("remove"):
            node.pop(last, None)
        else:
            node[last] = edit["value"]
    return {"spec": spec, "title": p["title"], "changelog": p.get("changelog", "")}


def to_markdown(title: str, rows: list[dict], ok: bool, problems: list[str]) -> str:
    lines = [f"## {title}", "", "| Change | Where | Detail | Breaking |", "|---|---|---|---|"]
    lines += [f"| {r['kind']} | `{r['where']}` | {r['detail']} | {'**yes**' if r['breaking'] else 'no'} |" for r in rows]
    lines += ["", f"Release gate: {'PASS' if ok else 'FAIL'}"] + [f"- {p}" for p in problems]
    for r in rows:
        lines += ["", f"Ripple for `{r['where']}`:"] + [f"- {a}" for a in r["actions"]]
    return "\n".join(lines) + "\n"
