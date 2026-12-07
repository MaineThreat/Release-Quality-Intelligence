"""Planted defects. PLAT_SEED plants a cross-surface drift the consistency/contract/docs checks must catch;
PLAT_MUTANT plants a server bug used to score how strong a test suite's assertions are (mutation testing).

Seeds and mutants are off unless the variable is set, and the release check refuses to run with either set.
"""

from __future__ import annotations

import os

SEEDS = {
    "cli-default-tier": "CLI sends tier=pro when --tier is omitted (API default is free)",
    "mcp-drop-description": "MCP create_project silently drops description",
    "console-error-copy": "Console shows a generic message instead of the API's error message",
    "api-name-length": "API accepts names up to 64 characters; the spec says 40",
    "cli-table-header": "CLI table header says PLAN instead of TIER (docs drift)",
    "ds-legacy-token": "Console stylesheet uses a design-system v1 token removed in v2",
}

MUTANTS = {
    "create-200": "create returns 200 instead of 201",
    "default-tier-pro": "server defaults tier to pro",
    "dup-names": "duplicate names are accepted",
    "get-404-as-400": "missing project returns 400 invalid_argument",
    "list-empty": "list always returns an empty array",
    "patch-ignores-description": "PATCH silently ignores description",
    "delete-noop": "DELETE returns 204 but keeps the project",
    "no-max-length": "name maxLength not enforced",
    "wrong-error-code": "409 responses carry code invalid_argument",
    "no-created-at": "created_at is the empty string",
}


def seed(name: str) -> bool:
    return name in os.environ.get("PLAT_SEED", "").split(",")


def active_seeds() -> list[str]:
    return [s for s in os.environ.get("PLAT_SEED", "").split(",") if s]
