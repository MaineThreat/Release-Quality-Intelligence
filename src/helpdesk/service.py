"""HelpDesk service: SQLite persistence plus the operations the API exposes. Every change is recorded in history."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime

from helpdesk import seeds
from helpdesk.domain import (
    CATEGORIES,
    PRIORITIES,
    RuleViolation,
    Ticket,
    check_transition,
    enforce_security_floor,
    validate_new,
)
from helpdesk.triage import KeywordModel, TriageModel, triage

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT NOT NULL, customer_email TEXT NOT NULL,
  created_at TEXT NOT NULL, category TEXT NOT NULL, priority TEXT NOT NULL, status TEXT NOT NULL,
  triage_source TEXT NOT NULL, triage_confidence REAL NOT NULL, triage_rationale TEXT NOT NULL,
  needs_human INTEGER NOT NULL, history TEXT NOT NULL
);
"""


class NotFound(LookupError):
    pass


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


class HelpDesk:
    def __init__(self, path: str = ":memory:", model: TriageModel | None = None, clock=_now):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.model = model or KeywordModel()
        self.clock = clock
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ persistence
    def _row(self, r: sqlite3.Row) -> Ticket:
        return Ticket(r["id"], r["title"], r["body"], r["customer_email"], datetime.fromisoformat(r["created_at"]),
                      r["category"], r["priority"], r["status"], r["triage_source"], r["triage_confidence"],
                      r["triage_rationale"], bool(r["needs_human"]), json.loads(r["history"]))

    def _save(self, t: Ticket) -> None:
        self.db.execute("UPDATE tickets SET category=?, priority=?, status=?, triage_source=?, triage_confidence=?, "
                        "triage_rationale=?, needs_human=?, history=? WHERE id=?",
                        (t.category, t.priority, t.status, t.triage_source, t.triage_confidence, t.triage_rationale,
                         int(t.needs_human), json.dumps(t.history), t.id))

    def get(self, ticket_id: int) -> Ticket:
        r = self.db.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if r is None:
            raise NotFound(ticket_id)
        return self._row(r)

    def list(self, status: str | None = None) -> list[Ticket]:
        sql, args = "SELECT * FROM tickets", ()
        if status:
            sql, args = sql + " WHERE status=?", (status,)
        rows = [self._row(r) for r in self.db.execute(sql + " ORDER BY id", args)]
        return rows[:-1] if seeds.active("list_drops_last") and rows else rows

    # ------------------------------------------------------------------ operations
    def create(self, title: str, body: str, customer_email: str) -> Ticket:
        validate_new(title, body, customer_email)
        res = triage(self.model, title, body)
        created = self.clock()
        status, source = ("new", "ai") if res.needs_human else ("triaged", "ai")
        event = {"at": created.isoformat(), "actor": f"model:{self.model.name}", "event": "triage",
                 "category": res.category, "priority": res.priority, "confidence": res.confidence,
                 "needs_human": res.needs_human, "flags": res.flags}
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO tickets (title, body, customer_email, created_at, category, priority, status, triage_source,"
                " triage_confidence, triage_rationale, needs_human, history) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (title, body, customer_email, created.isoformat(), res.category, res.priority, status, source,
                 res.confidence, res.rationale, int(res.needs_human), json.dumps([event])))
            return self.get(cur.lastrowid)

    def confirm_triage(self, ticket_id: int, category: str, priority: str, actor: str) -> Ticket:
        if category not in CATEGORIES or priority not in PRIORITIES:
            raise RuleViolation("unknown category or priority")
        with self._lock:
            t = self.get(ticket_id)
            if t.status == "closed":
                raise RuleViolation("a closed ticket cannot be re-triaged")
            t.category, t.priority = category, enforce_security_floor(category, priority)
            t.triage_source, t.needs_human = "human", False
            if t.status == "new":
                t.status = "triaged"
            t.history.append({"at": self.clock().isoformat(), "actor": actor, "event": "triage_confirmed",
                              "category": t.category, "priority": t.priority})
            self._save(t)
            return t

    def transition(self, ticket_id: int, to: str, actor: str) -> Ticket:
        with self._lock:
            t = self.get(ticket_id)
            check_transition(t, to)
            t.history.append({"at": self.clock().isoformat(), "actor": actor, "event": "status",
                              "from": t.status, "to": to})
            t.status = to
            self._save(t)
            return t

    def metrics(self) -> dict:
        tickets = self.list()
        now = self.clock()
        open_ = [t for t in tickets if t.status not in ("resolved", "closed")]
        return {"total": len(tickets),
                "by_status": {s: sum(t.status == s for t in tickets) for s in ("new", "triaged", "in_progress",
                                                                              "resolved", "closed")},
                "by_category": {c: sum(t.category == c for t in tickets) for c in CATEGORIES},
                "awaiting_human_triage": sum(t.needs_human for t in open_),
                "sla_breached_open": sum(t.sla_due_at < now for t in open_)}
