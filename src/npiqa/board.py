"""Board model: components, pins and nets, loaded from a netlist-style JSON file.

The bundled board (SENSE-1 rev A) is an original, synthetic sensor-controller board. It carries realistic
design-for-test (DFT) issues on purpose, so the review, coverage and readiness steps have something real to find.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

DATA = Path(__file__).parent / "data"
BOARD_A = DATA / "board_sense1_revA.json"


@dataclass
class Component:
    ref: str
    kind: str                     # ic, resistor, capacitor, inductor, diode, led, crystal, connector
    package: str
    pins: list[str]               # net name per pin
    polarized: bool = False
    polarity_mark: bool = True    # visible pin-1 / polarity marking that optical inspection can check
    hidden_joints: bool = False   # solder joints under the body (BGA, QFN, DFN): not visible to AOI
    bscan: bool = False           # IEEE 1149.1 boundary-scan capable
    bsdl: bool = False            # BSDL model available (without it, boundary-scan tools cannot use the device)
    value: str | None = None
    tolerance: float | None = None
    jtag: dict | None = None


@dataclass
class Board:
    name: str
    revision: str
    components: list[Component]
    nets: dict[str, dict]
    debug_header: str | None
    waivers: dict = field(default_factory=dict)
    changes: list[str] = field(default_factory=list)

    def comp(self, ref: str) -> Component:
        return next(c for c in self.components if c.ref == ref)

    def pins_on(self, net: str) -> list[tuple[Component, int]]:
        return [(c, i) for c in self.components for i, n in enumerate(c.pins) if n == net]

    def accessible(self, net: str) -> bool:
        """A probe (bed-of-nails or flying probe) can reach the net."""
        return net == "GND" or bool(self.nets[net]["test_point"])

    def bscan_ok(self, c: Component) -> bool:
        return c.bscan and c.bsdl

    def waived(self, rule: str) -> set[str]:
        return set(self.waivers.get(rule, {}).get("nets", []))

    def copy(self) -> Board:
        return copy.deepcopy(self)


def load_board(path: Path = BOARD_A) -> Board:
    d = json.loads(Path(path).read_text())
    comps = [Component(**c) for c in d["components"]]
    return Board(d["name"], d["revision"], comps, d["nets"], d.get("debug_header"), d.get("waivers", {}))
