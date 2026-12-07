"""DevPlat MCP server (stdio, newline-delimited JSON-RPC 2.0, protocol 2024-11-05).

Tools are derived from the OpenAPI spec - one per operation, with the input schema built from the path parameters
and request body - so a field added to the API appears in MCP without hand-editing. Results are the API's JSON;
API errors come back as tool results with isError=true and the API's message unchanged.
"""

from __future__ import annotations

import json
import os
import sys

from devplat import schema
from devplat.client import ApiError, Client
from devplat.codegen import snake
from devplat.seeds import seed

PROTOCOL = "2024-11-05"


def tool_defs(spec: dict | None = None) -> list[dict]:
    spec = spec or schema.load_spec()
    tools = []
    for method, path, op in schema.operations(spec):
        props, required = {}, []
        for p in spec["paths"][path].get("parameters", []):
            props[p["name"]] = {"type": "string", "description": "Project ID, for example prj_1a2b3c4d"}
            required.append(p["name"])
        req = schema.request_schema(spec, method, path)
        if req:
            body = schema.resolve(spec, req)
            for k, v in body["properties"].items():
                props[k] = {
                    kk: vv for kk, vv in v.items() if kk in ("type", "enum", "description", "maxLength", "minLength")
                }
            required += body.get("required", [])
        tools.append(
            {
                "name": snake(op["operationId"]),
                "description": op["summary"] + ".",
                "inputSchema": {"type": "object", "properties": props, "required": required},
            }
        )
    return tools


def call_tool(client: Client, name: str, args: dict) -> dict:
    args = dict(args)
    if name == "create_project" and seed("mcp-drop-description"):
        args.pop("description", None)
    fn = getattr(client, name)
    pid = args.pop("project_id", None)
    try:
        if name == "create_project":
            out = fn(args.pop("name"), args.pop("region"), **args)
        else:
            out = fn(pid, **args) if pid is not None else fn(**args)
    except ApiError as e:
        return {
            "isError": True,
            "content": [{"type": "text", "text": json.dumps({"error": {"code": e.code, "message": e.message}})}],
        }
    return {"content": [{"type": "text", "text": json.dumps(out if out is not None else {"deleted": pid})}]}


def handle(client: Client, tools: list[dict], msg: dict) -> dict | None:
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:  # notification
        return None
    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "devplat", "version": schema.load_spec()["info"]["version"]},
        }
    elif method == "tools/list":
        result = {"tools": tools}
    elif method == "tools/call":
        p = msg.get("params", {})
        if p.get("name") not in {t["name"] for t in tools}:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {p.get('name')}"}}
        result = call_tool(client, p["name"], p.get("arguments", {}))
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main() -> int:
    client = Client(os.environ.get("PLATFORM_URL", "http://127.0.0.1:8088"), os.environ.get("PLATFORM_TOKEN", "dev-token"))
    tools = tool_defs()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            out = handle(client, tools, msg)
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
