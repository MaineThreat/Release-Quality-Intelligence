"""A small JSON-Schema (OpenAPI 3.0 subset) validator and spec loader.

Written here rather than imported so the contract rules are explicit and testable: every surface (server, contract
tests, MCP tool schemas, test generator) reads the same spec file through these functions.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

SPEC_PATH = Path(__file__).parent / "api" / "openapi.json"
BASELINE_PATH = Path(__file__).parent / "api" / "openapi.v1.0.0.json"


@cache
def _load(path: str) -> dict:
    return json.loads(Path(path).read_text())


def load_spec(path: Path | str = SPEC_PATH) -> dict:
    return json.loads(json.dumps(_load(str(path))))  # deep copy so callers can't mutate the cache


def resolve(spec: dict, schema: dict) -> dict:
    while "$ref" in schema:
        node = spec
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        schema = node
    return schema


def operations(spec: dict):
    """Yield (method, path, operation) for every operation in the spec."""
    for path, item in spec["paths"].items():
        for method, op in item.items():
            if method in ("get", "post", "put", "patch", "delete"):
                yield method, path, op


def validate(spec: dict, schema: dict, value, where: str = "") -> list[tuple[str, str]]:
    """Return a list of (field, problem) pairs; empty means valid. `field` is a dotted path."""
    schema = resolve(spec, schema)
    errs: list[tuple[str, str]] = []
    if value is None:
        if schema.get("nullable"):
            return errs
        return [(where, "required")]
    t = schema.get("type")
    if t == "object":
        if not isinstance(value, dict):
            return [(where, "type")]
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                errs.append((f"{where}.{k}".lstrip("."), "required"))
        if len(value) < schema.get("minProperties", 0):
            errs.append((where, "empty"))
        for k, v in value.items():
            sub = f"{where}.{k}".lstrip(".")
            if k in props:
                errs += validate(spec, props[k], v, sub)
            elif schema.get("additionalProperties") is False:
                errs.append((sub, "unknown"))
        return errs
    if t == "array":
        if not isinstance(value, list):
            return [(where, "type")]
        for i, v in enumerate(value):
            errs += validate(spec, schema.get("items", {}), v, f"{where}[{i}]")
        return errs
    if t == "string":
        if not isinstance(value, str):
            return [(where, "type")]
        if "enum" in schema and value not in schema["enum"]:
            return [(where, "enum")]
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 10**9):
            return [(where, "length")]
        if "pattern" in schema and not re.search(schema["pattern"], value):
            return [(where, "pattern")]
        if schema.get("format") == "date-time" and not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
            return [(where, "format")]
        return errs
    if t == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
        return [(where, "type")]
    return errs


def response_schema(spec: dict, method: str, path: str, status: int) -> dict | None:
    resp = spec["paths"][path][method]["responses"].get(str(status))
    if resp is None:
        raise KeyError(f"{method.upper()} {path} has no documented {status} response")
    content = resp.get("content")
    return content["application/json"]["schema"] if content else None


def request_schema(spec: dict, method: str, path: str) -> dict | None:
    body = spec["paths"][path][method].get("requestBody")
    return body["content"]["application/json"]["schema"] if body else None
