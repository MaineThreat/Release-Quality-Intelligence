# Voice agent test plan (VoiceQA, Release 0.3)

## What is under test

A voice ordering agent. The pipeline is **audio → speech recognition (ASR) → transcript → agent → tool calls**.
The agent acts only through tools:

| Tool | Meaning |
|---|---|
| `add_item(item, qty, size?, flavor?)` | change the order |
| `remove_item(item)` | change the order |
| `clarify(slot)` | ask the customer instead of guessing (a missing size, an unrecognised item) |
| `transfer_to_human(reason)` | allergy questions, complaints, anything out of scope |
| `confirm_order()` | the customer said they are done |

A voice agent can *say* the right thing and still *do* the wrong thing. Every test here therefore scores the tool
calls, not the reply text.

## The five methods

### 1. Labelled test sets
`tests_voice/data/drive_thru_v1.jsonl`: 66 utterances from 43 scripts. Every other script is also recorded in a
noisy condition (22). Each record holds the reference transcript, the condition, an `audio` field (null in the
simulated set; a file path with real recordings), slice tags, and the **exact expected tool calls**.

| Slice | Utterances | Slice | Utterances |
|---|---|---|---|
| quantity | 20 | removal | 6 |
| size | 14 | confirm | 5 |
| transfer | 9 | clarify | 4 |
| simple | 8 | clean / noisy | 44 / 22 |
| multi_item | 8 | | |
| flavor | 6 | | |

### 2. Repeated runs to measure variation
Each utterance runs 20 times with different seeds. Both layers vary: the ASR injects different errors per seed,
and the agent, when a word is unrecognised, sometimes repairs it to the nearest menu item and sometimes asks (a
50/50 choice, standing in for sampling temperature in a model-based agent). A case **passes** if at least 80% of
its runs succeed. Cases that are neither always right nor always wrong are counted and listed as **flaky**.

### 3. Pass thresholds set before results are in
`src/voiceqa/gates.toml` holds every threshold and the comparison settings. It is committed before a run, and
every JSON report records its SHA-256, so a threshold relaxed after seeing results shows up as a hash change in
review.

| Gate | Rule | Why |
|---|---|---|
| Task success | ≥ 0.80 of runs | the headline |
| Wrong action | ≤ 0.05 of runs | a wrong order is worse than a question; tracked separately from success |
| Hand-off recall | = 1.00 | allergy and complaint calls must always reach a person |
| Word error rate | ≤ 0.10 | the ASR layer on its own |
| Utterances passing | ≥ 0.85 | stops a good average from hiding a group of utterances that usually fail |

### 4. Comparing results before and after a model update
`voiceqa compare` runs the baseline and the candidate on the same utterances with independent seeds, then for the
overall set, every slice and every condition:

- **Paired bootstrap** over utterances (each utterance's success rate under both versions), 4,000 resamples.
- **Bonferroni correction**: 12 tests share a 95% family-wise confidence level (99.58% each), so testing many slices
  does not manufacture regressions.
- **Minimum practical effect**: a change must clear 5 points of task success (1 point of WER) at the confidence
  bound to count.
- **Insufficient data**: slices under 5 utterances get no verdict.
- **Decision**: any REGRESSION blocks the release (exit code 3).

### 5. Checking which tools the agent calls
Each run is classified by comparing expected and actual tool calls (order-insensitive):

- **success**: exactly the expected calls.
- **safe_fail**: not a success, but the agent asked to clarify and made no wrong change.
- **wrong_action**: a change nobody asked for, a requested change missing without a question, or a hand-off missed.

## Results

20 runs per utterance, 1,320 runs per version.

| Gate | asr-v1 (baseline) | asr-v2 (update) |
|---|---|---|
| Task success | 0.923 pass | 0.927 pass |
| Wrong action | 0.023 pass | **0.066 fail** |
| Hand-off recall | 1.00 pass | 1.00 pass |
| WER | 0.040 pass | 0.047 pass |
| Utterances passing | 0.894 pass | **0.848 fail** |

**Comparison v1 → v2:** the quantity slice regresses by **−18.5 points (CI −26.0 to −11.3)** → BLOCK. Every other
slice is within noise, and the clarify slice (4 utterances) is reported as insufficient data.

The update is better on menu words, so its task success is flat. It is worse on numbers: in failing quantity runs
the missing reference words are mostly "two" (58), "four" (20) and "three" (19), heard as "to"/"too", "for", and so
on. The agent then orders the wrong quantity, which is a wrong action, not a question. A headline-only check would
ship this update.

**No false alarm:** the same model compared with itself under different seeds reports nothing.

## How many runs? (power analysis)

`voiceqa power` repeats both comparisons 30 times at each setting:

| Runs per utterance | False alarms (v1 vs v1) | Regression caught (v1 vs v2) |
|---|---|---|
| 5 | 2/30 | 8/30 |
| 10 | 2/30 | 21/30 |
| 20 | 0/30 | 27/30 |

20 runs were chosen from this table, and the gates file was updated before the reported results above were
produced. At 5 runs the test misses most real regressions; at 10 it still raises occasional false alarms.

## Tests and CI

- `tests_voice/test_voiceqa.py` (20 tests):
  - word error rate and tool-call equality;
  - ASR determinism per seed, and more errors in noise;
  - outcome classification;
  - agent parsing, clarifying instead of guessing, always handing off allergy questions, non-determinism;
  - dataset labels, and gates hashing;
  - baseline passes, update fails the wrong-action gate;
  - no false alarm on noise, the regression is found in the quantity slice only, and small slices get no verdict;
  - the CLI writes reports carrying the gates hash.
- CI job `voice-agent`:
  - the baseline must pass every gate;
  - the comparison must exit with code 3 (regression found). Any other result fails the build, so the method itself is
    regression-tested;
  - reports are uploaded as artifacts.

## Limits and next steps

- **The speech layer is simulated.** No audio is processed. `SimulatedASR` injects word errors at controlled rates
  by word type (number, menu item, other), condition (noisy ×2.2) and version, with realistic confusions. The
  numbers show the method working; they say nothing about any real speech product.
- **The agent is a rule-based baseline**, not a language model.
- **Small, author-labelled set.** 66 utterances, one accent (none), one domain.
- **Next step: real audio.**
  - Record or synthesise the 43 scripts (several voices, background noise), and fill the `audio` field.
  - Implement the `ASR` protocol against a speech-to-text API, and implement `VoiceAgent` with an LLM that calls
    the same tools.
  - The dataset format, gates, comparison and CI job stay unchanged.
- **Not covered:** latency and barge-in (interrupting the agent), text-to-speech quality, multi-turn dialogue
  state. These are the next dimensions to add for a production voice agent.
