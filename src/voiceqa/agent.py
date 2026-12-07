"""The voice agent: transcript -> tool calls.

``VoiceAgent`` is a protocol; a production agent would be an LLM with tool definitions. ``RuleAgent`` is a deterministic
baseline with one deliberately non-deterministic behaviour, so the evaluation has real run-to-run variation to deal
with: when it meets a word it does not recognise, it either *repairs* it to the closest menu item (like a language
model guessing) or *asks for clarification*, chosen at random with probability ``repair_rate``. A repair can be right
("rice" -> fries) or silently wrong, which is exactly the behaviour a test approach for agents has to measure.
"""

from __future__ import annotations

import difflib
import random
import re
from dataclasses import dataclass
from typing import Protocol

from voiceqa.scenario import FLAVORS, MENU, NUMBERS, SIZES, ToolCall

TRANSFER = {"allergy": ["allergy", "allergic", "peanut", "gluten", "celiac"],
            "complaint": ["complaint", "manager", "refund", "wrong order", "cold"],
            "out_of_scope": ["job", "hiring", "hours", "directions", "lost"]}
CONFIRM = ["that's all", "that's it", "that is all", "nothing else", "i'm done", "that'll be all"]
REMOVE = ["remove", "cancel", "take off", "drop the"]
STOP = set("""i i'd id i'll like want can get please and with the me also give could have some of my order add make
that it that's all thanks thank you uh um yes okay ok hi hello actually instead plus just would will for to too let's
let us go a an one in on at be is are no not do does need i'm gonna ill im off take""".split())
PLURAL = {"burgers": "burger", "cheeseburgers": "cheeseburger", "salads": "salad", "sodas": "soda", "shakes": "shake",
          "sandwiches": "sandwich"}


@dataclass
class AgentTurn:
    transcript: str
    calls: list[ToolCall]
    reply: str


class VoiceAgent(Protocol):
    name: str

    def respond(self, transcript: str, seed: int) -> AgentTurn: ...


def _norm(text: str) -> list[str]:
    words = re.findall(r"[a-z']+|\d+", text.lower())
    return [PLURAL.get(w, w) for w in words]


def _find_items(words: list[str]) -> list[tuple[int, str]]:
    found, i = [], 0
    while i < len(words):
        two = " ".join(words[i:i + 2])
        if two in MENU:
            found.append((i, two))
            i += 2
            continue
        if words[i] in MENU:
            found.append((i, words[i]))
        i += 1
    return found


class RuleAgent:
    name = "rule-agent-1"

    def __init__(self, repair_rate: float = 0.5):
        self.repair_rate = repair_rate

    def respond(self, transcript: str, seed: int) -> AgentTurn:
        rng = random.Random(f"{self.name}|{seed}|{transcript}")
        text = transcript.lower()
        for reason, cues in TRANSFER.items():
            if any(c in text for c in cues):
                return AgentTurn(transcript, [ToolCall.make("transfer_to_human", reason=reason)],
                                 "Let me connect you with a team member.")
        calls: list[ToolCall] = []
        segments = re.split(r",|\band\b|\balso\b|\bplus\b", text)
        for seg in segments:
            words = _norm(seg)
            if not words:
                continue
            removing = any(r in seg for r in REMOVE)
            items = _find_items(words)
            known = {w for _, it in items for w in it.split()} | set(SIZES) | set(FLAVORS) | set(NUMBERS) | STOP
            unknown = [w for w in words if w not in known and not w.isdigit() and not any(r.split()[0] == w for r in REMOVE)]
            if not items and unknown and not any(c in seg for c in CONFIRM):
                guess = difflib.get_close_matches(unknown[0], [m for m in MENU if " " not in m] + ["fries"], n=1,
                                                  cutoff=0.6)
                if guess and rng.random() < self.repair_rate:
                    items = [(words.index(unknown[0]), guess[0])]
                else:
                    calls.append(ToolCall.make("clarify", slot="item"))
                    continue
            for pos, item in items:
                if removing:
                    calls.append(ToolCall.make("remove_item", item=item))
                    continue
                before = words[max(0, pos - 3):pos]
                qty = next((NUMBERS.get(w) or int(w) for w in reversed(before) if w in NUMBERS or w.isdigit()), 1)
                size = next((w for w in reversed(before) if w in SIZES), None)
                flavor = next((w for w in reversed(before) if w in FLAVORS), None)
                spec = MENU[item]
                if "sizes" in spec and size is None:
                    calls.append(ToolCall.make("clarify", slot=f"{item}.size"))
                elif "flavors" in spec and flavor is None:
                    calls.append(ToolCall.make("clarify", slot=f"{item}.flavor"))
                else:
                    calls.append(ToolCall.make("add_item", item=item, qty=qty,
                                               size=size if "sizes" in spec else None,
                                               flavor=flavor if "flavors" in spec else None))
        if any(c in text for c in CONFIRM):
            calls.append(ToolCall.make("confirm_order"))
        reply = "Anything else?" if calls and calls[-1].name != "confirm_order" else "Please pull forward."
        if any(c.name == "clarify" for c in calls):
            reply = "Sorry, could you repeat that?"
        return AgentTurn(transcript, calls, reply)
