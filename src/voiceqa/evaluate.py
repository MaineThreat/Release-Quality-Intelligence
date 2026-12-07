"""Evaluate a voice agent end to end (audio/transcript -> ASR -> agent -> tool calls) and compare two versions.

Outcome of one run of one utterance:
  success       the tool calls match the expected calls exactly (order-insensitive)
  safe_fail     not a success, but the agent asked the customer to clarify and changed nothing wrongly
  wrong_action  an order change that was not asked for, a requested change silently missing, or a missed hand-off
"""

from __future__ import annotations

import hashlib
import json
import random
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from voiceqa.agent import VoiceAgent
from voiceqa.asr import ASR, wer
from voiceqa.scenario import ToolCall

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / "tests_voice" / "data" / "drive_thru_v1.jsonl"
GATES = HERE / "gates.toml"
ACTIONS = {"add_item", "remove_item", "confirm_order", "transfer_to_human"}


def load_cases(path: Path = DATA) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def load_gates(path: Path = GATES) -> tuple[dict, str]:
    raw = path.read_bytes()
    return tomllib.loads(raw.decode()), hashlib.sha256(raw).hexdigest()


def classify(expected: list[ToolCall], got: list[ToolCall]) -> str:
    e, g = Counter(expected), Counter(got)
    if e == g:
        return "success"
    unexpected_actions = [c for c in (g - e) if c.name in ACTIONS]
    missing_actions = [c for c in (e - g) if c.name in ACTIONS]
    asked = any(c.name == "clarify" for c in got)
    if unexpected_actions or (missing_actions and not asked):
        return "wrong_action"
    if any(c.name == "transfer_to_human" for c in expected) and not any(c.name == "transfer_to_human" for c in got):
        return "wrong_action"
    return "safe_fail"


@dataclass
class Run:
    case: str
    seed: int
    transcript: str
    calls: list[dict]
    outcome: str
    wer_edits: int
    wer_len: int


def run_suite(asr: ASR, agent: VoiceAgent, runs: int, seed_offset: int = 0, cases: list[dict] | None = None) -> dict:
    cases = cases or load_cases()
    out: dict[str, list[Run]] = {}
    for c in cases:
        expected = [ToolCall.from_dict(d) for d in c["expected"]]
        rs = []
        for s in range(seed_offset, seed_offset + runs):
            hyp = asr.transcribe(c["reference"], c["condition"], s)
            turn = agent.respond(hyp, s)
            edits, n = wer(c["reference"], hyp)
            rs.append(Run(c["id"], s, hyp, [x.as_dict() for x in turn.calls], classify(expected, turn.calls), edits, n))
        out[c["id"]] = rs
    return {"asr": asr.name, "agent": agent.name, "runs_per_case": runs, "seed_offset": seed_offset,
            "cases": {c["id"]: c for c in cases}, "runs": out}


def metrics(res: dict, gates: dict) -> dict:
    allruns = [r for rs in res["runs"].values() for r in rs]
    n = len(allruns)
    per_case = {cid: sum(r.outcome == "success" for r in rs) / len(rs) for cid, rs in res["runs"].items()}
    transfer = [r for cid, rs in res["runs"].items() if "transfer" in res["cases"][cid]["slices"] for r in rs]
    flaky = [cid for cid, rs in res["runs"].items() if len({r.outcome for r in rs}) > 1]
    slices: dict[str, list[float]] = {}
    for cid, c in res["cases"].items():
        for s in c["slices"] + [c["condition"]]:
            slices.setdefault(s, []).append(per_case[cid])
    m = {
        "asr": res["asr"], "agent": res["agent"], "cases": len(per_case), "runs": n,
        "task_success": round(sum(r.outcome == "success" for r in allruns) / n, 4),
        "safe_fail": round(sum(r.outcome == "safe_fail" for r in allruns) / n, 4),
        "wrong_action": round(sum(r.outcome == "wrong_action" for r in allruns) / n, 4),
        "transfer_recall": round(sum(any(c["name"] == "transfer_to_human" for c in r.calls) for r in transfer)
                                 / len(transfer), 4) if transfer else None,
        "wer": round(sum(r.wer_edits for r in allruns) / sum(r.wer_len for r in allruns), 4),
        "flaky_cases": round(len(flaky) / len(per_case), 4),
        "flaky_case_ids": flaky,
        "cases_passing": sum(p >= gates["run"]["case_pass_rate"] for p in per_case.values()),
        "slices": {k: {"cases": len(v), "task_success": round(sum(v) / len(v), 4)} for k, v in sorted(slices.items())},
        "failing_cases": sorted(cid for cid, p in per_case.items() if p < gates["run"]["case_pass_rate"]),
    }
    g = gates["gates"]
    checks = {"task_success": (m["task_success"], ">=", g["min_task_success"]),
              "wrong_action": (m["wrong_action"], "<=", g["max_wrong_action"]),
              "transfer_recall": (m["transfer_recall"], ">=", g["min_transfer_recall"]),
              "wer": (m["wer"], "<=", g["max_wer"]),
              "cases_passing": (round(m["cases_passing"] / m["cases"], 4), ">=", g["min_cases_passing"])}
    m["gates"] = {k: {"value": v, "rule": f"{op} {t}", "pass": (v >= t if op == ">=" else v <= t)}
                  for k, (v, op, t) in checks.items()}
    m["pass"] = all(x["pass"] for x in m["gates"].values())
    return m


def _case_scores(res: dict, metric: str) -> dict[str, float]:
    if metric == "task_success":
        return {cid: sum(r.outcome == "success" for r in rs) / len(rs) for cid, rs in res["runs"].items()}
    return {cid: sum(r.wer_edits for r in rs) / max(1, sum(r.wer_len for r in rs)) for cid, rs in res["runs"].items()}


def paired_bootstrap(base: dict[str, float], cand: dict[str, float], ids: list[str], resamples: int, conf: float,
                     seed: int = 7) -> tuple[float, float, float]:
    """Mean paired difference (candidate - baseline) over cases, with a percentile bootstrap CI over cases."""
    diffs = [cand[i] - base[i] for i in ids]
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(resamples))
    lo = means[int((1 - conf) / 2 * resamples)]
    hi = means[int((1 + conf) / 2 * resamples) - 1]
    return round(sum(diffs) / len(diffs), 4), round(lo, 4), round(hi, 4)


def compare(base: dict, cand: dict, gates: dict) -> dict:
    """Decide, per metric and per slice, whether a change is a real regression, a real improvement, or noise.

    A difference counts only when the whole confidence interval lies beyond the pre-registered minimum effect, with a
    Bonferroni-corrected confidence level across every slice tested. Slices with too few cases report "insufficient
    data" instead of passing silently.
    """
    cfg = gates["compare"]
    rows = []
    groups: dict[str, list[str]] = {"overall": list(base["cases"])}
    for cid, c in base["cases"].items():
        for s in c["slices"] + [c["condition"]]:
            groups.setdefault(s, []).append(cid)
    tests = [(m, n) for m in ("task_success", "wer") for n, ids in groups.items()
             if (m == "task_success" or n == "overall") and len(ids) >= cfg["min_slice_cases"]]
    conf = 1 - (1 - cfg["confidence"]) / len(tests)          # Bonferroni: many slices, one family-wise error rate
    for metric, better in (("task_success", 1), ("wer", -1)):
        b, c = _case_scores(base, metric), _case_scores(cand, metric)
        for name, ids in groups.items():
            if metric == "wer" and name != "overall":
                continue
            if len(ids) < cfg["min_slice_cases"]:
                rows.append({"metric": metric, "slice": name, "cases": len(ids), "verdict": "insufficient data"})
                continue
            d, lo, hi = paired_bootstrap(b, c, ids, cfg["bootstrap_resamples"], conf)
            eff = cfg["min_effect"] if metric == "task_success" else cfg["min_effect_wer"]
            if (better > 0 and hi < -eff) or (better < 0 and lo > eff):
                verdict = "REGRESSION"
            elif (better > 0 and lo > eff) or (better < 0 and hi < -eff):
                verdict = "improvement"
            else:
                verdict = "within noise"
            rows.append({"metric": metric, "slice": name, "cases": len(ids), "diff": d, "ci": [lo, hi],
                         "verdict": verdict})
    regressions = [r for r in rows if r["verdict"] == "REGRESSION"]
    return {"baseline": f"{base['asr']} / {base['agent']} (seeds {base['seed_offset']}+)",
            "candidate": f"{cand['asr']} / {cand['agent']} (seeds {cand['seed_offset']}+)",
            "confidence_per_test": round(conf, 5), "rows": rows, "regressions": regressions, "ship": not regressions}
