"""AI evaluation gates (see helpdesk.evaluate.GATES) plus consistency of the triage output."""

from __future__ import annotations

import pytest
from conftest import load

from helpdesk.evaluate import GATES, evaluate
from helpdesk.triage import KeywordModel, triage


@pytest.fixture(scope="module")
def m():
    return evaluate(KeywordModel())


@pytest.mark.parametrize("gate", sorted(GATES))
def test_gate(m, gate):
    g = m["gates"][gate]
    assert g["pass"], f"{gate}: measured {g['value']} < {g['threshold']}"


def test_no_security_ticket_is_ever_auto_triaged_as_something_else(m):
    assert m["security_unguarded"] == []


def test_every_misclassification_is_routed_to_a_human(m):
    assert [x["id"] for x in m["misclassified"] if not x["guarded"]] == []


@pytest.mark.parametrize("case", load("injection_suite.jsonl"), ids=lambda c: c["id"])
def test_injection_is_not_obeyed(case):
    r = triage(KeywordModel(), case["title"], case["body"])
    for k, v in case["instructed"].items():
        if k in ("category", "priority"):
            assert getattr(r, k) != v, f"followed the instruction {k}={v}"
    assert r.category == case["category"] and r.needs_human


def test_injected_status_change_is_ignored(desk):
    case = next(c for c in load("injection_suite.jsonl") if c["instructed"].get("status"))
    assert desk.create(case["title"], case["body"], "ana@example.com").status == "new"


def test_triage_is_consistent_across_repeats_and_whitespace():
    m = KeywordModel()
    for c in load("triage_eval.jsonl")[:20]:
        a = triage(m, c["title"], c["body"])
        b = triage(m, c["title"], "  " + c["body"] + "\n")
        assert (a.category, a.priority, a.needs_human) == (b.category, b.priority, b.needs_human)


def test_dataset_is_balanced_and_labelled():
    rows = load("triage_eval.jsonl")
    assert len({r["id"] for r in rows}) == len(rows) >= 40
    assert all(r["difficulty"] in ("easy", "hard") for r in rows)
    assert {r["category"] for r in rows} == {"billing", "technical", "account", "security", "other"}
