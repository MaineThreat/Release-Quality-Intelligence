# DevPlat exploratory testing: charters and findings

Exploratory sessions cover what scripted checks can't decide in advance: whether copy helps, whether an empty state
tells you what to do next, what happens on a phone, and what an upgrade feels like. Every finding below is real: it was
found while building and testing Release 0.5. Each one ends in one of two ways:

* **fixed + guarded**: fixed, plus a check that keeps it fixed; or
* **gap + ticket**: a known limitation with an owner.

## Charter A: error messages across surfaces

*Explore the error paths of every surface with invalid, duplicate and missing input, to discover whether the user can
tell what went wrong and what to do next, wherever they see the message.*

| # | Finding | Outcome |
|---|---|---|
| X-1 | Submitting a bad name and no region reported only "Region is required". The user fixed the region, resubmitted, and only then learned the name was wrong. | **Fixed + guarded.** Problems are reported in form order (`errors.first_problem`); `test_first_error_follows_form_order`. |
| X-2 | The 401 message began "Sign in again", but CLI, MCP and Terraform users have no sign-in. | **Fixed + guarded.** Copy now names `PLATFORM_TOKEN` and the Console sign-in. |
| X-3 | The 404 message told users to run `plat projects list`, but the same text appears in the Console and in Terraform output. | **Fixed + guarded.** New copy-lint rule: no surface-specific commands in shared messages. |
| X-5 | The unknown-field message began with the lowercase field name ("labels is not a field…"). | **Fixed + guarded** by the copy lint, which found it. |

## Charter B: Terraform lifecycle edges

*Explore removing optional attributes, changing immutable ones, and out-of-band changes, to discover where Terraform's
model and the API's model disagree.*

| # | Finding | Outcome |
|---|---|---|
| X-4 | **Removing `description` from a config could not be applied.** The API has no way to clear a description (`ProjectUpdate.description` is not nullable), and sending `null` returns 400. | **Worked around + guarded.** The provider sends `""` and treats `""` as unset; the acceptance test step "removing description and tier from config" covers it. The proper fix is proposed as the compatible spec change `api/proposals/clear-description.json`, which `specdiff` classifies as non-breaking. |
| B-2 | Changing `region` must not plan an in-place update (the API rejects it). | Confirmed correct: the acceptance test asserts destroy-before-create. |
| B-3 | A project deleted outside Terraform must be recreated, not error. | Confirmed correct: `TestAccProject_recreatedAfterOutOfBandDelete`. |

## Charter C: the Console on small screens and with assistive technology

*Explore the Console at phone width, with the keyboard only, and with axe, to discover layout and accessibility
problems.*

| # | Finding | Outcome |
|---|---|---|
| X-6 | At 375 px the page scrolled sideways by 92 px: the form inputs overflowed the card, and the table squeezed to one letter per line ("D el et e"). After wrapping the table in a scroller, the page still overflowed by 256 px. The cause was the visually hidden "Actions" header (`position: absolute`), which escaped the scroll container. | **Fixed + guarded.** Responsive form, nowrap cells, and a `position: relative` scroll region; Playwright test "phone width". |
| C-2 | After a validation error, where does focus go? | Checked: the field gets `aria-invalid` and focus, so the user lands on what to fix; asserted in E2E. |
| C-3 | Empty state: does it say what to do next on every surface? | The Console shows guidance plus the equivalent CLI command; asserted in E2E. |

## Charter D: upgrade paths

*Explore starting the new release on data written by the previous one, and starting the old one on new data.*

| # | Finding | Outcome |
|---|---|---|
| D-1 | Store files from release 1 use `plan`. | **Guarded.** `migrate()` upgrades v1 to v2 on load and rewrites at v2 on the next write (`plat-qa explore` checks the upgrade path). |
| D-2 | A newer store loaded by an older server must not be silently misread. | **Guarded.** Refused with an "upgrade the server" message. |

## Charter E: testing the tests

*Explore whether each harness can actually fail.*

| # | Finding | Outcome |
|---|---|---|
| X-7 | The assertion reviewer flagged an `or True` in a test produced by the *reviewed* generator. | **Fixed.** The weak-test gate is 0, so it can't recur unnoticed. |
| E-2 | The consistency harness passed planted seeds to the server but not to the CLI and MCP subprocesses, so it was blind to CLI and MCP drift. The harness's own test (`test_consistency_catches_surface_drift`) failed and exposed it. | **Fixed.** Every planted seed now has a test that requires the harness to catch it. |
| E-3 | Do the Terraform acceptance tests really run Terraform? | Confirmed: with the server mutant `patch-ignores-description`, the lifecycle test fails with "Provider produced inconsistent result after apply". CI runs this check. |

## Known gaps (recorded in `surfaces.toml`)

* The Console has no edit view (DP-112) and no detail page (DP-118). Updates are available in the CLI, MCP and Terraform.
* Triage baseline: it labels a product-caused 503 as `environment`, an ordering flake with no timing words as `real_bug`,
  a test hard-coding the wrong port as `environment`, and a stale expected string as `real_bug`. These are documented as
  the bar a model-based classifier has to beat.
