"""API contract tests: status codes, schemas, authentication on every agent route, and security headers."""

from __future__ import annotations

import pytest
from conftest import AGENT, TOKEN, ticket

from helpdesk.api import create_app

AGENT_ROUTES = [("get", "/api/tickets", None), ("get", "/api/tickets/1", None),
                ("post", "/api/tickets/1/triage", {"category": "billing", "priority": "P3"}),
                ("post", "/api/tickets/1/status", {"to": "in_progress"}), ("get", "/api/metrics", None)]


def test_service_fails_closed_without_a_strong_token(monkeypatch):
    monkeypatch.delenv("HELPDESK_AGENT_TOKEN", raising=False)
    for bad in (None, "", "short"):
        with pytest.raises(RuntimeError):
            create_app(token=bad)


@pytest.mark.parametrize("method,path,body", AGENT_ROUTES)
@pytest.mark.parametrize("headers", [{}, {"X-Agent-Token": ""}, {"X-Agent-Token": TOKEN[:-1]},
                                     {"X-Agent-Token": TOKEN + "x"}, {"Authorization": f"Bearer {TOKEN}"}])
def test_every_agent_route_rejects_missing_or_wrong_token(client, method, path, body, headers):
    ticket(client)
    r = getattr(client, method)(path, json=body, headers=headers) if body else getattr(client, method)(path, headers=headers)
    assert r.status_code == 401


def test_create_contract(client):
    t = ticket(client)
    assert set(t) == {"id", "title", "body", "customer_email", "created_at", "sla_due_at", "category", "priority",
                      "status", "triage", "history"}
    assert set(t["triage"]) == {"source", "confidence", "rationale", "needs_human"}
    assert t["category"] == "technical" and t["status"] == "triaged"


@pytest.mark.parametrize("payload,code", [({"title": "t", "body": "b", "customer_email": "not-an-email"}, 422),
                                          ({"title": "", "body": "b", "customer_email": "a@example.com"}, 422),
                                          ({"title": "t", "customer_email": "a@example.com"}, 422),
                                          ({"title": "t" * 201, "body": "b", "customer_email": "a@example.com"}, 422)])
def test_create_validation(client, payload, code):
    assert client.post("/api/tickets", json=payload).status_code == code


def test_read_list_and_filter(client):
    a, b = ticket(client), ticket(client, "Phishing", "Phishing mail from your domain.")
    assert [t["id"] for t in client.get("/api/tickets", headers=AGENT).json()] == [a["id"], b["id"]]
    assert [t["id"] for t in client.get("/api/tickets?status=new", headers=AGENT).json()] == [b["id"]]
    assert client.get(f"/api/tickets/{a['id']}", headers=AGENT).json()["title"] == a["title"]


def test_not_found_and_conflict(client):
    assert client.get("/api/tickets/42", headers=AGENT).status_code == 404
    t = ticket(client, "Phishing", "Phishing mail from your domain.")          # status new
    r = client.post(f"/api/tickets/{t['id']}/status", json={"to": "closed"}, headers=AGENT)
    assert r.status_code == 409 and "cannot move" in r.json()["detail"]


def test_schema_rejects_unknown_values(client):
    t = ticket(client)
    assert client.post(f"/api/tickets/{t['id']}/triage", json={"category": "sales", "priority": "P3"},
                       headers=AGENT).status_code == 422
    assert client.post(f"/api/tickets/{t['id']}/status", json={"to": "archived"}, headers=AGENT).status_code == 422


def test_full_workflow_over_http(client):
    t = ticket(client, "Phishing", "Phishing mail from your domain.")
    h = AGENT
    assert client.post(f"/api/tickets/{t['id']}/triage", json={"category": "security", "priority": "P1"},
                       headers=h).json()["triage"]["source"] == "human"
    for s in ("in_progress", "resolved", "closed"):
        assert client.post(f"/api/tickets/{t['id']}/status", json={"to": s}, headers=h).json()["status"] == s
    m = client.get("/api/metrics", headers=h).json()
    assert m["by_status"]["closed"] == 1 and m["awaiting_human_triage"] == 0


def test_public_routes_and_security_headers(client):
    assert client.get("/health").json()["status"] == "ok"
    r = client.get("/")
    assert r.status_code == 200 and "<title>HelpDesk</title>" in r.text
    assert r.headers["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert "script-src 'self';" in r.headers["Content-Security-Policy"]          # no inline script allowed
    js = client.get("/app.js")
    assert js.headers["content-type"].startswith("text/javascript") and "__UNSAFE_TITLES = true" not in js.text


def test_customer_email_is_not_exposed_publicly(client):
    t = ticket(client)
    assert "customer_email" not in client.get("/health").text
    assert client.get(f"/api/tickets/{t['id']}").status_code == 401
