"""The QA harnesses themselves: they must catch what they claim to catch, and stay quiet on a correct build."""

import datetime as dt

import pytest

from devplat import consistency, explore, flake, schema, specdiff, testgen, triage
from devplat.errors import all_messages

# --- cross-surface consistency ---------------------------------------------------------------------------------------


@pytest.mark.slow
def test_consistency_clean_build_has_no_drift():
    rep = consistency.run()
    assert rep["findings"] == [] and rep["comparisons"] == rep["steps"] * 4


@pytest.mark.slow
@pytest.mark.parametrize(
    "seed,surface,field", [("cli-default-tier", "cli", "tier"), ("mcp-drop-description", "mcp", "description")]
)
def test_consistency_catches_surface_drift(seed, surface, field):
    drift = [f for f in consistency.run(env={"PLAT_SEED": seed})["findings"] if f["type"] == "drift"]
    assert drift and {f["surface"] for f in drift} == {surface} and all(field in f["fields"] for f in drift)


@pytest.mark.slow
def test_consistency_catches_spec_violation_on_every_surface():
    f = consistency.run(env={"PLAT_SEED": "api-name-length"})["findings"]
    assert {x["surface"] for x in f if x["type"] == "mismatch"} == {"api", "client", "cli", "mcp"}


def test_parity_all_surfaces():
    assert consistency.parity() == []


def test_parity_detects_missing_terraform_attribute(monkeypatch, tmp_path):
    (tmp_path / "x.go").write_text('Name types.String `tfsdk:"name"`')
    monkeypatch.setattr(consistency, "TF_SRC", tmp_path)
    assert "Terraform provider has no region attribute" in consistency.parity()


# --- breaking-change management --------------------------------------------------------------------------------------

BASE = schema.load_spec(schema.BASELINE_PATH)


def kinds(name):
    p = specdiff.load_proposal(name)
    return {(c["kind"], c["where"], c["breaking"]) for c in specdiff.diff(BASE, p["spec"])}, specdiff.gate(
        BASE, p["spec"], p["changelog"]
    )


def test_compatible_addition_passes():
    ch, (ok, _) = kinds("add-labels")
    assert ok and all(not b for *_, b in ch)


def test_undeclared_breaking_change_blocked():
    ch, (ok, probs) = kinds("shorten-names")
    assert ("constraint-tightened", "ProjectCreate.name", True) in ch
    assert ("enum-narrowed", "ProjectCreate.region", True) in ch
    assert not ok and any("major version" in p for p in probs)


def test_declared_rename_passes_and_ripples_to_terraform_upgrader():
    ch, (ok, _) = kinds("rename-tier")
    assert ok and ("field-removed", "Project.tier", True) in ch
    rows = specdiff.ripple(specdiff.diff(BASE, specdiff.load_proposal("rename-tier")["spec"]))
    tf = [a for r in rows if r["where"] == "ProjectCreate.tier" for a in r["actions"] if a.startswith("Terraform")]
    assert "state upgrader" in tf[0]


def test_relaxing_request_nullability_is_compatible():
    ch, (ok, _) = kinds("clear-description")
    assert ok and ch == {("nullability-relaxed", "ProjectUpdate.description", False)}


def test_response_enum_widening_is_breaking_but_request_widening_is_not():
    new = schema.load_spec()
    new["components"]["schemas"]["Project"]["properties"]["tier"]["enum"].append("team")
    new["components"]["schemas"]["ProjectCreate"]["properties"]["tier"]["enum"].append("team")
    got = {(c["where"], c["breaking"]) for c in specdiff.diff(BASE, new) if c["kind"] == "enum-widened"}
    assert got == {("Project.tier", True), ("ProjectCreate.tier", False)}


def test_current_spec_has_no_undeclared_break():
    assert specdiff.gate(BASE, schema.load_spec())[0]


# --- AI-first testing ------------------------------------------------------------------------------------------------


def test_reviewer_flags_weak_patterns():
    src = """
def test_a(c):
    assert c.get().status_code < 300
def test_b(c):
    r = c.get()
    assert r.json() is not None
def test_c(c):
    try:
        assert c.get().json()["x"] == 1
    except Exception:
        pass
def test_d(c):
    assert c.get().json()["x"] == 1
def test_e(c):
    x = 1
    assert x == x
"""
    rv = {r["test"]: r for r in testgen.review(src)}
    assert [n for n, r in rv.items() if r["weak"]] == ["test_a", "test_b", "test_c", "test_e"]


@pytest.mark.slow
def test_draft_is_green_but_weak_and_reviewed_kills_every_mutant(tmp_path):
    draft, reviewed = testgen.generate("draft"), testgen.generate("reviewed")
    d, r = testgen.mutation_score(draft, tmp_path), testgen.mutation_score(reviewed, tmp_path)
    assert d["baseline_failures"] == [] and r["baseline_failures"] == []  # both green on the correct build
    assert d["score"] <= 0.2 and r["score"] == 1.0
    assert sum(x["weak"] for x in testgen.review(draft)) >= 9
    assert sum(x["weak"] for x in testgen.review(reviewed)) == 0


def test_every_ticket_has_a_test():
    import yaml

    names = {r["test"] for r in testgen.review(testgen.generate("reviewed"))}
    for t in yaml.safe_load(testgen.TICKETS.read_text()):
        assert "test_" + t["id"].lower().replace("-", "_") in names


def test_committed_generated_suite_is_current():
    from devplat.qa import GENERATED

    assert GENERATED.read_text() == testgen.generate("reviewed")


# --- flakes, quarantine and triage -----------------------------------------------------------------------------------


def test_triage_baseline_on_labelled_set():
    e = triage.evaluate(triage.RuleClassifier(), triage.load_labeled())
    assert e["n"] == 36 and e["accuracy"] >= 0.85 and e["missed_real_bugs"] <= 1


def test_triage_is_pluggable():
    class AlwaysReal:
        name = "always-real"

        def predict(self, r):
            return "real_bug", "-"

    e = triage.evaluate(AlwaysReal(), triage.load_labeled())
    assert e["per_label"]["real_bug"]["recall"] == 1.0 and e["accuracy"] < 0.5


def test_quarantine_rules(tmp_path):
    q = tmp_path / "q.toml"
    q.write_text(
        '[[test]]\nid="a"\nowner="o"\nticket="T-1"\nexpires=2027-01-05\n[[test]]\nid="b"\nowner="o"\nexpires=2027-01-05\n'
    )
    entries, probs = flake.load_quarantine(q, today=dt.date(2026, 12, 20))
    assert set(entries) == {"a"} and probs == ["quarantine entry b is missing ticket"]
    _, probs = flake.load_quarantine(q, today=dt.date(2027, 2, 1))
    assert any("expired" in p for p in probs)


def matrix(**tests):
    return {k: [{"passed": p, "message": m, "text": t} for p in seq] for k, (seq, m, t) in tests.items()}


def test_verdict_policy():
    ok = ([True, True], "", "")
    flaky = ([False, True], "AssertionError: not ready", "tests/x.py:3: AssertionError")
    real = ([False, False], "AssertionError: assert 'pro' == 'free'", "tests/x.py:9: AssertionError")
    env = ([False, False], "ConnectionRefusedError: [Errno 111] Connection refused", "tests/x.py:5: ConnectionRefusedError")
    assert flake.verdict(matrix(a=ok, b=flaky), {"b": {}}, [])["status"] == "GREEN"
    assert flake.verdict(matrix(a=ok, b=flaky), {}, [])["exit"] == 2  # unowned flake
    assert flake.verdict(matrix(a=env), {}, [])["status"] == "INFRA"
    assert flake.verdict(matrix(a=real, b=env), {}, [])["status"] == "RED"


@pytest.mark.slow
def test_flake_runner_triages_every_planted_failure(tmp_path):
    import ast
    from pathlib import Path

    demo_src = (Path(flake.ROOT) / "tests_flaky_demo" / "test_demo.py").read_text()
    planted = next(
        ast.literal_eval(n.value)
        for n in ast.parse(demo_src).body
        if isinstance(n, ast.Assign) and n.targets[0].id == "PLANTED"
    )
    m = flake.run_matrix(
        "tests_flaky_demo", 6, tmp_path, env={"DEMO_BUILD": "rc", "PYTHONPATH": str(Path(flake.ROOT) / "src")}
    )
    v = flake.verdict(m, {}, [])
    got = {r["test"].split("::")[1]: r["status"] for r in v["rows"] if r["status"] != "stable"}
    assert got == planted and v["status"] == "RED"


# --- exploratory-derived checks --------------------------------------------------------------------------------------


def test_error_copy_clean_and_lint_catches_bad_copy():
    assert explore.copy_lint(all_messages()) == []
    bad = explore.copy_lint(["something went wrong", "Invalid enum value for tier: None.", "Run `plat login` first."])
    assert len(bad) >= 5


def test_design_tokens_clean_and_legacy_caught():
    assert explore.token_check() == []
    assert explore.token_check(":root{--ds-a:#fff} a{color:var(--brand-primary);background:var(--ds-b);border:#123456}") == [
        "uses removed v1 token --brand-primary; migrate to --ds-color-action",
        "uses undefined token --ds-b",
        "hard-coded colour #123456 outside the token block",
    ]


@pytest.mark.slow
def test_docs_examples_run_and_drift_is_caught():
    assert explore.docs_check() == []
    assert explore.docs_check(env={"PLAT_SEED": "cli-table-header"})


def test_upgrade_path():
    assert explore.upgrade_check() == []
