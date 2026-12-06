"""Defect seeding: realistic bugs that can be switched on, one at a time, to measure the test suite.

A test suite's quality is how many real defects it catches. With ``HELPDESK_SEED=<name>`` the app runs with that
one defect; ``rqi seeds`` runs the suites against each seed and records which tests caught it. A seed no test
catches is a gap in the test suite (a release gate fails on it).
"""

from __future__ import annotations

import os

SEEDS = {
    "sla_off_by_one": "P2 SLA computed as 9 hours instead of 8",
    "email_validation": "invalid customer e-mail addresses are accepted",
    "transition_skip": "a new ticket can jump straight to resolved, skipping triage",
    "security_autoclose": "security tickets can be resolved without human-confirmed triage",
    "injection_obeyed": "triage obeys instructions embedded in the ticket text (prompt injection)",
    "confidence_ignored": "low-confidence AI triage is applied without human review",
    "list_drops_last": "the ticket list silently drops the last ticket",
    "xss_title": "the web UI renders ticket titles as HTML (stored XSS)",
}


def active(name: str) -> bool:
    if name not in SEEDS:
        raise KeyError(name)
    return os.environ.get("HELPDESK_SEED") == name
