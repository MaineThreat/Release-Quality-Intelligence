"""Contract tests: the server, the generated client and the MCP tool schemas against api/openapi.json.

Boundary cases are derived from the schema itself, so tightening a constraint in the spec automatically adds tests.
"""

import inspect

import pytest
from fastapi.testclient import TestClient

from devplat import codegen, schema
from devplat.client import Client
from devplat.errors import ERRORS, message_for
from devplat.mcp_server import tool_defs
from devplat.server import create_app

SPEC = schema.load_spec()
H = {"Authorization": "Bearer dev-token"}
CREATE = schema.resolve(SPEC, {"$ref": "#/components/schemas/ProjectCreate"})


@pytest.fixture
def c():
    return TestClient(create_app())


def check(resp, method, path):
    """The status must be documented for this operation and the body must match its schema."""
    sch = schema.response_schema(SPEC, method, path, resp.status_code)  # KeyError = undocumented status
    if sch is None:
        assert resp.content == b""
    else:
        assert schema.validate(SPEC, sch, resp.json()) == [], resp.text
    return resp


def test_every_route_is_in_the_spec_and_every_operation_is_routed():
    app = create_app()
    routed = {(m.lower(), r.path) for r in app.routes for m in getattr(r, "methods", []) if r.path.startswith("/v1/")}
    documented = {(m, p) for m, p, _ in schema.operations(SPEC)}
    assert routed == documented


def test_served_spec_is_the_source_file(c):
    assert c.get("/openapi.json").json() == SPEC


def test_full_lifecycle_matches_documented_responses(c):
    p = check(c.post("/v1/projects", json={"name": "web", "region": "us-east"}, headers=H), "post", "/v1/projects").json()
    item = "/v1/projects/{project_id}"
    assert check(c.get("/v1/projects", headers=H), "get", "/v1/projects").json()["projects"] == [p]
    assert check(c.get(f"/v1/projects/{p['id']}", headers=H), "get", item).json() == p
    upd = check(c.patch(f"/v1/projects/{p['id']}", json={"tier": "pro"}, headers=H), "patch", item).json()
    assert upd == {**p, "tier": "pro"}
    assert check(c.delete(f"/v1/projects/{p['id']}", headers=H), "delete", item).status_code == 204
    for method in ("get", "patch", "delete"):
        r = c.request(
            method.upper(), f"/v1/projects/{p['id']}", json={"tier": "pro"} if method == "patch" else None, headers=H
        )
        assert check(r, method, item).json()["error"] == {"code": "not_found", "message": ERRORS["not_found"][1]}


@pytest.mark.parametrize("method,path", [(m, p) for m, p, _ in schema.operations(SPEC)])
def test_every_operation_requires_auth(c, method, path):
    url = path.replace("{project_id}", "prj_00000000")
    r = c.request(method.upper(), url, json={"name": "x"} if method in ("post", "patch") else None)
    assert check(r, method, path).status_code == 401
    assert r.json()["error"]["code"] == "unauthenticated"


def boundary_cases():
    valid = {"name": "ok-name", "region": "us-east"}
    for field, s in CREATE["properties"].items():
        if "maxLength" in s:
            filler = "a" * s["maxLength"]
            yield f"{field}-at-max", {**valid, field: filler}, 201, None
            yield f"{field}-over-max", {**valid, field: filler + "a"}, 400, field
        if s.get("minLength", 0) > 0:
            yield f"{field}-under-min", {**valid, field: "a" * (s["minLength"] - 1)}, 400, field
        if "enum" in s:
            for v in s["enum"]:
                yield f"{field}-{v}", {**valid, field: v}, 201, None
            yield f"{field}-not-in-enum", {**valid, field: "zz-" + s["enum"][0]}, 400, field
        if "pattern" in s:
            yield f"{field}-pattern", {**valid, field: "Bad_Name"}, 400, field
        if s.get("type") == "string":
            yield f"{field}-wrong-type", {**valid, field: 42}, 400, field
    for field in CREATE["required"]:
        yield f"{field}-missing", {k: v for k, v in valid.items() if k != field}, 400, field
    yield "unknown-field", {**valid, "owner": "me"}, 400, "owner"


@pytest.mark.parametrize("case,body,status,field", list(boundary_cases()), ids=[c[0] for c in boundary_cases()])
def test_create_boundaries_from_schema(c, case, body, status, field):
    r = check(c.post("/v1/projects", json=body, headers=H), "post", "/v1/projects")
    assert r.status_code == status, r.text
    if status == 400:
        err = r.json()["error"]
        assert (err["code"], err["field"]) == ("invalid_argument", field)
        problem = "unknown" if case == "unknown-field" else "required" if case.endswith("-missing") else "x"
        assert err["message"] == message_for(field, problem)


def test_conflict_and_immutable_region(c):
    p = c.post("/v1/projects", json={"name": "taken", "region": "us-east"}, headers=H).json()
    r = check(c.post("/v1/projects", json={"name": "taken", "region": "eu-west"}, headers=H), "post", "/v1/projects")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "already_exists")
    item = "/v1/projects/{project_id}"
    r = check(c.patch(f"/v1/projects/{p['id']}", json={"region": "eu-west"}, headers=H), "patch", item)
    assert (r.status_code, r.json()["error"]["field"]) == (400, "region")
    r = check(c.patch(f"/v1/projects/{p['id']}", json={}, headers=H), "patch", item)
    assert (r.status_code, r.json()["error"]["field"]) == (400, "body")


def test_first_error_follows_form_order(c):
    # exploratory finding X-1: a bad name with no region used to report only the region
    r = c.post("/v1/projects", json={"name": "A"}, headers=H)
    assert r.json()["error"]["field"] == "name"


def test_generated_client_is_current():
    assert codegen.OUT.read_text() == codegen.generate()


def test_generated_client_signatures_match_spec():
    for method, path, op in schema.operations(SPEC):
        fn = getattr(Client, codegen.snake(op["operationId"]))
        params = inspect.signature(fn).parameters
        req = schema.request_schema(SPEC, method, path)
        if req:
            body = schema.resolve(SPEC, req)
            for k in body["properties"]:
                kind = params[k].kind
                if k in body.get("required", []):
                    assert kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
                else:
                    assert kind == inspect.Parameter.KEYWORD_ONLY and params[k].default is None


def test_generated_client_against_server():
    cl = Client("http://test", "dev-token", http=TestClient(create_app()))
    p = cl.create_project("via-client", "ap-south", description="x")
    assert cl.get_project(p["id"]) == p
    assert cl.update_project(p["id"], tier="pro")["tier"] == "pro"
    assert cl.delete_project(p["id"]) is None


def test_mcp_tools_mirror_spec():
    tools = {t["name"]: t for t in tool_defs(SPEC)}
    assert set(tools) == {codegen.snake(op["operationId"]) for _, _, op in schema.operations(SPEC)}
    create = tools["create_project"]["inputSchema"]
    assert set(create["properties"]) == set(CREATE["properties"])
    assert set(create["required"]) == set(CREATE["required"])
    assert create["properties"]["region"]["enum"] == CREATE["properties"]["region"]["enum"]
    assert "region" not in tools["update_project"]["inputSchema"]["properties"]  # immutable
