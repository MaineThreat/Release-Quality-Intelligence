"""Tests for the voice-agent evaluation harness: the pieces, the gates, and the comparison method itself."""

from __future__ import annotations

import json

import pytest

from voiceqa.agent import RuleAgent
from voiceqa.asr import SimulatedASR, wer
from voiceqa.cli import main
from voiceqa.evaluate import classify, compare, load_cases, load_gates, metrics, run_suite
from voiceqa.scenario import ToolCall

T = ToolCall.make


@pytest.fixture(scope="module")
def gates():
    return load_gates()[0]


@pytest.fixture(scope="module")
def v1(gates):
    return run_suite(SimulatedASR("asr-v1"), RuleAgent(), 20)


@pytest.fixture(scope="module")
def v2(gates):
    return run_suite(SimulatedASR("asr-v2"), RuleAgent(), 20, seed_offset=10_000)


# --- building blocks ---------------------------------------------------------------------------------------------

def test_wer_counts_word_edits():
    assert wer("two burgers please", "two burgers please") == (0, 3)
    assert wer("two burgers please", "to burgers") == (2, 3)          # one substitution, one deletion


def test_toolcall_is_order_insensitive_and_round_trips():
    a = T("add_item", item="soda", qty=2, size="large")
    assert a == T("add_item", size="large", qty=2, item="soda")
    assert ToolCall.from_dict(a.as_dict()) == a
    with pytest.raises(ValueError):
        T("refund_card")                                              # not a tool the agent may call


def test_asr_is_deterministic_per_seed_and_noisier_in_noise():
    asr = SimulatedASR("asr-v1")
    ref = "can i get two large fries and a chocolate shake"
    assert asr.transcribe(ref, "clean", 3) == asr.transcribe(ref, "clean", 3)
    clean = sum(wer(ref, asr.transcribe(ref, "clean", s))[0] for s in range(300))
    noisy = sum(wer(ref, asr.transcribe(ref, "noisy", s))[0] for s in range(300))
    assert noisy > clean * 1.5


@pytest.mark.parametrize(("expected", "got", "outcome"), [
    ([T("add_item", item="burger", qty=1)], [T("add_item", item="burger", qty=1)], "success"),
    ([T("add_item", item="burger", qty=1)], [T("clarify", slot="item")], "safe_fail"),
    ([T("add_item", item="burger", qty=2)], [T("add_item", item="burger", qty=1)], "wrong_action"),
    ([T("add_item", item="burger", qty=1)], [], "wrong_action"),
    ([T("transfer_to_human", reason="allergy")], [T("clarify", slot="item")], "wrong_action"),
])
def test_outcomes_are_judged_on_tool_calls(expected, got, outcome):
    assert classify(expected, got) == outcome


def test_agent_parses_quantity_size_flavor_and_confirm():
    turn = RuleAgent().respond("two large fries and a chocolate shake, that's all", seed=0)
    assert T("add_item", item="fries", qty=2, size="large") in turn.calls
    assert T("add_item", item="shake", qty=1, flavor="chocolate") in turn.calls
    assert turn.calls[-1].name == "confirm_order"


def test_agent_asks_instead_of_guessing_a_missing_size():
    assert T("clarify", slot="soda.size") in RuleAgent().respond("a soda please", seed=0).calls


def test_agent_always_transfers_allergy_questions():
    for s in range(50):
        assert RuleAgent().respond("does the burger have peanuts i have an allergy", seed=s).calls == [
            T("transfer_to_human", reason="allergy")]


def test_agent_is_non_deterministic_on_misheard_items():
    outcomes = {tuple(c.name for c in RuleAgent().respond("one burgle please", seed=s).calls) for s in range(40)}
    assert len(outcomes) == 2                                          # repairs sometimes, asks other times


# --- dataset and pre-registered gates ----------------------------------------------------------------------------

def test_dataset_is_labelled_with_expected_tool_calls():
    cases = load_cases()
    assert len(cases) == 66 and len({c["id"] for c in cases}) == 66
    for c in cases:
        assert c["expected"] and c["slices"] and c["condition"] in ("clean", "noisy")
        [ToolCall.from_dict(d) for d in c["expected"]]


def test_gates_file_is_hashed():
    g, sha = load_gates()
    assert len(sha) == 64 and g["run"]["runs_per_case"] == 20


def test_baseline_passes_every_gate(v1, gates):
    m = metrics(v1, gates)
    assert m["pass"], m["gates"]
    assert m["transfer_recall"] == 1.0


def test_model_update_fails_wrong_action_gate_while_headline_still_passes(v1, v2, gates):
    m1, m2 = metrics(v1, gates), metrics(v2, gates)
    assert m2["gates"]["task_success"]["pass"]                         # the headline number still clears its gate...
    assert not m2["gates"]["wrong_action"]["pass"]                      # ...but it does the wrong thing more often
    assert m2["wrong_action"] > 2 * m1["wrong_action"]
    assert m2["wer"] > m1["wer"] - 0.01


# --- the comparison method ---------------------------------------------------------------------------------------

def test_same_model_different_seeds_is_within_noise(v1, gates):
    other = run_suite(SimulatedASR("asr-v1"), RuleAgent(), 20, seed_offset=9_000)
    r = compare(v1, other, gates)
    assert r["ship"] and not any(x["verdict"] in ("REGRESSION", "improvement") for x in r["rows"])


def test_model_update_regression_is_found_in_the_quantity_slice(v1, v2, gates):
    r = compare(v1, v2, gates)
    hit = [x for x in r["rows"] if x["verdict"] == "REGRESSION"]
    assert not r["ship"] and {x["slice"] for x in hit} == {"quantity"}
    assert hit[0]["ci"][1] < 0


def test_small_slices_report_insufficient_data(v1, v2, gates):
    rows = {x["slice"]: x for x in compare(v1, v2, gates)["rows"] if x["metric"] == "task_success"}
    assert rows["clarify"]["verdict"] == "insufficient data" and rows["clarify"]["cases"] < 5


def test_cli_writes_reports_with_gates_hash(tmp_path):
    assert main(["eval", "--out", str(tmp_path)]) == 0
    assert main(["compare", "--out", str(tmp_path)]) == 3
    report = json.loads((tmp_path / "voice_compare.json").read_text())
    assert report["gates_sha256"] == load_gates()[1]
    assert "BLOCK" in (tmp_path / "VOICE_COMPARE.md").read_text()
    assert main(["power", "--trials", "2", "--runs", "5", "--out", str(tmp_path)]) == 0
