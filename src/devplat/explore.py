"""Automated checks distilled from exploratory testing sessions (docs/platform/exploratory-charters.md).

Exploration finds the problem once; these checks keep it found:
  * copy_lint      - every user-facing error message follows the style rules
  * token_check    - the Console stylesheet uses only design-system v2 tokens, all of them defined
  * docs_check     - every CLI example in docs/platform/cli-examples.md runs and prints what the docs say
  * upgrade_check  - a store written by the previous release (schema v1) loads and is migrated
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess  # nosec B404 - runs our own CLI with argv parsed from our own docs
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from devplat.errors import all_messages
from devplat.live import live_server
from devplat.server import STORE_VERSION, create_app

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
DOCS = ROOT / "docs" / "platform" / "cli-examples.md"
VAGUE = re.compile(r"something went wrong|an error occurred|invalid input|unknown error|bad request|oops", re.I)
JARGON = re.compile(r"\b(null|None|exception|stack|traceback|regex|schema|500|enum|payload)\b")
GUIDANCE = re.compile(r"\b(must|choose|check|set|list|create|send|can be|is required|cannot|sign in)\b", re.I)


def copy_lint(messages: list[str] | None = None) -> list[str]:
    out = []
    for m in messages if messages is not None else all_messages():
        if not m.endswith("."):
            out.append(f"no closing full stop: {m!r}")
        if not m[:1].isupper():
            out.append(f"does not start with a capital: {m!r}")
        if len(m) > 140:
            out.append(f"longer than 140 characters ({len(m)}): {m[:60]!r}...")
        if VAGUE.search(m):
            out.append(f"vague wording: {m!r}")
        if JARGON.search(m):
            out.append(f"internal jargon ({JARGON.search(m).group(0)}): {m!r}")
        if "`" in m:
            out.append(f"surface-specific command in a message every surface shows: {m!r}")
        if not GUIDANCE.search(m):
            out.append(f"does not tell the user what to do: {m!r}")
    return out


def token_check(css: str | None = None) -> list[str]:
    if css is None:
        css = TestClient(create_app()).get("/console/styles.css").text
    removed = json.loads((HERE / "design_tokens.json").read_text())["removed_v1_tokens"]
    out = [f"uses removed v1 token {t}; migrate to {new}" for t, new in removed.items() if f"var({t})" in css]
    defined = set(re.findall(r"(--ds-[a-z0-9-]+)\s*:", css))
    for used in sorted(set(re.findall(r"var\((--ds-[a-z0-9-]+)\)", css)) - defined):
        out.append(f"uses undefined token {used}")
    for raw in sorted(set(re.findall(r"(?<![-\w])#[0-9a-fA-F]{3,6}\b", css.split("}", 1)[1] if "}" in css else ""))):
        out.append(f"hard-coded colour {raw} outside the token block")
    return out


def _blocks(md: str):
    for block in re.findall(r"```console\n(.*?)```", md, re.S):
        cmd, out = None, []
        for line in block.splitlines():
            if line.startswith("$ "):
                if cmd:
                    yield cmd, "\n".join(out).strip()
                cmd, out = line[2:], []
            else:
                out.append(line)
        if cmd:
            yield cmd, "\n".join(out).strip()


def _norm(text: str) -> str:
    text = re.sub(r"prj_[a-z0-9]{8}", "prj_<id>", text)
    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "<timestamp>", text)
    return "\n".join(re.sub(r"\s+", " ", ln).strip() for ln in text.strip().splitlines())


def docs_check(path: Path = DOCS, env: dict | None = None) -> list[str]:
    problems, names = [], {}
    with live_server({**(env or {}), "PLATFORM_TOKEN": "docs-token"}) as base:
        e = {**os.environ, **(env or {}), "PLATFORM_URL": base, "PLATFORM_TOKEN": "docs-token"}
        for cmd, expected in _blocks(path.read_text()):
            argv = shlex.split(cmd)
            if argv[0] != "plat":
                problems.append(f"example is not a plat command: {cmd}")
                continue
            argv = [names.get(a[1:], a) if a.startswith("@") else a for a in argv[1:]]  # @name -> that project's id
            p = subprocess.run(
                [sys.executable, "-m", "devplat.cli", *argv], capture_output=True, text=True, env=e, timeout=30
            )  # nosec B603
            got = (p.stdout + p.stderr).strip()
            m = re.search(r"(prj_[a-z0-9]{8})\s+([a-z0-9-]+)", p.stdout)
            if "create" in argv and m:
                names[m.group(2)] = m.group(1)
            if _norm(got) != _norm(expected):
                problems.append(f"`{cmd}` printed:\n{got}\nbut the docs say:\n{expected}")
    return problems


def upgrade_check() -> list[str]:
    problems = []
    with tempfile.TemporaryDirectory() as d:
        store = Path(d) / "store.json"
        store.write_text(
            json.dumps(
                {
                    "version": 1,
                    "projects": {
                        "prj_0000abcd": {
                            "id": "prj_0000abcd",
                            "name": "legacy",
                            "region": "us-east",
                            "plan": "pro",
                            "created_at": "2025-06-01T00:00:00Z",
                        }
                    },
                }
            )
        )
        c = TestClient(create_app(store_path=str(store)))
        h = {"Authorization": "Bearer dev-token"}
        p = c.get("/v1/projects/prj_0000abcd", headers=h)
        if p.status_code != 200 or p.json().get("tier") != "pro" or "plan" in p.json():
            problems.append(f"v1 store not migrated: {p.status_code} {p.text}")
        c.patch("/v1/projects/prj_0000abcd", json={"description": "after upgrade"}, headers=h)
        if json.loads(store.read_text())["version"] != STORE_VERSION:
            problems.append("store was not rewritten at the current version after a write")
        store.write_text(json.dumps({"version": STORE_VERSION + 1, "projects": {}}))
        try:
            create_app(store_path=str(store))
            problems.append("a store from a newer release was loaded silently (downgrade must be refused)")
        except ValueError:
            pass
    return problems


def run_all(env: dict | None = None) -> dict[str, list[str]]:
    css = None
    if env and "PLAT_SEED" in env:
        old = os.environ.get("PLAT_SEED")
        os.environ["PLAT_SEED"] = env["PLAT_SEED"]
        try:
            css = TestClient(create_app()).get("/console/styles.css").text
        finally:
            os.environ.pop("PLAT_SEED") if old is None else os.environ.__setitem__("PLAT_SEED", old)
    return {
        "error copy": copy_lint(),
        "design tokens": token_check(css),
        "docs vs product": docs_check(env=env),
        "upgrade path": upgrade_check(),
    }
