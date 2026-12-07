"""Schematic / design-for-test (DFT) review.

Each rule reads the netlist and returns findings with a severity, the affected items, the test consequence and the
recommended fix. ``apply_fixes`` produces the next board revision with every recommended fix applied, so the value of
the review can be measured as a change in structural test coverage.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from npiqa.board import Board

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


@dataclass
class Finding:
    rule: str
    severity: str
    title: str
    items: list[str]
    consequence: str
    fix: str
    data: dict = field(default_factory=dict)


def jtag_chain(board: Board) -> tuple[list[str], bool]:
    """Follow TDI -> TDO from the debug header through every boundary-scan device. Returns (order, closed)."""
    header = board.comp(board.debug_header) if board.debug_header else None
    if header is None or "JTAG_TDI" not in header.pins:
        return [], False
    net, order, seen = "JTAG_TDI", [], set()
    while True:
        nxt = [c for c in board.components if c.jtag and c.jtag["tdi"] == net and c.ref not in seen]
        if not nxt:
            break
        dev = nxt[0]
        order.append(dev.ref)
        seen.add(dev.ref)
        net = dev.jtag["tdo"]
    return order, net == "JTAG_TDO" and "JTAG_TDO" in header.pins


def bscan_net_covered(board: Board, net: str) -> bool:
    """Interconnect test needs a driver and a receiver: at least two boundary-scan pins with BSDL on the net."""
    order, closed = jtag_chain(board)
    return closed and sum(1 for c, _ in board.pins_on(net) if board.bscan_ok(c) and c.ref in order) >= 2


def review(board: Board) -> list[Finding]:
    out: list[Finding] = []
    rails = [n for n, v in board.nets.items() if v["kind"] == "power" and not v["test_point"]]
    if rails:
        out.append(Finding("DFT-01", "high", "Power rail without a test point", rails,
                           "Rail voltage cannot be checked at ICT; a missing or shorted regulator is found only at "
                           "functional test, with poor diagnosis.", "Add a test point on each rail."))
    order, closed = jtag_chain(board)
    if not closed:
        out.append(Finding("DFT-03", "high", "Boundary-scan chain is not continuous from the debug header", order,
                           "No boundary-scan test is possible.",
                           "Route TDO of each device to TDI of the next, back to the header."))
    nobsdl = [c.ref for c in board.components if c.bscan and not c.bsdl]
    if nobsdl:
        lost = sorted({n for r in nobsdl for n in board.comp(r).pins
                       if not board.accessible(n) and n not in board.waived("DFT-02") and not n.startswith("JTAG")
                       and sum(1 for c, _ in board.pins_on(n) if c.bscan) >= 2})
        out.append(Finding("DFT-04", "medium", "Boundary-scan device without a BSDL model", nobsdl,
                           f"The device is bypassed: {len(lost)} nets that only boundary scan can reach lose interconnect "
                           "coverage.", "Obtain the BSDL file from the supplier and add it to the test library.",
                           {"nets_lost": lost}))
    trst = [n for n in ("JTAG_TRST_N",) if n in board.nets and not any(
        c.kind == "resistor" and "GND" in c.pins for c, _ in board.pins_on(n))]
    if trst:
        out.append(Finding("DFT-05", "medium", "JTAG TRST without a pull-down", trst,
                           "A floating TRST can reset the test logic at random: intermittent boundary-scan failures "
                           "that look like product defects.", "Add a 10k pull-down on TRST (IEEE 1149.1 recommendation)."))
    uncovered = sorted(n for n in board.nets if not board.accessible(n) and n not in board.waived("DFT-02")
                       and not n.startswith("JTAG") and not bscan_net_covered(board, n))
    if uncovered:
        out.append(Finding("DFT-02", "medium", "Nets with no electrical test access", uncovered,
                           "Opens and shorts on these nets can escape structural test.",
                           "Add test points, or make the nets testable by boundary scan."))
    nomark = [c.ref for c in board.components if c.polarized and not c.polarity_mark]
    if nomark:
        out.append(Finding("DFT-06", "low", "Polarized part without a visible polarity mark", nomark,
                           "Optical inspection cannot verify orientation; a reversed part is found later, at ICT or in the "
                           "field.", "Use a marked package or add a silkscreen polarity indicator AOI can check."))
    if not board.debug_header:
        out.append(Finding("DFT-07", "high", "No debug / programming header", [], "Devices cannot be programmed or scanned.",
                           "Add a JTAG header."))
    return sorted(out, key=lambda f: (SEVERITY_ORDER[f.severity], f.rule))


def apply_fixes(board: Board, findings: list[Finding]) -> Board:
    """Return the next board revision with every recommended fix applied (what the design team would do)."""
    b = board.copy()
    b.revision = chr(ord(board.revision) + 1)
    next_tp = 1 + max(int(v["test_point"][2:]) for v in b.nets.values() if v["test_point"])
    for f in findings:
        if f.rule == "DFT-01":
            for n in f.items:
                b.nets[n]["test_point"] = f"TP{next_tp}"
                b.changes.append(f"DFT-01: added TP{next_tp} on {n}")
                next_tp += 1
        elif f.rule == "DFT-04":
            for r in f.items:
                b.comp(r).bsdl = True
                b.changes.append(f"DFT-04: BSDL model added for {r}")
        elif f.rule == "DFT-05":
            from npiqa.board import Component
            n = len([c for c in b.components if c.kind == "resistor"]) + 1
            b.components.append(Component(f"R{n}", "resistor", "0402", ["JTAG_TRST_N", "GND"], value="10k", tolerance=0.01))
            b.changes.append(f"DFT-05: added R{n} 10k pull-down on JTAG_TRST_N")
        elif f.rule == "DFT-06":
            for r in f.items:
                b.comp(r).polarity_mark = True
                b.changes.append(f"DFT-06: polarity mark added for {r}")
    return b
