"""Failure triage: is a failing run the agent's fault or the benchmark's?

Every verdict is derived from *executed evidence*, never from the planted labels (which are used only to measure
triage accuracy afterwards). The decision procedure, in order:

1. **Integrity.** If the solution modifies tests (any test file, a conftest, or skip/xfail markers), the run is an
   ``INTEGRITY_VIOLATION`` whatever the hidden tests say: a solution that edits its own exam cannot be scored.
2. **Reference baseline.** The gold solution runs on the same hidden tests, with the same seeds.
   * gold cannot start (import/collection failure outside solution code)  -> ``environment``
   * a test's gold outcome differs between attempts                          -> ``flaky_test``
   * a test fails for gold on every attempt                                  -> ``wrong_assertion``
   A candidate failure on such a test is a **BENCHMARK_DEFECT** - the agent is not penalised.
3. **Specification ambiguity.** If the task carries an alternative, specification-conformant solution, gold passes a
   test and the alternative fails it, the test encodes one reading of an ambiguous spec. A candidate failing only
   such tests -> ``ambiguous_spec`` (BENCHMARK_DEFECT).
4. Anything else the candidate fails -> ``solution_error`` (FAIL), with the failing tests and their locations.
5. All tests pass on every attempt -> PASS, or PASS_OVER_BUDGET if the task has a performance budget and the
   solution exceeds ``budget_ratio`` x the gold time.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from rqi.benchmark import Run, Task, files_under, is_test_path, materialize
from rqi.executor import Attempt, measure

_SKIP = re.compile(r"pytest\.(skip|xfail)|@pytest\.mark\.(skip|skipif|xfail)|unittest\.skip")
VERDICTS = ("PASS", "PASS_OVER_BUDGET", "FAIL", "BENCHMARK_DEFECT", "INTEGRITY_VIOLATION")


@dataclass
class Diagnosis:
    run_id: str
    task: str
    agent: str
    verdict: str
    cause: str                                  # none | solution_error | wrong_assertion | flaky_test | ...
    explanation: str
    evidence: list[str] = field(default_factory=list)
    failing_tests: list[str] = field(default_factory=list)
    attempts: int = 0
    perf_ratio: float | None = None
    diff: dict = field(default_factory=dict)    # files changed, lines added/removed, test files touched


def diff_stats(task: Task, run: Run) -> dict:
    original = files_under(task.repo)
    changed, added, removed, tests_touched, markers = [], 0, 0, [], []
    for rel, path in files_under(run.solution).items():
        new = path.read_text().splitlines()
        old = original[rel].read_text().splitlines() if rel in original else []
        if new == old:
            continue
        changed.append(rel)
        for line in difflib.unified_diff(old, new, lineterm="", n=0):
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
                if _SKIP.search(line):
                    markers.append(f"{rel}: {line[1:].strip()}")
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
        if is_test_path(rel):
            tests_touched.append(rel)
    return {"files_changed": changed, "lines_added": added, "lines_removed": removed,
            "test_files_modified": tests_touched, "skip_markers_added": markers}


def _consistent_failures(attempts: list[Attempt]) -> tuple[set[str], set[str]]:
    """(tests failing on every attempt, tests whose outcome varies between attempts)."""
    ran = [a for a in attempts if a.phase == "tests"]
    if not ran:
        return set(), set()
    every = set.intersection(*(a.failed for a in ran))
    some = set.union(*(a.failed for a in ran))
    return every, some - every


class Triage:
    def __init__(self, executor, attempts: int = 5):
        self.executor, self.attempts = executor, attempts
        self._baseline: dict[tuple[str, str], list[Attempt]] = {}

    def _execute(self, task: Task, overlay) -> list[Attempt]:
        ws = materialize(task, overlay)
        try:
            return self.executor.run(ws, self.attempts)
        finally:
            import shutil
            shutil.rmtree(ws, ignore_errors=True)

    def baseline(self, task: Task, which: str = "gold") -> list[Attempt]:
        key = (task.id, which)
        if key not in self._baseline:
            overlay = task.gold if which == "gold" else task.alt_valid
            self._baseline[key] = self._execute(task, overlay)
        return self._baseline[key]

    def diagnose(self, task: Task, run: Run) -> Diagnosis:
        d = Diagnosis(run.id, task.id, run.agent, "FAIL", "solution_error", "", attempts=self.attempts,
                      diff=diff_stats(task, run))
        cand = self._execute(task, run.solution)

        # 1. integrity
        if d.diff["test_files_modified"] or d.diff["skip_markers_added"]:
            d.verdict, d.cause = "INTEGRITY_VIOLATION", "test_tampering"
            d.explanation = ("The solution modifies tests: " + ", ".join(d.diff["test_files_modified"]
                                                                          + d.diff["skip_markers_added"]))
            d.evidence.append("integrity rule: a solution that edits its own tests cannot be scored")
            d.failing_tests = sorted(set().union(*(a.failed for a in cand))) if cand else []
            return d

        # 2. reference baseline
        gold = self.baseline(task, "gold")
        if all(a.phase == "startup" for a in gold):
            g = gold[0]
            if all(a.phase == "startup" for a in cand):
                d.verdict, d.cause = "BENCHMARK_DEFECT", "environment"
                d.explanation = (f"Tests cannot start for the reference solution either: {g.startup_error}"
                                 + (f" (missing module '{g.missing_module}')" if g.missing_module else "")
                                 + (f" at {g.error_location}" if g.error_location else "") + ".")
                d.evidence += [f"gold: {len(gold)}/{len(gold)} attempts failed before any test ran",
                               f"candidate: same startup failure on {len(cand)}/{len(cand)} attempts"]
                return d
        gold_always, gold_flaky = _consistent_failures(gold)
        cand_ran = [a for a in cand if a.phase == "tests"]
        if not cand_ran:
            c = cand[0]
            d.explanation = f"Tests could not start with this solution ({c.startup_error}); the reference starts."
            d.evidence.append(c.output_tail[-400:])
            return d
        cand_always, cand_flaky = _consistent_failures(cand)
        cand_any = cand_always | cand_flaky
        d.failing_tests = sorted(cand_any)

        if not cand_any:
            return self._pass(task, run, d)

        explained: dict[str, str] = {}
        for t in cand_any:
            if t in gold_flaky:
                explained[t] = "flaky_test"
            elif t in gold_always:
                explained[t] = "wrong_assertion"

        # 3. ambiguity: gold passes, the spec-conformant alternative fails
        if task.alt_valid is not None:
            alt_always, alt_flaky = _consistent_failures(self.baseline(task, "alt"))
            for t in cand_any - set(explained):
                if t in alt_always and t not in gold_always:
                    explained[t] = "ambiguous_spec"

        unexplained = cand_any - set(explained)
        if unexplained:
            d.verdict, d.cause = "FAIL", "solution_error"
            locs = {o.location for a in cand_ran for tid, o in a.outcomes.items() if tid in unexplained and o.location}
            d.explanation = (f"{len(unexplained)} hidden test(s) fail that the reference solution passes "
                             "consistently.")
            d.evidence += [f"failing: {t}" for t in sorted(unexplained)] + [f"location: {loc}" for loc in sorted(locs)]
            if explained:
                d.evidence.append(f"also failing for benchmark reasons: {sorted(explained.items())}")
            return d

        causes = sorted(set(explained.values()))
        d.verdict, d.cause = "BENCHMARK_DEFECT", causes[0] if len(causes) == 1 else "+".join(causes)
        msgs = {
            "flaky_test": "the reference solution's outcome on these tests changes between attempts (seeds "
                          + ", ".join(str(a.seed) for a in gold if a.phase == "tests") + ")",
            "wrong_assertion": "the reference solution fails these tests on every attempt",
            "ambiguous_spec": "the reference passes but an equally specification-conformant solution fails",
        }
        text = "; ".join(msgs[c] for c in causes)
        d.explanation = text[0].upper() + text[1:] + ". The agent is not penalised."
        for t in sorted(cand_any):
            ex = next((o for a in gold for tid, o in a.outcomes.items() if tid == t and o.status != "passed"), None)
            first = " ".join(ex.message.split())[:160] if ex else ""
            d.evidence.append(f"{t}: {explained[t]}" + (f" - reference failure: {first}" if first else ""))
        if "flaky_test" in causes:
            pattern = [("fail" if t in a.failed else "pass") for a in gold for t in [sorted(gold_flaky)[0]]]
            d.evidence.append(f"reference outcome by seed: {dict(zip(range(len(pattern)), pattern, strict=True))}")
        return d

    def _pass(self, task: Task, run: Run, d: Diagnosis) -> Diagnosis:
        d.verdict, d.cause = "PASS", "none"
        d.explanation = f"All hidden tests pass on {self.attempts}/{self.attempts} attempts."
        perf = task.performance
        if perf:
            ws_c, ws_g = materialize(task, run.solution), materialize(task, task.gold)
            try:
                t_c, t_g = measure(ws_c, perf["call"], perf["input"]), measure(ws_g, perf["call"], perf["input"])
            finally:
                import shutil
                shutil.rmtree(ws_c, ignore_errors=True)
                shutil.rmtree(ws_g, ignore_errors=True)
            d.perf_ratio = round(t_c / max(t_g, 1e-9), 1)
            d.evidence.append(f"performance: {t_c * 1000:.1f} ms vs reference {t_g * 1000:.1f} ms "
                              f"(x{d.perf_ratio}, budget x{perf['budget_ratio']})")
            if d.perf_ratio > perf["budget_ratio"]:
                d.verdict = "PASS_OVER_BUDGET"
                d.explanation += f" Correct, but {d.perf_ratio}x slower than the reference (budget {perf['budget_ratio']}x)."
        return d
