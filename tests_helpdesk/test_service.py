"""Service-level integration tests: persistence, workflow, audit history and metrics against a real SQLite DB."""

from __future__ import annotations

import pytest

from helpdesk.domain import RuleViolation
from helpdesk.service import HelpDesk, NotFound


def test_confident_ticket_is_auto_triaged(desk):
    t = desk.create("Charged twice", "My card was charged twice for the subscription invoice.", "ana@example.com")
    assert (t.status, t.category, t.triage_source, t.needs_human) == ("triaged", "billing", "ai", False)


def test_security_ticket_waits_for_a_human(desk):
    t = desk.create("Phishing", "Phishing emails are being sent from your domain.", "ana@example.com")
    assert t.status == "new" and t.needs_human and t.category == "security"


def test_security_ticket_cannot_be_resolved_on_ai_triage(desk):
    t = desk.create("Suspicious login", "Suspicious login from abroad, account compromised.", "ana@example.com")
    with pytest.raises(RuleViolation):
        desk.transition(t.id, "resolved", "agent")          # new -> resolved is not a transition anyway
    desk.db.execute("UPDATE tickets SET status='triaged' WHERE id=?", (t.id,))  # simulate an AI-only triage state
    with pytest.raises(RuleViolation, match="human"):
        desk.transition(t.id, "resolved", "agent")
    desk.confirm_triage(t.id, "security", "P1", "agent")
    assert desk.transition(t.id, "resolved", "agent").status == "resolved"


def test_confirm_triage_records_human_and_applies_floor(desk):
    t = desk.create("Hmm", "Something odd.", "ana@example.com")
    t = desk.confirm_triage(t.id, "security", "P4", "alice")
    assert (t.status, t.priority, t.triage_source, t.needs_human) == ("triaged", "P2", "human", False)
    assert t.history[-1]["actor"] == "alice" and t.history[-1]["event"] == "triage_confirmed"


def test_closed_ticket_cannot_be_retriaged(desk):
    t = desk.create("Invoice", "Invoice total is wrong, payment receipt attached.", "ana@example.com")
    for s in ("resolved", "closed"):
        desk.transition(t.id, s, "agent")
    with pytest.raises(RuleViolation):
        desk.confirm_triage(t.id, "billing", "P3", "agent")


def test_history_is_an_append_only_audit_trail(desk, clock):
    t = desk.create("Crash", "App crash with error on save.", "ana@example.com")
    clock.advance(minutes=5)
    desk.transition(t.id, "in_progress", "bob")
    t = desk.get(t.id)
    assert [h["event"] for h in t.history] == ["triage", "status"]
    assert t.history[0]["actor"].startswith("model:") and t.history[1]["actor"] == "bob"
    assert t.history[1]["at"] > t.history[0]["at"]


def test_list_returns_every_ticket_once_and_filters(desk):
    ids = [desk.create(f"Crash {i}", "App crash with error.", "ana@example.com").id for i in range(5)]
    assert [t.id for t in desk.list()] == ids
    assert all(t.status == "triaged" for t in desk.list("triaged"))
    assert desk.list("closed") == []


def test_missing_ticket(desk):
    with pytest.raises(NotFound):
        desk.get(999)


def test_metrics_and_sla_breach(desk, clock):
    desk.create("Crash", "App crash with error.", "ana@example.com")
    desk.create("Phishing", "Phishing mail.", "ana@example.com")
    m = desk.metrics()
    assert m["total"] == 2 and m["awaiting_human_triage"] == 1 and m["sla_breached_open"] == 0
    clock.advance(hours=73)
    assert desk.metrics()["sla_breached_open"] == 2


def test_data_survives_a_restart(tmp_path):
    db = str(tmp_path / "hd.sqlite")
    t = HelpDesk(db).create("Crash", "App crash with error.", "ana@example.com")
    assert HelpDesk(db).get(t.id).title == "Crash"
