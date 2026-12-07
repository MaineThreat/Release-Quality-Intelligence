"""The one error-message catalog. The API returns these strings; the CLI, MCP server and Console must show them
unchanged. The exploratory error-copy lint (devplat.explore) checks every entry against the style rules."""

from __future__ import annotations

FIELD_MESSAGES = {
    "name": "Name must be 3-40 characters of lowercase letters, digits and hyphens, starting with a letter.",
    "region": "Region must be one of us-east, eu-west or ap-south.",
    "tier": "Tier must be free or pro.",
    "description": "Description can be at most 200 characters.",
    "body": "Send a JSON object with at least one of name, tier or description.",
}

ERRORS = {
    "unauthenticated": (401, "The API token is missing or not valid. Set PLATFORM_TOKEN, or sign in again in the Console."),
    "not_found": (404, "No project has that ID. List your projects to find the right one."),
    "already_exists": (409, "A project with that name already exists. Choose a different name."),
    "invalid_argument": (400, "{detail}"),  # detail is one of the field messages below
}


def unknown_field(field: str) -> str:
    return f"The field {field} cannot be set. Settable fields are name, region, tier and description."


def immutable_field(field: str) -> str:
    return f"{field.capitalize()} cannot be changed after a project is created. Create a new project instead."


def message_for(field: str, problem: str) -> str:
    if problem == "unknown":
        return unknown_field(field)
    if problem == "immutable":
        return immutable_field(field)
    if problem == "required":
        return f"{field.capitalize()} is required. " + FIELD_MESSAGES.get(field, "")
    return FIELD_MESSAGES.get(field, FIELD_MESSAGES["body"])


FIELD_ORDER = ["body", "name", "region", "tier", "description"]


def first_problem(problems: list[tuple[str, str]]) -> tuple[str, str]:
    """Report problems in form order (name before region), not schema-check order - an exploratory finding: a short
    name with no region used to report only 'Region is required', so users fixed the form in two round trips."""
    return min(problems, key=lambda p: FIELD_ORDER.index(p[0]) if p[0] in FIELD_ORDER else len(FIELD_ORDER))


def all_messages() -> list[str]:
    """Every user-facing string, for the copy lint."""
    out = list(FIELD_MESSAGES.values()) + [m for _, m in ERRORS.values() if "{" not in m]
    out += [unknown_field("labels"), immutable_field("region"), message_for("name", "required")]
    return out
