"""Structural test coverage and test-strategy evaluation.

Defect opportunities follow the usual PCOLA/SOQ idea, simplified to five classes:
  presence     the part is there
  correct      the right part / value
  orientation  polarized parts the right way round
  joint        each solder joint (opens and shorts), one opportunity per pin
  live         the part works in circuit (only a powered functional test shows this)

Each test method detects an opportunity only under physical conditions read from the netlist: probe access (a test
point on the net), boundary scan with a BSDL model, a visible joint, a polarity mark. Coverage of a strategy is the
union of what its methods detect. Costs are illustrative, not quotes; the method (coverage per dollar, marginal value,
crossover volume) is the point.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

from npiqa.board import Board, Component
from npiqa.dft import bscan_net_covered, jtag_chain

CLASSES = ("presence", "correct", "orientation", "joint", "live")
PASSIVE = {"resistor", "capacitor", "inductor", "diode", "led"}


@dataclass(frozen=True)
class Method:
    name: str
    label: str
    nre: float          # fixture / programming cost, $
    seconds: float      # test time per unit


METHODS = {
    "AOI": Method("AOI", "Automated optical inspection", 2_000, 20),
    "AXI": Method("AXI", "Automated X-ray inspection", 6_000, 90),
    "ICT": Method("ICT", "In-circuit test (bed of nails)", 25_000, 45),
    "FPT": Method("FPT", "Flying probe test", 1_500, 540),
    "BSCAN": Method("BSCAN", "Boundary scan (IEEE 1149.1)", 4_000, 30),
    "FCT": Method("FCT", "Functional test", 15_000, 120),
}
RATE_PER_MIN = 1.50    # loaded cost of test-station time, $/minute (illustrative)


def opportunities(board: Board) -> list[tuple]:
    ops = []
    for c in board.components:
        ops += [(c.ref, "presence", None), (c.ref, "correct", None), (c.ref, "live", None)]
        if c.polarized:
            ops.append((c.ref, "orientation", None))
        ops += [(c.ref, "joint", i) for i in range(len(c.pins))]
    return ops


def _probe(board: Board, c: Component, op: tuple) -> bool:
    _, cls, pin = op
    acc = [board.accessible(n) for n in c.pins]
    if cls == "joint":
        return acc[pin]
    if c.kind in PASSIVE:
        return all(acc) and cls in ("presence", "correct", "orientation")
    if c.kind == "ic":
        return cls == "presence" and sum(acc) >= 2          # vectorless (capacitive) presence test
    return False


def detects(board: Board, method: str, op: tuple) -> bool:
    ref, cls, pin = op
    c = board.comp(ref)
    if cls == "live":
        return method == "FCT"
    if method == "FCT" and cls == "correct" and c.kind == "crystal":
        return True                                          # clock frequency is measured in functional test
    if method == "AOI":
        return (cls == "presence" or (cls == "correct" and c.kind in ("ic", "connector"))
                or (cls == "orientation" and c.polarity_mark) or (cls == "joint" and not c.hidden_joints))
    if method == "AXI":
        return cls in ("presence", "joint")
    if method in ("ICT", "FPT"):
        return _probe(board, c, op)
    if method == "BSCAN":
        chain, closed = jtag_chain(board)
        if not closed:
            return False
        if board.bscan_ok(c) and c.ref in chain:
            if cls != "joint":
                return True
            net = c.pins[pin]
            return net.startswith("JTAG") or bscan_net_covered(board, net)
        if cls == "joint" and c.kind == "resistor":          # pull-resistor test from a scan-capable pin
            net = c.pins[pin]
            return any(board.bscan_ok(o) and o.ref in chain for o, _ in board.pins_on(net))
        return False
    return False


def coverage(board: Board, methods: tuple[str, ...]) -> dict:
    ops = opportunities(board)
    hit = [any(detects(board, m, o) for m in methods) for o in ops]
    per = {}
    for cls in CLASSES:
        idx = [i for i, o in enumerate(ops) if o[1] == cls]
        per[cls] = round(sum(hit[i] for i in idx) / len(idx), 4)
    missed = sorted({f"{o[0]}:{o[1]}" for o, h in zip(ops, hit, strict=True) if not h})
    return {"methods": list(methods), "overall": round(sum(hit) / len(ops), 4), "by_class": per,
            "opportunities": len(ops), "missed": missed}


def cost(methods: tuple[str, ...], volume: int) -> float:
    return round(sum(METHODS[m].nre + volume * METHODS[m].seconds / 60 * RATE_PER_MIN for m in methods), 2)


def meets(cov: dict, targets: dict) -> bool:
    return cov["overall"] >= targets["min_overall"] and min(cov["by_class"].values()) >= targets["min_class"]


def best_strategy(board: Board, volume: int, targets: dict) -> dict:
    """Cheapest combination of methods that meets the coverage targets, with every alternative ranked."""
    rows = []
    for k in range(1, len(METHODS) + 1):
        for combo in itertools.combinations(METHODS, k):
            cov = coverage(board, combo)
            rows.append({"methods": combo, "coverage": cov["overall"], "min_class": min(cov["by_class"].values()),
                         "cost": cost(combo, volume), "meets": meets(cov, targets)})
    ok = sorted((r for r in rows if r["meets"]), key=lambda r: (r["cost"], -r["coverage"]))
    top = max(rows, key=lambda r: (r["coverage"], -r["cost"]))
    return {"volume": volume, "best": ok[0] if ok else None, "alternatives": ok[:5], "max_achievable": top}


def evaluate_plan(board: Board, methods: tuple[str, ...], volume: int) -> list[dict]:
    """Effectiveness and efficiency of each method in a plan: what is lost without it, and what it costs."""
    full = coverage(board, methods)
    ops = opportunities(board)
    out = []
    for m in methods:
        rest = tuple(x for x in methods if x != m)
        without = coverage(board, rest) if rest else {"overall": 0.0}
        alone = sum(detects(board, m, o) for o in ops)
        unique = sum(detects(board, m, o) and not any(detects(board, x, o) for x in rest) for o in ops)
        c = cost((m,), volume)
        out.append({"method": m, "marginal_coverage": round(full["overall"] - without["overall"], 4),
                    "detects": alone, "unique": unique, "redundant_share": round(1 - unique / alone, 3) if alone else 0,
                    "cost": c, "cost_per_unique_detect": round(c / unique, 2) if unique else None})
    return out


def crossover_volume(a: str, b: str) -> int | None:
    """Annual volume above which method a (higher NRE, faster) is cheaper than method b."""
    ma, mb = METHODS[a], METHODS[b]
    per_unit = (mb.seconds - ma.seconds) / 60 * RATE_PER_MIN
    return round((ma.nre - mb.nre) / per_unit) if per_unit > 0 else None
