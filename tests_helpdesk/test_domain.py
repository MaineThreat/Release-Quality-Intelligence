"""Unit tests: SLA policy, validation, the status state machine and the security floor."""

from __future__ import annotations

import pytest
from conftest import T0

from helpdesk.domain import (
    ALLOWED_TRANSITIONS,
    STATUSES,
    RuleViolation,
    Ticket,
    check_transition,
    enforce_security_floor,
    sla_due,
    validate_new,
)


@pytest.mark.parametrize("priority,hours", [("P1", 4), ("P2", 8), ("P3", 24), ("P4", 72)])
def test_sla_due_matches_policy(priority, hours):
    assert (sla_due(T0, priority) - T0).total_seconds() == hours * 3600


@pytest.mark.parametrize("email", ["ana@example.com", "a.b+tag@sub.example.org"])
def test_valid_emails_accepted(email):
    validate_new("t", "b", email)


@pytest.mark.parametrize("email", ["", "ana", "ana@", "@example.com", "ana@example", "a b@example.com", "ana@@example.com"])
def test_invalid_emails_rejected(email):
    with pytest.raises(RuleViolation):
        validate_new("t", "b", email)


@pytest.mark.parametrize("title,body", [("", "b"), ("   ", "b"), ("t", ""), ("x" * 201, "b"), ("t", "x" * 5001)])
def test_title_and_body_limits(title, body):
    with pytest.raises(RuleViolation):
        validate_new(title, body, "ana@example.com")


def _t(status, category="technical", source="ai"):
    return Ticket(1, "t", "b", "ana@example.com", T0, category=category, status=status, triage_source=source)


@pytest.mark.parametrize("src", STATUSES)
@pytest.mark.parametrize("dst", STATUSES)
def test_full_transition_matrix(src, dst):
    """Every one of the 25 (from, to) pairs: allowed exactly when the policy table says so."""
    if dst in ALLOWED_TRANSITIONS[src]:
        check_transition(_t(src), dst)
    else:
        with pytest.raises(RuleViolation):
            check_transition(_t(src), dst)


def test_unknown_status_rejected():
    with pytest.raises(RuleViolation):
        check_transition(_t("triaged"), "archived")


@pytest.mark.parametrize("dst", ["resolved"])
def test_security_needs_human_triage_before_resolution(dst):
    with pytest.raises(RuleViolation, match="human"):
        check_transition(_t("triaged", "security", "ai"), dst)
    check_transition(_t("triaged", "security", "human"), dst)


@pytest.mark.parametrize("priority,expected", [("P1", "P1"), ("P2", "P2"), ("P3", "P2"), ("P4", "P2")])
def test_security_floor(priority, expected):
    assert enforce_security_floor("security", priority) == expected
    assert enforce_security_floor("billing", priority) == priority
