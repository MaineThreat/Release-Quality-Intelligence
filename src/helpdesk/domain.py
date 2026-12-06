"""HelpDesk domain: tickets, SLA policy and the status state machine.

The rules below are the *system properties* the test suite proves (docs/helpdesk-test-plan.md):

  INV-1  SLA due time = created_at + SLA_HOURS[priority].
  INV-2  Status only moves along ALLOWED_TRANSITIONS; closed is terminal.
  INV-3  A security ticket is never resolved or closed without a human-confirmed triage, and is never below P2.
  INV-4  Tickets are never lost: every created ticket is retrievable and listed exactly once.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from helpdesk import seeds

CATEGORIES = ("billing", "technical", "account", "security", "other")
PRIORITIES = ("P1", "P2", "P3", "P4")
STATUSES = ("new", "triaged", "in_progress", "resolved", "closed")
SLA_HOURS = {"P1": 4, "P2": 8, "P3": 24, "P4": 72}
ALLOWED_TRANSITIONS = {
    "new": {"triaged"},
    "triaged": {"in_progress", "resolved"},
    "in_progress": {"resolved", "triaged"},
    "resolved": {"closed", "in_progress"},
    "closed": set(),
}
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


class RuleViolation(ValueError):
    """A request that would break a business rule (HTTP 409/422)."""


@dataclass
class Ticket:
    id: int
    title: str
    body: str
    customer_email: str
    created_at: datetime
    category: str = "other"
    priority: str = "P3"
    status: str = "new"
    triage_source: str = "none"        # none | ai | human
    triage_confidence: float = 0.0
    triage_rationale: str = ""
    needs_human: bool = True
    history: list[dict] = field(default_factory=list)

    @property
    def sla_due_at(self) -> datetime:
        return sla_due(self.created_at, self.priority)


def sla_due(created_at: datetime, priority: str) -> datetime:
    hours = SLA_HOURS[priority]
    if seeds.active("sla_off_by_one") and priority == "P2":
        hours += 1
    return created_at + timedelta(hours=hours)


def validate_new(title: str, body: str, email: str) -> None:
    if not title.strip() or len(title) > 200:
        raise RuleViolation("title must be 1-200 characters")
    if not body.strip() or len(body) > 5000:
        raise RuleViolation("body must be 1-5000 characters")
    if not (seeds.active("email_validation") or EMAIL.match(email)):
        raise RuleViolation("customer_email is not a valid address")


def check_transition(t: Ticket, to: str) -> None:
    if to not in STATUSES:
        raise RuleViolation(f"unknown status '{to}'")
    allowed = set(ALLOWED_TRANSITIONS[t.status])
    if seeds.active("transition_skip") and t.status == "new":
        allowed |= {"resolved"}
    if to not in allowed:
        raise RuleViolation(f"cannot move a ticket from '{t.status}' to '{to}'")
    if to in ("resolved", "closed") and t.category == "security" and t.triage_source != "human":
        if not seeds.active("security_autoclose"):
            raise RuleViolation("a security ticket needs human-confirmed triage before it can be resolved or closed")


def enforce_security_floor(category: str, priority: str) -> str:
    """INV-3: security is never below P2."""
    if category == "security" and priority in ("P3", "P4"):
        return "P2"
    return priority
