# NPI launch readiness: test strategy and plan (Release 0.4)

**Question this answers:** is a new electronics product ready for production release, and what is the evidence?
The same question the rest of the platform asks of software and AI, applied to a circuit board moving through
EVT → DVT → PVT builds.

Everything here is **synthetic**: SENSE-1 is an original sensor-controller board defined as a netlist
(`src/npiqa/data/board_sense1_revA.json`, 38 components, 40 nets), and the build data is generated with planted
causes. No hardware is tested. The numbers demonstrate the method.

## Workflow

| Step | Command | Output |
|---|---|---|
| 1. Schematic / DFT review | `npiqa review --rev A` | Findings with severity, consequence and fix |
| 2. Structural test strategy | `npiqa coverage --rev A` / `--rev B` | Coverage by defect class; cheapest strategy meeting targets; value of each method |
| 3. Build data analysis | `npiqa analyze --phase PVT` | Yield, Pareto, Cpk, root cause and owner per failure code |
| 4. Readiness decision and executive report | `npiqa readiness --phase PVT` | Gate table, Markdown / HTML / JSON report; exit 4 when not ready |

## 1. Schematic and design-for-test (DFT) review

Rules read the netlist; each finding states what it costs in test and how to fix it.

| Rule | Checks | Rev A finding |
|---|---|---|
| DFT-01 (high) | Every power rail has a test point | V1V8 has none: the 1.8 V rail cannot be checked at ICT |
| DFT-02 (medium) | Every net is reachable by a probe or by boundary scan, unless waived | 8 RMII/MDIO nets plus V1V8 have no electrical access |
| DFT-03 (high) | JTAG chain is continuous from the header through every scan device | Pass: header → U1 → U2 → header |
| DFT-04 (medium) | Every boundary-scan device has a BSDL model | U2 (Ethernet PHY) has none, so it is bypassed and 8 nets lose interconnect coverage |
| DFT-05 (medium) | JTAG TRST has a pull-down | Floating: predicts intermittent boundary-scan failures |
| DFT-06 (low) | Polarized parts carry a mark optical inspection can check | D2 (input TVS diode) has none |
| DFT-07 (high) | A debug / programming header exists | Pass |

High-speed, crystal and switching nets are waived from DFT-02 with a written rationale (test points there degrade
signal integrity); X-ray, functional link and clock tests cover them. Applying every fix produces **rev B**, which
passes all rules. The fixes are a test point on V1V8, a BSDL model for U2, a pull-down on TRST and a polarity mark on D2.

## 2. Structural test strategy and plan evaluation

Defect opportunities: presence, correct part/value, orientation, each solder joint, and "live" (works when powered).
Each method detects an opportunity only when the physical conditions hold:

| Method | Detects | Needs |
|---|---|---|
| AOI (optical) | presence, IC/connector identity, marked orientation, visible joints | line of sight |
| AXI (X-ray) | presence, every joint including BGA/QFN | none |
| ICT (bed of nails) / flying probe | presence, values, diode orientation, joints | a test point on every net of the part |
| Boundary scan | scan devices, interconnect between scan pins, pull resistors | closed JTAG chain and BSDL models |
| Functional test | "live" for everything; crystal frequency | powered board |

Targets are pre-registered in `readiness.toml`: **≥ 95% overall and no defect class below 90%** at 5,000 units/year.
Costs are illustrative.

| | Rev A | Rev B |
|---|---|---|
| Cheapest strategy meeting targets | **none exists** | AOI + ICT + boundary scan + functional, 95.6%, $72,875/yr |
| Best possible | AOI + AXI + ICT + functional: 97.7% overall, but "correct part/value" only 84.2% | |
| Why | Parts on V1V8 (C4, C8, R5) cannot be measured without a test point; U2 interconnect needs BSDL | |

**Plan evaluation** (rev B strategy): marginal coverage lost without each method is ICT 15.5%, functional 14.8%,
AOI 11.4% and boundary scan 6.6%. Each also has unique detections that no other method in the plan provides. At
1,000 units/year the cheapest plan swaps ICT for flying probe ($40,250/yr). The crossover is about 1,899 units/year,
where a $25,000 ICT fixture beats 9 minutes of flying-probe time per board.

## 3. Build data: root cause and corrective action

Every unit runs AOI → ICT → boundary scan → functional test; a failure is retested once on the same equipment.
Triage per failure code:

1. **Passes on retest ≥ 60% of the time** → test system (fixture, program or test design), not the product.
2. **One factor level over-represented** (exact one-sided Fisher test, Bonferroni-corrected across every level tested,
   and ≥ 2× the failure rate). Component lot → material; placement program or line → process; fixture or station →
   test system.
3. **A measurement failing its limit, with no factor and Cpk < 1.33** → design marginality.
4. Otherwise **random**: no assignable cause; monitor in the Pareto.

Each class has an owner and a corrective action. Effectiveness is verified on the next build: the code's failure rate
must fall significantly and to ≤ 0.3%, and design fixes must also raise Cpk to ≥ 1.33.

| Build | Board | Units | First-pass yield | Retest-pass (NTF) per unit |
|---|---|---|---|---|
| EVT | A | 60 | 98.3% | 0.0% |
| DVT | A | 240 | 84.6% | 6.2% |
| PVT | A | 600 | 86.5% | 5.0% |
| PVT-2 | B, actions in place | 600 | 99.5% | 0.0% |

**PVT root causes** (all 8 codes classified as planted; DVT 5 of 5 as well, so 13 of 13):

| Failure code | Failures | Root cause found | Evidence | Owner | Verified at PVT-2 |
|---|---|---|---|---|---|
| ICT_R7_VALUE | 31/600 | Lot R7-2241 | 31 of 40 units from the lot failed; no other lot did | Supplier Quality | 0/600 |
| ICT_OPEN_I2C_SDA | 21/600 | ICT fixture F2 | 90% pass on retest; only on F2 | Test Engineering | 0/600 |
| ICT_D2_REVERSED | 13/600 | Placement program rev C | 13 of 112 units built with rev C | Manufacturing Engineering | 0/600 |
| BSCAN_CHAIN_FAIL | 8/553 | Test design (intermittent on all equipment) | 100% pass on retest; predicted by DFT-05 | Test Engineering | 0/598 |
| FCT_V1V8_OUT | 7/553 | Design: rail centred low | No factor; Cpk 0.71 | Hardware Design | 0/598, Cpk 3.02 |
| 3 other codes | 1 each | Random | No assignable cause | Quality | n/a |

At DVT the fixture problem showed only 8 failures, which was too few to name F2 after correction. The retest
pattern still pointed at the test system rather than the product, and PVT then named the fixture. The report links
two failure codes back to the schematic findings that predicted them (DFT-05, DFT-06).

## 4. Readiness decision and executive reporting

Criteria (`src/npiqa/readiness.toml`) are written before analysis; each report records the file's SHA-256.

| Gate | Rule | PVT, rev A | PVT-2, rev B |
|---|---|---|---|
| High DFT findings open | 0 | 1 FAIL | 0 |
| Coverage overall | ≥ 0.95 | 0.977 | 0.956 |
| Weakest defect class | ≥ 0.90 | 0.842 FAIL | 0.923 |
| Build size | ≥ 300 | 600 | 600 |
| First-pass yield | ≥ 0.95 | 0.865 FAIL | 0.995 |
| Retest-pass (NTF) per unit | ≤ 0.01 | 0.05 FAIL | 0.0 |
| Worst Cpk (R7, V1V8, V3V3, idle current) | ≥ 1.33 | 0.71 FAIL | 1.63 |
| Root causes with verified corrective action | all | 0/5 FAIL | 5/5 |
| **Decision** | | **NOT READY** | **READY** |

The HTML report is the one-page summary for cross-functional and executive reviews. It shows the decision, the gates,
the build trend, the test strategy, open DFT findings, and each issue with its root cause, owning function and
corrective-action status. It is uploaded by CI on every change.

![Readiness report at PVT exit](img/npi-readiness-pvt.png)

## Tests and CI

- `tests_npi/test_npiqa.py` (26 tests) covers:
  - JTAG chain tracing; each planted DFT finding; waivers; the fixed revision.
  - Detection rules (test access, hidden joints, polarity marks, BSDL); strategy selection on both revisions; the
    flying-probe crossover; plan evaluation.
  - Fisher and Cpk against known values.
  - Reproducible data; triage against the planted causes at DVT and PVT; triage never reads the ground truth.
  - Corrective-action verification, including an unfixed build that must fail it.
  - Both readiness decisions with the exact failing gates; DFT links; HTML escaping; CLI exit codes and the criteria
    hash.
- CI job `npi-readiness`:
  - runs the review and coverage commands;
  - fails if any PVT failure code is misclassified;
  - requires PVT on rev A to be held (exit 4) and PVT-2 on rev B to be released;
  - uploads the reports.

## Limits

- Synthetic board and data. Detection rules are simplified models of each test method (for example, flying probe is
  treated as ICT without a fixture, and functional test as detecting only "live" faults). Costs are illustrative.
- Failure signatures are planted to be distinguishable; real data has mixed causes, operator effects and censoring
  (units scrapped before every station).
- A next step is reading real exports: a netlist (IPC-D-356 or ODB++) for the DFT and coverage steps, and test-station
  logs for the analysis.
