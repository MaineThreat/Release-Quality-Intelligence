"""Synthetic production test data for NPI builds (EVT -> DVT -> PVT -> PVT-2).

Every unit runs AOI -> ICT -> boundary scan -> functional test. A failure is retested once on the same equipment; a
pass on retest is "no trouble found" (NTF). Causes are planted with different signatures so the analysis has to tell
them apart from the records alone; ``GROUND_TRUTH`` is used only to score the analysis afterwards.

  worn ICT probe on fixture F2   false opens on I2C_SDA that pass on retest            -> test system
  floating JTAG TRST (rev A)     intermittent boundary-scan chain failures, pass on retest -> test system
  R7 resistor lot 2241           value high, fails ICT every time, only on that lot       -> material (supplier)
  placement program rev C        D2 placed reversed on line L2, PVT days 4-7              -> process
  V1V8 rail centred low          a few units below the lower limit, no factor; Cpk < 1.33 -> design
  background defects             a handful of real, unrelated defects                     -> random

PVT-2 is the verification build on board rev B with the corrective actions in place. All data is synthetic.
"""

from __future__ import annotations

import random

PHASES = {"EVT": 60, "DVT": 240, "PVT": 600, "PVT-2": 600}
SPECS = {"R7_OHMS": (4653.0, 4747.0), "V1V8": (1.746, 1.854), "V3V3": (3.201, 3.399), "I_IDLE_MA": (None, 120.0)}
CRITICAL = ("R7_OHMS", "V1V8", "V3V3", "I_IDLE_MA")
GROUND_TRUTH = {
    "ICT_OPEN_I2C_SDA": "test_system", "BSCAN_CHAIN_FAIL": "test_system", "ICT_R7_VALUE": "material",
    "ICT_D2_REVERSED": "process", "FCT_V1V8_OUT": "design",
    "ICT_SHORT_SPI_CLK": "random", "ICT_OPEN_RESET_N": "random", "FCT_ETH_LINK": "random", "AOI_C3_MISSING": "random",
}
RANDOM = {"AOI": [("AOI_C3_MISSING", "C3", 0.002)], "ICT": [("ICT_SHORT_SPI_CLK", "SPI_CLK", 0.002),
          ("ICT_OPEN_RESET_N", "RESET_N", 0.002)], "BSCAN": [], "FCT": [("FCT_ETH_LINK", "U2", 0.003)]}


def generate(seed: int = 2026) -> dict:
    """Units and test events for every phase (PVT-2 is built with the corrective actions in place)."""
    rng = random.Random(seed)
    units, events = [], []
    for phase, n in PHASES.items():
        after = phase == "PVT-2"
        for i in range(n):
            u = {"unit": f"{phase}-{i + 1:04d}", "phase": phase, "board_rev": "B" if after else "A",
                 "line": rng.choice(["L1", "L2"]), "day": 1 + i * 10 // n}
            u["program"] = "rev D" if after else ("rev C" if phase == "PVT" and u["line"] == "L2" and 4 <= u["day"] <= 7
                                                   else "rev B")
            bad_share = {"EVT": 0.0, "DVT": 0.10, "PVT": 0.08, "PVT-2": 0.0}[phase]
            u["lots"] = {"R7": "R7-2241" if rng.random() < bad_share else rng.choice(["R7-2207", "R7-2290"]),
                         "U4": rng.choice(["U4-A31", "U4-A47"]), "D2": rng.choice(["D2-11", "D2-12"])}
            u["ict_fixture"] = rng.choice(["F1", "F2"])
            u["fct_station"] = rng.choice(["FCT-A", "FCT-B"])
            # true properties of this unit
            r7 = 4700 * (1 + (rng.gauss(0.014, 0.004) if u["lots"]["R7"] == "R7-2241" else rng.gauss(0, 0.002)))
            v18 = rng.gauss(1.800, 0.006) if after else rng.gauss(1.765, 0.009)
            truth = {"R7_OHMS": r7, "V1V8": v18, "V3V3": rng.gauss(3.30, 0.015), "I_IDLE_MA": rng.gauss(85, 6),
                     "d2_reversed": u["program"] == "rev C" and rng.random() < 0.15,
                     "defects": {st: [(c, r) for c, r, p in lst if rng.random() < p] for st, lst in RANDOM.items()}}
            worn = phase in ("DVT", "PVT") and u["ict_fixture"] == "F2"
            units.append(u)
            for station, equip in (("AOI", "AOI-1"), ("ICT", u["ict_fixture"]), ("BSCAN", "BS-1"),
                                   ("FCT", u["fct_station"])):
                passed = False
                for attempt in (1, 2):
                    code, ref, meas = _test(rng, station, u, truth, worn)
                    events.append({"unit": u["unit"], "station": station, "equipment": equip, "attempt": attempt,
                                   "result": "fail" if code else "pass", "code": code, "ref": ref, "measurements": meas})
                    if not code:
                        passed = True
                        break
                if not passed:
                    break                                       # confirmed failure: unit goes to repair
    return {"units": units, "events": events, "seed": seed}


def _test(rng: random.Random, station: str, u: dict, t: dict, worn: bool):
    meas: dict[str, float] = {}
    for code, ref in t["defects"][station]:
        return code, ref, meas
    if station == "ICT":
        meas["R7_OHMS"] = round(t["R7_OHMS"] * (1 + rng.gauss(0, 0.0005)), 1)
        if t["d2_reversed"]:
            return "ICT_D2_REVERSED", "D2", meas
        if worn and rng.random() < 0.07:
            return "ICT_OPEN_I2C_SDA", "I2C_SDA", meas
        lo, hi = SPECS["R7_OHMS"]
        if not lo <= meas["R7_OHMS"] <= hi:
            return "ICT_R7_VALUE", "R7", meas
    if station == "BSCAN" and u["board_rev"] == "A" and rng.random() < 0.01:
        return "BSCAN_CHAIN_FAIL", "JTAG_TRST_N", meas
    if station == "FCT":
        for k in ("V1V8", "V3V3", "I_IDLE_MA"):
            meas[k] = round(t[k] + rng.gauss(0, 0.001 if k != "I_IDLE_MA" else 0.3), 4)
        for k in ("V1V8", "V3V3", "I_IDLE_MA"):
            lo, hi = SPECS[k]
            if (lo is not None and meas[k] < lo) or (hi is not None and meas[k] > hi):
                return f"FCT_{k}_OUT", "U4" if k == "V1V8" else "U3" if k == "V3V3" else "U1", meas
    return None, None, meas
