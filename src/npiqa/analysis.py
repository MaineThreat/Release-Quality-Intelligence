"""Build test-data analysis: yield, Pareto, process capability, and root-cause triage.

For each failure code the triage asks, in order:
  1. Does it pass on retest most of the time?            -> the TEST SYSTEM is suspect (fixture, program, test design)
  2. Is one factor level significantly over-represented?  (exact one-sided Fisher test, Bonferroni-corrected across every
     level tested, and at least a 2x failure rate)
       component lot -> MATERIAL     placement program or line -> PROCESS     fixture or station -> TEST SYSTEM
  3. A measurement failing its limit with no factor and Cpk < 1.33 -> DESIGN marginality
  4. Otherwise -> RANDOM (no assignable cause; monitor)
The analysis reads only the unit and event records, never the planted ground truth.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict

from npiqa.builds import CRITICAL, SPECS

STATION_EQUIP = {"AOI": "equipment", "ICT": "equipment", "BSCAN": "equipment", "FCT": "equipment"}
ACTIONS = {
    "test_system": ("Test Engineering", "Repair or replace the suspect test hardware, add a preventive-maintenance limit, "
                    "and correct the test design if no single equipment is at fault"),
    "material": ("Supplier Quality", "Quarantine the lot, issue a supplier corrective action request, add incoming "
                 "inspection until the supplier's fix is verified"),
    "process": ("Manufacturing Engineering", "Correct and re-release the program under revision control; add a "
                "first-article check at every program change"),
    "design": ("Hardware Design", "Re-centre the parameter (component values or tolerance) and re-verify Cpk"),
    "random": ("Quality", "No assignable cause; keep monitoring in the yield Pareto"),
}


def fisher_greater(a: int, b: int, c: int, d: int) -> float:
    """One-sided Fisher exact p: P(at least a failures in the level) given the margins. a,b = fail,pass in level."""
    n_level, n_fail, n = a + b, a + c, a + b + c + d
    denom = math.comb(n, n_fail)
    return min(1.0, sum(math.comb(n_level, x) * math.comb(n - n_level, n_fail - x)
                        for x in range(a, min(n_level, n_fail) + 1)) / denom)


def cpk(values: list[float], lo: float | None, hi: float | None) -> float | None:
    if len(values) < 2:
        return None
    m, s = statistics.fmean(values), statistics.stdev(values)
    sides = [(hi - m) / (3 * s)] if hi is not None else []
    sides += [(m - lo) / (3 * s)] if lo is not None else []
    return round(min(sides), 2)


def phase_data(data: dict, phase: str) -> tuple[dict, list[dict]]:
    units = {u["unit"]: u for u in data["units"] if u["phase"] == phase}
    return units, [e for e in data["events"] if e["unit"] in units]


def summarize(data: dict, phase: str) -> dict:
    units, ev = phase_data(data, phase)
    first = [e for e in ev if e["attempt"] == 1]
    fail_units = {e["unit"] for e in first if e["result"] == "fail"}
    ntf = [e for e in ev if e["attempt"] == 2 and e["result"] == "pass"]
    codes = Counter(e["code"] for e in first if e["code"])
    total, cum, pareto = sum(codes.values()), 0, []
    for code, k in codes.most_common():
        cum += k
        pareto.append({"code": code, "count": k, "share": round(k / total, 3), "cumulative": round(cum / total, 3)})
    meas = defaultdict(list)
    for e in first:
        for k, v in e["measurements"].items():
            meas[k].append(v)
    caps = {k: {"n": len(meas[k]), "mean": round(statistics.fmean(meas[k]), 4), "cpk": cpk(meas[k], *SPECS[k]),
                "spec": SPECS[k]} for k in CRITICAL if meas[k]}
    by_station = {}
    for st in ("AOI", "ICT", "BSCAN", "FCT"):
        tested = {e["unit"] for e in first if e["station"] == st}
        failed = {e["unit"] for e in first if e["station"] == st and e["result"] == "fail"}
        by_station[st] = {"tested": len(tested), "first_pass": round(1 - len(failed) / len(tested), 4) if tested else None}
    return {"phase": phase, "units": len(units), "fpy": round(1 - len(fail_units) / len(units), 4),
            "ntf_events": len(ntf), "ntf_rate": round(len(ntf) / len(units), 4), "pareto": pareto, "capability": caps,
            "stations": by_station}


def _factor_levels(u: dict, station: str, ref: str | None, equip: str) -> dict[str, str]:
    lv = {"equipment": equip, "line": u["line"], "program": u["program"], "day": f"day {u['day']}"}
    if ref in u["lots"]:
        lv["lot"] = u["lots"][ref]
    return lv


def triage(data: dict, phase: str, cfg: dict) -> list[dict]:
    units, ev = phase_data(data, phase)
    first = [e for e in ev if e["attempt"] == 1]
    summary = summarize(data, phase)
    rows = []
    for code in sorted({e["code"] for e in first if e["code"]}):
        hits = [e for e in first if e["code"] == code]
        station, ref = hits[0]["station"], hits[0]["ref"]
        retests = [e for e in ev if e["attempt"] == 2 and e["unit"] in {h["unit"] for h in hits} and e["station"] == station]
        ntf = sum(e["result"] == "pass" for e in retests) / len(retests) if retests else 0.0
        tested = [e for e in first if e["station"] == station]
        failed = {e["unit"] for e in hits}
        levels = defaultdict(lambda: [0, 0])                   # (factor, level) -> [fail, pass]
        for e in tested:
            for f, lv in _factor_levels(units[e["unit"]], station, ref, e["equipment"]).items():
                levels[(f, lv)][0 if e["unit"] in failed else 1] += 1
        n_fail, n_all = len(failed), len(tested)
        tests = []
        for (f, lv), (a, b) in levels.items():
            c, d = n_fail - a, (n_all - n_fail) - b
            if a + b == n_all:
                continue                                        # a level covering every unit says nothing
            p = fisher_greater(a, b, c, d)
            ratio = (a / (a + b)) / (c / (c + d)) if c and (c + d) else math.inf
            tests.append({"factor": f, "level": lv, "fail": a, "n": a + b, "p": p, "rate_ratio": ratio})
        m = len(tests) or 1
        sig = sorted((t for t in tests if t["p"] * m < cfg["alpha"] and t["rate_ratio"] >= cfg["min_rate_ratio"]),
                     key=lambda t: t["p"])
        evidence = [f"{t['factor']} {t['level']}: {t['fail']}/{t['n']} failed (p={min(1, t['p'] * m):.2g} corrected, "
                    f"{'∞' if t['rate_ratio'] == math.inf else round(t['rate_ratio'], 1)}x rate)" for t in sig[:3]]
        meas_key = next((k for k in CRITICAL if code == f"FCT_{k}_OUT" or (code == "ICT_R7_VALUE" and k == "R7_OHMS")), None)
        cap = summary["capability"].get(meas_key, {}).get("cpk") if meas_key else None
        if ntf >= cfg["ntf_threshold"]:
            cls = "test_system"
            where = next((t for t in sig if t["factor"] == "equipment"), None)
            cause = (f"Test hardware {where['level']} ({ntf:.0%} pass on retest)" if where else
                     f"Intermittent test at {station} on all equipment ({ntf:.0%} pass on retest): test design, not product")
        elif sig:
            top = sig[0]
            cls = {"lot": "material", "program": "process", "line": "process", "day": "process",
                   "equipment": "test_system"}[top["factor"]]
            cause = f"{top['factor'].capitalize()} {top['level']}"
        elif meas_key and cap is not None and cap < 1.33:
            cls, cause = "design", f"{meas_key} not capable (Cpk {cap}); failures are the tail of one distribution"
        else:
            cls, cause = "random", "No assignable cause"
        owner, action = ACTIONS[cls]
        rows.append({"code": code, "station": station, "ref": ref, "failures": n_fail, "tested": n_all,
                     "fail_rate": round(n_fail / n_all, 4), "ntf_rate": round(ntf, 3), "class": cls, "cause": cause,
                     "evidence": evidence, "cpk": cap, "owner": owner, "action": action, "tests_run": len(tests)})
    return sorted(rows, key=lambda r: -r["failures"])


def verify_actions(data: dict, before: str, after: str, rows: list[dict], cfg: dict) -> list[dict]:
    """CAPA effectiveness: did each assigned cause's failure rate fall, significantly, to the allowed level?"""
    _, ev_after = phase_data(data, after)
    tested_after = defaultdict(set)
    fails_after = Counter()
    for e in ev_after:
        if e["attempt"] == 1:
            tested_after[e["station"]].add(e["unit"])
            if e["code"]:
                fails_after[e["code"]] += 1
    caps_after = summarize(data, after)["capability"]
    out = []
    for r in rows:
        if r["class"] == "random":
            continue
        n2, f2 = len(tested_after[r["station"]]), fails_after[r["code"]]
        a, b, c, d = r["failures"], r["tested"] - r["failures"], f2, n2 - f2
        p = fisher_greater(a, b, c, d)
        rate2 = f2 / n2 if n2 else None
        ok = p < cfg["alpha"] and rate2 is not None and rate2 <= cfg["max_fail_rate_after"]
        note = ""
        if r["class"] == "design" and r["cpk"] is not None:
            key = next(k for k in CRITICAL if k in r["cause"])
            after_cpk = caps_after.get(key, {}).get("cpk")
            ok = ok and after_cpk is not None and after_cpk >= 1.33
            note = f"Cpk {r['cpk']} -> {after_cpk}"
        out.append({"code": r["code"], "class": r["class"], "owner": r["owner"], "before": f"{r['failures']}/{r['tested']}",
                    "after": f"{f2}/{n2}", "p": round(p, 6), "verified": ok, "note": note})
    return out
