"""Helpers imported by generated test suites."""

from __future__ import annotations

from devplat import schema
from devplat.errors import ERRORS

AUTH = {"Authorization": "Bearer dev-token"}
SPEC = schema.load_spec()


def schema_errors(value, name: str) -> list:
    return schema.validate(SPEC, {"$ref": f"#/components/schemas/{name}"}, value)


def catalog(code: str) -> str:
    return ERRORS[code][1]
