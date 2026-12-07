"""Failure triage: real_bug | flaky | environment | test_bug.

`RuleClassifier` is the deterministic baseline. Any object with predict(record) -> (label, reason) can be plugged in
(for example an LLM prompt over the same record); `evaluate()` scores a classifier on a labelled set so a model is
only adopted if it beats the baseline. No model API is available in this repository, so only the baseline is scored.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

LABELS = ["real_bug", "flaky", "environment", "test_bug"]
DATA = Path(__file__).parent / "data" / "failures_labeled.json"

ENV = re.compile(
    r"ConnectionRefused|Connection refused|ConnectError|ConnectTimeout|Name or service not known|"
    r"Temporary failure in name resolution|No space left on device|Address already in use|"
    r"503 Service Unavailable|429 Too Many Requests|rate limit|ECONNRESET|runner lost|"
    r"Read-only file system|could not pull image|certificate verify failed",
    re.I,
)
TEST_CODE_ERR = re.compile(
    r"^(NameError|KeyError|AttributeError|TypeError|ImportError|ModuleNotFoundError|"
    r"IndexError|SyntaxError|fixture '.+' not found)",
    re.M,
)
TIMING = re.compile(r"timed out|timeout|not ready after|race|deadline exceeded", re.I)


class RuleClassifier:
    name = "rules-v1"

    def predict(self, r: dict) -> tuple[str, str]:
        msg = r.get("message", "")
        frame = r.get("failing_frame", "")
        if r.get("passed_on_rerun"):
            return "flaky", "failed, then passed on rerun with no code change"
        if ENV.search(msg):
            return "environment", "infrastructure error signature"
        in_test_code = frame.startswith("tests") or "/tests" in frame or frame.startswith("test_")
        if TEST_CODE_ERR.search(msg) and in_test_code:
            return "test_bug", "programming error raised in test code"
        if TIMING.search(msg) and r.get("fail_rate", 1.0) < 1.0:
            return "flaky", "timing signature and the test does not fail every run"
        return "real_bug", "deterministic assertion/exception in product behaviour"


def evaluate(clf, records: list[dict]) -> dict:
    confusion = {t: Counter() for t in LABELS}
    wrong = []
    for r in records:
        pred, why = clf.predict(r)
        confusion[r["label"]][pred] += 1
        if pred != r["label"]:
            wrong.append({"id": r["id"], "label": r["label"], "predicted": pred, "why": why})
    n = len(records)
    correct = sum(confusion[t][t] for t in LABELS)
    per = {}
    for t in LABELS:
        tp = confusion[t][t]
        fp = sum(confusion[o][t] for o in LABELS if o != t)
        fn = sum(confusion[t].values()) - tp
        per[t] = {"precision": tp / (tp + fp) if tp + fp else 0.0, "recall": tp / (tp + fn) if tp + fn else 0.0}
    # the cost that matters for "red means a real bug": real bugs dismissed as flaky/environment
    missed_real = sum(confusion["real_bug"][o] for o in ("flaky", "environment"))
    return {
        "classifier": clf.name,
        "n": n,
        "accuracy": correct / n,
        "per_label": per,
        "missed_real_bugs": missed_real,
        "confusion": {t: dict(confusion[t]) for t in LABELS},
        "wrong": wrong,
    }


def load_labeled() -> list[dict]:
    return json.loads(DATA.read_text())
