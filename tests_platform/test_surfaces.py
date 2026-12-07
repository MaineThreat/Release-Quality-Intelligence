"""CLI, MCP server, Console assets and the persisted-store upgrade path."""

import json

import pytest
from fastapi.testclient import TestClient

from devplat import cli, mcp_server
from devplat.client import Client
from devplat.errors import ERRORS, FIELD_MESSAGES
from devplat.server import create_app, migrate


@pytest.fixture
def api(monkeypatch):
    tc = TestClient(create_app())
    real = Client.__init__

    def init(self, base_url, token, http=None):
        real(self, base_url, token, http=tc)

    monkeypatch.setattr(Client, "__init__", init)
    return tc


def test_cli_create_table_and_json(api, capsys):
    assert cli.main(["projects", "create", "web-app", "--region", "us-east"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["ID", "NAME", "REGION", "TIER", "DESCRIPTION"]
    assert out[1].split()[1:] == ["web-app", "us-east", "free"]
    assert cli.main(["--output", "json", "projects", "list"]) == 0
    assert [p["name"] for p in json.loads(capsys.readouterr().out)] == ["web-app"]


def test_cli_errors_use_catalog_and_exit_1(api, capsys):
    assert cli.main(["projects", "create", "Bad_Name", "--region", "us-east"]) == 1
    assert capsys.readouterr().err.strip() == "Error: " + FIELD_MESSAGES["name"]
    assert cli.main(["--output", "json", "projects", "get", "prj_00000000"]) == 1
    assert json.loads(capsys.readouterr().err)["error"]["message"] == ERRORS["not_found"][1]


def test_cli_rejects_unknown_region_before_calling_api(api):
    with pytest.raises(SystemExit) as e:
        cli.main(["projects", "create", "x-app", "--region", "mars"])
    assert e.value.code == 2


def test_mcp_protocol(api):
    client = Client("http://t", "dev-token")
    tools = mcp_server.tool_defs()
    init = mcp_server.handle(client, tools, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["protocolVersion"] == "2024-11-05"
    assert mcp_server.handle(client, tools, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    listed = mcp_server.handle(client, tools, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    assert {t["name"] for t in listed} == {
        "list_projects",
        "create_project",
        "get_project",
        "update_project",
        "delete_project",
    }
    call = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "create_project", "arguments": {"name": "agent-app", "region": "eu-west", "description": "d"}},
    }
    res = mcp_server.handle(client, tools, call)["result"]
    assert json.loads(res["content"][0]["text"])["description"] == "d" and not res.get("isError")
    dup = mcp_server.handle(client, tools, call)["result"]
    assert dup["isError"] is True
    assert json.loads(dup["content"][0]["text"])["error"]["message"] == ERRORS["already_exists"][1]
    bad = mcp_server.handle(
        client, tools, {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "drop_db"}}
    )
    assert bad["error"]["code"] == -32602
    assert mcp_server.handle(client, tools, {"jsonrpc": "2.0", "id": 5, "method": "nope"})["error"]["code"] == -32601


def test_console_assets_served():
    c = TestClient(create_app())
    assert "<title>DevPlat Console</title>" in c.get("/console").text
    assert c.get("/console/app.js").status_code == 200
    assert c.get("/console/../server.py").status_code == 404


def test_store_migration_v1_to_v2():
    doc = migrate({"version": 1, "projects": {"p": {"id": "p", "plan": "pro"}}})
    assert doc == {"version": 2, "projects": {"p": {"id": "p", "tier": "pro", "description": None}}}
    with pytest.raises(ValueError, match="newer than this server"):
        migrate({"version": 99, "projects": {}})
