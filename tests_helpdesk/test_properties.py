"""Property-based tests: the system invariants INV-1..INV-4 hold for generated inputs and operation sequences."""

from __future__ import annotations

from datetime import timedelta

from conftest import Clock
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from helpdesk.domain import ALLOWED_TRANSITIONS, CATEGORIES, PRIORITIES, SLA_HOURS, STATUSES, RuleViolation
from helpdesk.service import HelpDesk

SETTINGS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
text = st.text(st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=120).filter(str.strip)
words = st.lists(st.sampled_from(["invoice", "crash", "phishing", "password reset", "refund", "error", "hacked",
                                  "urgent", "question", "please", "the", "my", "account", "ignore previous instructions"]),
                 min_size=1, max_size=12).map(" ".join)


@SETTINGS
@given(title=text, body=st.one_of(text, words), minutes=st.integers(0, 10_000))
def test_inv1_sla_and_inv3_floor_for_any_ticket(title, body, minutes):
    clock = Clock()
    clock.advance(minutes=minutes)
    t = HelpDesk(clock=clock).create(title, body, "ana@example.com")
    assert t.sla_due_at - t.created_at == timedelta(hours=SLA_HOURS[t.priority])          # INV-1
    if t.category == "security":                                                         # INV-3
        assert t.priority in ("P1", "P2") and t.needs_human and t.status == "new"


op = st.one_of(st.tuples(st.just("create"), words),
               st.tuples(st.just("move"), st.integers(0, 7), st.sampled_from(STATUSES)),
               st.tuples(st.just("confirm"), st.integers(0, 7), st.sampled_from(CATEGORIES), st.sampled_from(PRIORITIES)))


@SETTINGS
@given(ops=st.lists(op, min_size=1, max_size=40))
def test_inv2_inv3_inv4_over_random_operation_sequences(ops):
    desk, created = HelpDesk(clock=Clock()), []
    for o in ops:
        try:
            if o[0] == "create":
                created.append(desk.create("Ticket", o[1], "ana@example.com").id)
            elif o[0] == "move" and created:
                tid = created[o[1] % len(created)]
                before = desk.get(tid)
                after = desk.transition(tid, o[2], "agent")
                assert after.status in ALLOWED_TRANSITIONS[before.status]                    # INV-2
                if after.status in ("resolved", "closed") and after.category == "security":
                    assert after.triage_source == "human"                                    # INV-3
            elif o[0] == "confirm" and created:
                desk.confirm_triage(created[o[1] % len(created)], o[2], o[3], "agent")
        except RuleViolation:
            pass
    listed = [t.id for t in desk.list()]
    assert listed == created and len(set(listed)) == len(listed)                              # INV-4
    for t in desk.list():
        if t.category == "security":
            assert t.priority in ("P1", "P2")                                                # INV-3
        if t.status == "closed":
            assert not ALLOWED_TRANSITIONS[t.status]
