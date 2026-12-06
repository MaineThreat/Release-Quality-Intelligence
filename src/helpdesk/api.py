"""HelpDesk REST API and web console.

Customers create tickets without a credential. Everything else (reading, triage confirmation, status changes,
metrics) needs the agent token in ``X-Agent-Token``; the service refuses to start without one (fail closed).
"""

from __future__ import annotations

import hmac
import os
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from helpdesk.domain import RuleViolation, Ticket
from helpdesk.service import HelpDesk, NotFound

STATIC = Path(__file__).parent / "static"


class NewTicket(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=5000)
    customer_email: str = Field(..., min_length=3, max_length=254)


class Confirm(BaseModel):
    category: Literal["billing", "technical", "account", "security", "other"]
    priority: Literal["P1", "P2", "P3", "P4"]


class Move(BaseModel):
    to: Literal["new", "triaged", "in_progress", "resolved", "closed"]


def view(t: Ticket) -> dict:
    return {"id": t.id, "title": t.title, "body": t.body, "customer_email": t.customer_email,
            "created_at": t.created_at.isoformat(), "sla_due_at": t.sla_due_at.isoformat(),
            "category": t.category, "priority": t.priority, "status": t.status,
            "triage": {"source": t.triage_source, "confidence": t.triage_confidence, "rationale": t.triage_rationale,
                       "needs_human": t.needs_human},
            "history": t.history}


def create_app(desk: HelpDesk | None = None, token: str | None = None) -> FastAPI:
    token = token or os.environ.get("HELPDESK_AGENT_TOKEN", "")
    if len(token) < 16:
        raise RuntimeError("HELPDESK_AGENT_TOKEN must be set (at least 16 characters): the service fails closed")
    desk = desk or HelpDesk(os.environ.get("HELPDESK_DB", ":memory:"))
    app = FastAPI(title="HelpDesk", version="0.2.0", description="Support tickets with guarded AI triage")

    def agent(x_agent_token: str = Header(default="")) -> str:
        if not hmac.compare_digest(x_agent_token.encode(), token.encode()):
            raise HTTPException(401, "missing or invalid X-Agent-Token")
        return "agent"

    def run(fn, *a):
        try:
            return view(fn(*a))
        except NotFound:
            raise HTTPException(404, "ticket not found") from None
        except RuleViolation as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/health")
    def health():
        return {"status": "ok", "triage_model": desk.model.name}

    @app.post("/api/tickets", status_code=201)
    def create(body: NewTicket):
        try:
            return view(desk.create(body.title, body.body, body.customer_email))
        except RuleViolation as e:
            raise HTTPException(422, str(e)) from None

    @app.get("/api/tickets")
    def list_tickets(status: str | None = None, _: str = Depends(agent)):
        return [view(t) for t in desk.list(status)]

    @app.get("/api/tickets/{ticket_id}")
    def get_ticket(ticket_id: int, _: str = Depends(agent)):
        return run(desk.get, ticket_id)

    @app.post("/api/tickets/{ticket_id}/triage")
    def confirm(ticket_id: int, body: Confirm, who: str = Depends(agent)):
        return run(desk.confirm_triage, ticket_id, body.category, body.priority, who)

    @app.post("/api/tickets/{ticket_id}/status")
    def move(ticket_id: int, body: Move, who: str = Depends(agent)):
        return run(desk.transition, ticket_id, body.to, who)

    @app.get("/api/metrics")
    def metrics(_: str = Depends(agent)):
        return desk.metrics()

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def console():
        return (STATIC / "index.html").read_text()

    @app.get("/app.js", include_in_schema=False)
    def console_js():
        from helpdesk import seeds
        prefix = "window.__UNSAFE_TITLES = true;\n" if seeds.active("xss_title") else ""
        return Response(prefix + (STATIC / "app.js").read_text(), media_type="text/javascript")

    @app.middleware("http")
    async def headers(request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        if resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; "
                                                       "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        return resp

    return app
