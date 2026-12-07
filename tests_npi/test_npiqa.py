"""Tests for NPI launch readiness: DFT review, structural coverage, build-data triage, CAPA verification, readiness."""

from __future__ import annotations

import json

import pytest

from npiqa.analysis import cpk, fisher_greater, summarize, triage, verify_actions
from npiqa.board import load_board
from npiqa.builds import GROUND_TRUTH, generate
from npiqa.cli import main
from npiqa.coverage import METHODS, best_strategy, coverage, crossover_volume, detects, evaluate_plan
from npiqa.dft import apply_fixes, jtag_chain, review
from npiqa.readiness import assess, load_criteria, to_html, to_markdown


@pytest.fixture(scope="module")
def cfg():
    return load_criteria()[0]


@pytest.fixture(scope="module")
def rev_a():
    return load_board()


@pytest.fixture(scope="module")
def rev_b(rev_a):
    return apply_fixes(rev_a, review(rev_a))


@pytest.fixture(scope="module")
def data():
    return generate()


# --- schematic / DFT review -----------------------------------------------------------------------------------------

def test_jtag_chain_is_traced_through_every_scan_device(rev_a):
    assert jtag_chain(rev_a) == (["U1", "U2"], True)


def test_broken_jtag_chain_is_a_high_finding(rev_a):
    b = rev_a.copy()
    b.comp("U2").jtag["tdo"] = "NC"
    f = {x.rule: x for x in review(b)}
    assert f["DFT-03"].severity == "high"


def test_review_finds_each_planted_dft_issue(rev_a):
    f = {x.rule: x for x in review(rev_a)}
    assert f["DFT-01"].items == ["V1V8"] and f["DFT-01"].severity == "high"
    assert f["DFT-04"].items == ["U2"] and len(f["DFT-04"].data["nets_lost"]) == 8
    assert f["DFT-05"].items == ["JTAG_TRST_N"]
    assert f["DFT-06"].items == ["D2"]


def test_waived_nets_are_not_reported_as_gaps(rev_a):
    gaps = next(x for x in review(rev_a) if x.rule == "DFT-02").items
    assert not set(gaps) & rev_a.waived("DFT-02")


def test_fixed_revision_has_no_findings_and_records_its_changes(rev_b):
    assert review(rev_b) == [] and rev_b.revision == "B" and len(rev_b.changes) == 4


# --- structural coverage and strategy ---------------------------------------------------------------------------------

def test_detection_follows_physical_access(rev_a, rev_b):
    assert not detects(rev_a, "ICT", ("C4", "correct", None))       # V1V8 has no test point on rev A
    assert detects(rev_b, "ICT", ("C4", "correct", None))
    assert not detects(rev_a, "AOI", ("U1", "joint", 0))             # BGA joints are hidden from optics
    assert detects(rev_a, "AXI", ("U1", "joint", 0))
    assert not detects(rev_a, "AOI", ("D2", "orientation", None))    # no polarity mark
    assert all(not detects(rev_b, m, ("U1", "live", None)) for m in METHODS if m != "FCT")


def test_bsdl_restores_boundary_scan_interconnect_coverage(rev_a, rev_b):
    pin = rev_a.comp("U1").pins.index("RMII_TXD0")
    assert not detects(rev_a, "BSCAN", ("U1", "joint", pin))
    assert detects(rev_b, "BSCAN", ("U1", "joint", pin))


def test_no_strategy_meets_targets_on_rev_a_but_one_does_on_rev_b(rev_a, rev_b, cfg):
    c = cfg["coverage"]
    assert best_strategy(rev_a, c["annual_volume"], c)["best"] is None
    best = best_strategy(rev_b, c["annual_volume"], c)["best"]
    assert best["methods"] == ("AOI", "ICT", "BSCAN", "FCT") and best["coverage"] >= c["min_overall"]


def test_low_volume_prefers_flying_probe_over_ict(rev_b, cfg):
    assert crossover_volume("ICT", "FPT") == 1899
    assert "FPT" in best_strategy(rev_b, 1000, cfg["coverage"])["best"]["methods"]


def test_plan_evaluation_reports_marginal_value(rev_b):
    rows = {r["method"]: r for r in evaluate_plan(rev_b, ("AOI", "ICT", "BSCAN", "FCT"), 5000)}
    assert all(r["marginal_coverage"] > 0 and r["unique"] > 0 for r in rows.values())
    assert coverage(rev_b, ("AOI", "ICT", "BSCAN", "FCT"))["by_class"]["live"] == 1.0


# --- statistics ------------------------------------------------------------------------------------------------------

def test_fisher_exact_matches_known_values():
    assert fisher_greater(3, 0, 0, 3) == pytest.approx(0.05)
    assert fisher_greater(0, 5, 5, 0) == pytest.approx(1.0)


def test_cpk():
    assert cpk([1.0, 2.0, 3.0], 0.0, 4.0) == pytest.approx(2 / 3, abs=0.01)    # mean 2, sd 1: (4 - 2) / 3
    assert cpk([85.0, 90.0, 80.0], None, 120.0) > 1.33


# --- build data analysis ----------------------------------------------------------------------------------------------

def test_build_data_is_reproducible():
    assert generate()["events"][:50] == generate()["events"][:50]


@pytest.mark.parametrize("phase", ["DVT", "PVT"])
def test_triage_assigns_every_failure_code_to_its_planted_cause(data, cfg, phase):
    rows = triage(data, phase, cfg["analysis"])
    assert rows and all(r["class"] == GROUND_TRUTH[r["code"]] for r in rows)


def test_triage_names_the_specific_cause(data, cfg):
    rows = {r["code"]: r for r in triage(data, "PVT", cfg["analysis"])}
    assert rows["ICT_R7_VALUE"]["cause"] == "Lot R7-2241"
    assert rows["ICT_OPEN_I2C_SDA"]["cause"].startswith("Test hardware F2")
    assert rows["ICT_D2_REVERSED"]["cause"] == "Program rev C"
    assert rows["FCT_V1V8_OUT"]["cpk"] < 1.33


def test_retest_pass_rate_separates_test_system_from_product(data, cfg):
    rows = {r["code"]: r for r in triage(data, "PVT", cfg["analysis"])}
    assert rows["ICT_OPEN_I2C_SDA"]["ntf_rate"] >= 0.6 and rows["ICT_R7_VALUE"]["ntf_rate"] < 0.1


def test_triage_does_not_read_ground_truth(data, cfg, monkeypatch):
    monkeypatch.setattr("npiqa.builds.GROUND_TRUTH", {})
    assert len(triage(data, "PVT", cfg["analysis"])) == 8


def test_corrective_actions_are_verified_on_the_next_build(data, cfg):
    rows = triage(data, "PVT", cfg["analysis"])
    v = verify_actions(data, "PVT", "PVT-2", rows, cfg["analysis"])
    assert len(v) == 5 and all(x["verified"] for x in v)
    assert any("Cpk 0.71 -> " in x["note"] for x in v)


def test_unfixed_build_fails_verification(data, cfg):
    rows = triage(data, "PVT", cfg["analysis"])
    assert not any(x["verified"] for x in verify_actions(data, "PVT", "PVT", rows, cfg["analysis"]))


def test_summary_yield_and_pareto(data):
    s = summarize(data, "PVT")
    assert s["fpy"] < 0.95 and s["pareto"][0]["code"] == "ICT_R7_VALUE" and s["pareto"][-1]["cumulative"] == 1.0
    assert summarize(data, "PVT-2")["fpy"] >= 0.95


# --- readiness and reporting ------------------------------------------------------------------------------------------

def test_pvt_on_rev_a_is_not_ready_for_the_right_reasons():
    r = assess("PVT")
    failed = {k for k, g in r["gates"].items() if not g["pass"]}
    assert not r["ready"]
    assert failed == {"dft_high_open", "coverage_min_class", "first_pass_yield", "ntf_rate", "min_cpk", "actions_verified"}


def test_pvt2_on_rev_b_is_ready():
    r = assess("PVT-2")
    assert r["ready"] and r["board"].endswith("rev B")


def test_failures_are_linked_to_the_schematic_findings_that_predicted_them():
    rows = {x["code"]: x for x in assess("PVT")["triage"]}
    assert rows["BSCAN_CHAIN_FAIL"]["dft_link"] == ["DFT-05"]
    assert rows["ICT_D2_REVERSED"]["dft_link"] == ["DFT-06"]
    assert rows["FCT_ETH_LINK"]["dft_link"] == []                   # random: no claimed link


def test_reports_render_and_escape():
    r = assess("PVT")
    r["triage"][0]["cause"] = "<script>x</script>"
    page = to_html(r)
    assert "NOT READY" in page and "<script>x" not in page
    assert "## Decision gates" in to_markdown(r)


def test_cli_exit_codes_and_reports(tmp_path):
    assert main(["readiness", "--phase", "PVT", "--out", str(tmp_path)]) == 4
    assert main(["readiness", "--phase", "PVT-2", "--out", str(tmp_path)]) == 0
    saved = json.loads((tmp_path / "npi_readiness_PVT-2.json").read_text())
    assert saved["criteria_sha256"] == load_criteria()[1]
    for cmd in (["review"], ["coverage", "--rev", "B"], ["analyze", "--phase", "DVT"]):
        assert main(cmd) == 0
