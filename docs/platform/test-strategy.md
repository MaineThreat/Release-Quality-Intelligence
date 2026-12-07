# DevPlat test strategy (Release 0.5)

DevPlat is a small developer platform built for this repository so the strategy below runs against real code. It has one
resource (projects) and ships it on five surfaces at once:

| Surface | Implementation | How it is tested |
|---|---|---|
| REST API | FastAPI, **spec-first**: `src/devplat/api/openapi.json` is the source of truth | Contract tests (every response validated against the spec, boundaries derived from the schema) |
| Generated client | `python -m devplat.codegen` writes `src/devplat/client.py` from the spec | Regeneration must produce no diff (CI); signatures checked against the spec; run against the server |
| CLI (`plat`) | Built on the generated client | Unit tests, cross-surface harness (subprocess), executable docs |
| MCP server | stdio JSON-RPC; tool schemas derived from the spec | Protocol tests, cross-surface harness (subprocess) |
| Console | HTML/JS on the same API, design-system v2 tokens | Playwright E2E (parallel), axe-core, keyboard-only flow, phone width |
| Terraform provider | Go, `terraform-plugin-framework` | `terraform-plugin-testing` acceptance tests with **real plan/apply/destroy/import** against a live server; Go contract tests against the spec |

The data is synthetic and the product is small on purpose. The harnesses are the deliverable, and each one is
proven by planting a defect it must catch.

## 1. Test strategy ownership: what runs where

| Layer | What it proves | Where | When |
|---|---|---|---|
| Contract | Server matches the spec: routes, documented statuses, schemas, schema-derived boundaries, auth on every operation | `tests_platform/test_contract.py` | Every push (fast, in-process) |
| Generated-client contract | Client is generated from the current spec; required vs optional parameters match | `test_contract.py`, `codegen --check` | Every push |
| Cross-surface consistency | API, client, CLI and MCP behave identically on 10 shared scenarios (68 results compared), and match the documented contract | `plat-qa consistency` | Every push |
| Surface parity | Every field and operation exists on every surface, or has a recorded gap | `consistency.parity()` reads argparse, MCP schemas, Go source, Console HTML | Every push |
| Terraform acceptance | Real lifecycle: create with defaults, update in place, clear optional fields, replace on immutable `region`, import, out-of-band delete, API errors surfaced unchanged, destroy verified via API | `terraform-provider-devplat/internal/provider/provider_test.go` | Every push (`TF_ACC=1`) |
| Terraform contract | Go struct fields equal the spec's `Project`; default tier equals spec and `scenarios.json`; `region` forces replacement; v0 to v1 state upgrader | `unit_test.go` | Every push |
| Console E2E | Empty state, defaults, keyboard-only create, error-copy parity with the API, delete, XSS, axe (serious and critical), design tokens, phone width | `tests_platform/ui/console.spec.js` | Every push, then `--repeat-each=3` |
| Breaking changes | Spec diff against the released baseline; ripple map to every surface | `plat-qa specdiff` | Every push, and on every spec proposal |
| AI-generated tests | Generated suite kills ≥ 90% of planted server bugs, and no test lacks a pinning assertion | `plat-qa testgen` | Every push |
| Exploratory-derived | Error-copy lint, design-token migration, docs examples executed, store upgrade path | `plat-qa explore` | Every push |

## 2. Framework: parallel, de-flaked, and a red build means a real bug

* **Parallel.** `pytest -n 4` (pytest-xdist) for the platform suite. Playwright runs `fullyParallel` with four workers;
  tests use unique names instead of shared fixtures. A second server that nothing writes to serves the empty-state
  test. Every cross-surface run gets a fresh server per surface.
* **Isolation.** The mutation runner builds a fresh app per test, so no test depends on another's state.
* **Retries = 0.** CI never retries a failing test to make it pass. Flakes are surfaced, not hidden. The E2E job reruns the
  whole suite with `--repeat-each=3`. `plat-qa flake` runs a suite N times in alternating test order and classifies each
  failure:

  | Verdict | Rule | Build |
  |---|---|---|
  | `real_bug` | Fails every run; product behaviour wrong | **RED** |
  | `test_bug` | Fails every run; programming error raised in test code | **RED** (it is still a bug) |
  | `environment` | Infrastructure signature (connection refused, DNS, disk, rate limit, runner lost) | **INFRA**, not RED |
  | `flaky` | Fails some runs and passes others | Allowed **only** if `quarantine.toml` lists it with owner, ticket and an expiry ≤ 30 days; otherwise RED |

  The planted-failure suite (`tests_flaky_demo/`) contains one of each, including an order-dependent test. All five
  are classified correctly, and CI asserts it.
* **Quarantine cannot rot.** Incomplete entries and entries over 30 days fail the build. Expiry is evaluated as of the
  release candidate's commit date.

## 3. Cross-surface consistency

`src/devplat/api/scenarios.json` is the shared definition of product behaviour. The harness replays it through four
surfaces, normalises results (it drops generated IDs and timestamps but checks that they are well-formed), and reports:

* **drift**: a surface differs from the raw API on the same step;
* **contract mismatch**: any surface differs from `expect`, including error text that is not the catalog message.

The Console suite and the Terraform tests read the same file's `defaults`, so all six surfaces assert one definition of
"tier defaults to free". Every user-facing message lives in `src/devplat/errors.py`. The API returns it, the CLI, MCP
server and Terraform provider pass it through unchanged, and the Console and Terraform tests assert the exact text.

**Planted drifts, all caught in CI:**

| Seed | Defect | Caught by |
|---|---|---|
| `cli-default-tier` | CLI sends `tier=pro` when the flag is omitted | consistency (drift on `cli`) |
| `mcp-drop-description` | MCP `create_project` drops `description` | consistency (drift on `mcp`) |
| `api-name-length` | API accepts 64-character names; spec says 40 | consistency (contract on all 4) + contract tests |
| `cli-table-header` | CLI table says PLAN, docs say TIER | executable docs |
| `console-error-copy` | Console shows a generic message | Playwright error-copy tests |
| `ds-legacy-token` | Stylesheet uses a removed v1 token | token check + Playwright design-system test |

## 4. Release readiness

`src/devplat/release_gates.toml` holds the criteria. They are agreed before the candidate is built, and the file's SHA-256 is
printed in the report. `plat-qa release-check` evaluates 13 gates (exit 5 = not ready), and the Terraform and Console
jobs are required checks alongside it.

**Speed against reliability.** Gates block where a miss reaches users: contract, drift, undeclared breaking changes,
real-bug failures and accessibility. Risks that can be owned are bounded instead of blocking: at most 3 quarantined
tests, each owned and dated, and triage accuracy ≥ 85% with at most one real bug dismissed. The release check refuses
to run with a seed or mutant set.

## 5. AI-first testing

`plat-qa testgen` generates suites from the OpenAPI spec and the ticket acceptance criteria (`api/tickets.yaml`) in
two modes. **No model API is available here, so the generator is a deterministic stand-in for an agent.** What is
real and gated is the review of its output:

| Suite | Tests | Green on correct build | Weak tests (AST reviewer) | Planted server bugs killed |
|---|---|---|---|---|
| draft (typical unreviewed agent output) | 11 | yes | 10 | 1 / 10 |
| reviewed (committed: `tests_platform/generated/`) | 13 | yes | 0 | 10 / 10 |

The draft suite is green and covers every operation and ticket, yet it would ship 9 of 10 bugs. That is why
"green" is not the acceptance criterion for AI-written tests; the **mutation score** is. The reviewer flags
truthiness-only asserts, `is not None`, status ranges, multiple accepted status codes, key-presence-only checks,
self-comparison, `or True`, and swallowed exceptions. It also flagged an `or True` that had slipped into the *reviewed*
generator during development (finding X-7).

**AI triage.** `devplat.triage` defines the classifier interface. The rule baseline scores 89% (32/36) on a labelled set of
36 failures and dismisses one real bug: a 503 that the product itself caused. A model-based classifier can be plugged in
and is adopted only if it beats the baseline on the same set, measured by missed real bugs first.

## 6. Exploratory testing

See [exploratory-charters.md](exploratory-charters.md). Each session's findings either got fixed with a regression check, or
recorded as a gap with a ticket. Automation can't decide whether copy is clear or an empty state helps. It can stop a
fixed problem from coming back, which is what `plat-qa explore` does.

## 7. Complex cross-surface problems

* **Breaking changes in the Terraform provider.** API 1.0 renamed `plan` to `tier`. The provider bumps its resource
  schema to version 1 with a v0 state upgrader (unit-tested), so existing state upgrades with an empty plan rather than an
  error or a forced replacement. `region` is immutable in the API, so the provider marks it `RequiresReplace`; the
  acceptance test asserts the plan action is destroy-before-create, not an update that would fail at apply.
* **API contract changes rippling through generated clients.** `plat-qa specdiff` classifies every change from an
  existing client's point of view. A new required input breaks; a new output field does not. A widened enum breaks
  readers but not writers, and a tightened length or pattern breaks writers. A breaking change needs a major version
  and a changelog entry. The ripple map (`surfaces.toml`) lists what must change on each surface, including the Terraform
  schema version and state upgrader. Four proposals in `api/proposals/` demonstrate this; CI asserts that the
  undeclared break is blocked.
* **Design-system migration.** `design_tokens.json` maps every removed v1 token to its v2 replacement. The token check
  fails on any v1 reference, undefined `--ds-*` token, or hard-coded colour outside the token block. Playwright checks
  the computed colours.
