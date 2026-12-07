"""DevPlat API server. Spec-first: request bodies are validated against api/openapi.json, the spec file itself is
served at /openapi.json, and contract tests check every response against it.

create_app(mutant=...) plants one server bug from seeds.MUTANTS (for mutation scoring); PLAT_SEED=api-name-length
plants spec drift. The store can persist to a JSON file (DEVPLAT_STORE) whose schema is versioned; v1 files (which
used `plan` instead of `tier`) are migrated on load - the upgrade path exploratory testing covers.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from devplat import schema
from devplat.errors import ERRORS, first_problem, message_for
from devplat.seeds import seed

STORE_VERSION = 2
CONSOLE = Path(__file__).parent / "console"


def migrate(doc: dict) -> dict:
    """Upgrade a persisted store document to STORE_VERSION. v1 -> v2 renamed `plan` to `tier`."""
    version = doc.get("version", 1)
    if version > STORE_VERSION:
        raise ValueError(f"store version {version} is newer than this server ({STORE_VERSION}); upgrade the server")
    projects = doc.get("projects", {})
    if version == 1:
        for p in projects.values():
            p["tier"] = p.pop("plan", "free")
            p.setdefault("description", None)
    return {"version": STORE_VERSION, "projects": projects}


class Store:
    def __init__(self, path: str | None = None):
        self.path = Path(path) if path else None
        self.lock = threading.Lock()
        self.projects: dict[str, dict] = {}
        if self.path and self.path.exists():
            self.projects = migrate(json.loads(self.path.read_text()))["projects"]

    def save(self) -> None:
        if self.path:
            self.path.write_text(json.dumps({"version": STORE_VERSION, "projects": self.projects}, indent=1))


def _err(code: str, detail: str = "", field: str | None = None) -> JSONResponse:
    status, msg = ERRORS[code]
    body = {"code": code, "message": msg.format(detail=detail)}
    if field:
        body["field"] = field
    return JSONResponse({"error": body}, status_code=status)


def create_app(mutant: str | None = None, store_path: str | None = None) -> FastAPI:
    mutant = mutant or os.environ.get("PLAT_MUTANT") or None
    spec = schema.load_spec()
    if seed("api-name-length"):
        for s in ("Project", "ProjectCreate", "ProjectUpdate"):
            spec["components"]["schemas"][s]["properties"]["name"]["maxLength"] = 64
    if mutant == "no-max-length":
        for s in ("ProjectCreate", "ProjectUpdate"):
            spec["components"]["schemas"][s]["properties"]["name"]["maxLength"] = 10**6
    token = os.environ.get("PLATFORM_TOKEN", "dev-token")
    store = Store(store_path or os.environ.get("DEVPLAT_STORE"))
    app = FastAPI(title="DevPlat", openapi_url=None, docs_url=None, redoc_url=None)
    app.state.store = store

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if request.url.path.startswith("/v1/"):
            if request.headers.get("authorization", "") != f"Bearer {token}":
                return _err("unauthenticated")
        return await call_next(request)

    async def body_for(request: Request, method: str, path: str):
        try:
            data = await request.json()
        except ValueError:
            return None, _err("invalid_argument", message_for("body", "type"), "body")
        if method == "patch" and isinstance(data, dict) and "region" in data:
            return None, _err("invalid_argument", message_for("region", "immutable"), "region")
        problems = schema.validate(spec, schema.request_schema(spec, method, path), data)
        if problems:
            field, problem = first_problem([(f or "body", p) for f, p in problems])
            return None, _err("invalid_argument", message_for(field, problem), field)
        return data, None

    def name_taken(name: str, except_id: str | None = None) -> bool:
        if mutant == "dup-names":
            return False
        return any(p["name"] == name and pid != except_id for pid, p in store.projects.items())

    def conflict() -> JSONResponse:
        if mutant == "wrong-error-code":
            return JSONResponse({"error": {"code": "invalid_argument", "message": ERRORS["already_exists"][1]}}, 409)
        return _err("already_exists")

    def missing() -> JSONResponse:
        if mutant == "get-404-as-400":
            return _err("invalid_argument", "Project ID is not valid.", "project_id")
        return _err("not_found")

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/openapi.json")
    def openapi():
        return spec

    @app.get("/v1/projects")
    def list_projects():
        items = [] if mutant == "list-empty" else list(reversed(list(store.projects.values())))
        return {"projects": items}

    @app.post("/v1/projects", status_code=201)
    async def create_project(request: Request):
        data, err = await body_for(request, "post", "/v1/projects")
        if err:
            return err
        with store.lock:
            if name_taken(data["name"]):
                return conflict()
            pid = "prj_" + secrets.token_hex(4)
            now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            proj = {
                "id": pid,
                "name": data["name"],
                "region": data["region"],
                "tier": data.get("tier", "pro" if mutant == "default-tier-pro" else "free"),
                "description": data.get("description"),
                "created_at": "" if mutant == "no-created-at" else now,
            }
            store.projects[pid] = proj
            store.save()
        return JSONResponse(proj, status_code=200 if mutant == "create-200" else 201)

    @app.get("/v1/projects/{project_id}")
    def get_project(project_id: str):
        proj = store.projects.get(project_id)
        return proj if proj else missing()

    @app.patch("/v1/projects/{project_id}")
    async def update_project(project_id: str, request: Request):
        if project_id not in store.projects:
            return missing()
        data, err = await body_for(request, "patch", "/v1/projects/{project_id}")
        if err:
            return err
        with store.lock:
            if "name" in data and name_taken(data["name"], project_id):
                return conflict()
            if mutant == "patch-ignores-description":
                data.pop("description", None)
            store.projects[project_id].update(data)
            store.save()
        return store.projects[project_id]

    @app.delete("/v1/projects/{project_id}", status_code=204)
    def delete_project(project_id: str):
        if project_id not in store.projects:
            return missing()
        if mutant != "delete-noop":
            with store.lock:
                del store.projects[project_id]
                store.save()
        return Response(status_code=204)

    @app.get("/console")
    def console():
        return FileResponse(CONSOLE / "index.html")

    @app.get("/console/{name}")
    def console_asset(name: str):
        if name not in ("app.js", "styles.css"):
            return Response(status_code=404)
        if name == "styles.css" and seed("ds-legacy-token"):
            css = (CONSOLE / name).read_text().replace("var(--ds-color-action)", "var(--brand-primary)")
            return Response(css, media_type="text/css")
        if name == "app.js" and seed("console-error-copy"):
            js = (CONSOLE / name).read_text().replace("SHOW_API_MESSAGE = true", "SHOW_API_MESSAGE = false")
            return Response(js, media_type="text/javascript")
        return FileResponse(CONSOLE / name)

    return app


def main(argv=None) -> int:
    import argparse

    import uvicorn

    ap = argparse.ArgumentParser(prog="devplat-server")
    ap.add_argument("--port", type=int, default=8088)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    uvicorn.run(create_app(), host=a.host, port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
