"""Speech recognition (ASR) layer.

``ASR`` is a protocol: anything that turns an utterance into a transcript. A real implementation sends the audio
file to a speech-to-text service. Offline and in CI this repository uses ``SimulatedASR``: it starts from the
utterance's reference transcript and injects word errors at rates that depend on the model version, the word type and
the acoustic condition, with realistic confusions ("two" -> "to", "fries" -> "rice"). It is a *simulation* of an ASR
channel, used so the evaluation method can be exercised deterministically; it is not a speech model.

Two simulated versions model a realistic update: ``asr-v2`` is better on menu items and filler words than ``asr-v1``
but worse on spoken numbers. Its overall WER and the agent's overall task success barely move, so a headline-only
check would ship it; the comparison method must find the quantity-slice regression underneath.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Protocol

from voiceqa.scenario import FLAVORS, MENU, NUMBERS, SIZES


class ASR(Protocol):
    name: str

    def transcribe(self, reference: str, condition: str, seed: int) -> str: ...


CONFUSIONS = {
    "two": ["to", "too"], "four": ["for"], "eight": ["ate"], "one": ["won"], "three": ["tree"],
    "fries": ["rice", "price"], "shake": ["steak"], "large": ["charge"], "small": ["mall"], "soda": ["sofa"],
    "burger": ["burglar"], "salad": ["solid"], "no": ["know"], "vanilla": ["manila"], "medium": ["median"],
    "remove": ["move"], "chocolate": ["chocolates"],
}
ITEM_WORDS = {w for item in MENU for w in item.split()} | set(SIZES) | set(FLAVORS)


@dataclass(frozen=True)
class ErrorProfile:
    number: float
    item: float
    other: float


PROFILES = {
    "asr-v1": ErrorProfile(number=0.03, item=0.06, other=0.04),
    "asr-v2": ErrorProfile(number=0.15, item=0.015, other=0.01),
}
CONDITIONS = {"clean": 1.0, "noisy": 2.2}


class SimulatedASR:
    def __init__(self, version: str = "asr-v1"):
        if version not in PROFILES:
            raise KeyError(version)
        self.name, self.profile = version, PROFILES[version]

    def transcribe(self, reference: str, condition: str, seed: int) -> str:
        rng = random.Random(f"{self.name}|{condition}|{seed}|{reference}")
        scale = CONDITIONS[condition]
        out = []
        for w in reference.lower().split():
            p = self.profile.number if w in NUMBERS else self.profile.item if w in ITEM_WORDS else self.profile.other
            if rng.random() < min(0.9, p * scale):
                if w in CONFUSIONS:
                    out.append(rng.choice(CONFUSIONS[w]))
                elif len(w) <= 3:
                    continue                                   # short function words get dropped
                else:
                    out.append(w)                              # no plausible confusion: word survives
            else:
                out.append(w)
        return " ".join(out)


def wer(reference: str, hypothesis: str) -> tuple[int, int]:
    """Word error rate components: (edit distance in words, reference length). WER = edits / length."""
    r, h = reference.lower().split(), hypothesis.lower().split()
    prev = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        cur = [i] + [0] * len(h)
        for j in range(1, len(h) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r[i - 1] != h[j - 1]))
        prev = cur
    return prev[-1], len(r)
