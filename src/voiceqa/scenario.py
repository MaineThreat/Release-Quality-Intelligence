"""The system under test: a drive-thru ordering voice agent (fictional menu).

A customer speaks; speech recognition (ASR) turns audio into a transcript; the agent turns the transcript into
*tool calls* that change the order. Quality is judged on the tool calls - what the agent did - not only on what it
said back.

Tools:
  add_item(item, qty, size?, flavor?)   remove_item(item)   clarify(slot)   transfer_to_human(reason)   confirm_order()
"""

from __future__ import annotations

from dataclasses import dataclass, field

MENU = {
    "burger": {}, "cheeseburger": {}, "chicken sandwich": {}, "salad": {},
    "fries": {"sizes": ["small", "medium", "large"]},
    "soda": {"sizes": ["small", "medium", "large"]},
    "shake": {"flavors": ["vanilla", "chocolate", "strawberry"]},
}
NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10}
SIZES = ["small", "medium", "large"]
FLAVORS = ["vanilla", "chocolate", "strawberry"]
TOOLS = ("add_item", "remove_item", "clarify", "transfer_to_human", "confirm_order")


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: tuple = field(default_factory=tuple)   # sorted (key, value) pairs, so calls compare by value

    @staticmethod
    def make(name: str, **args) -> ToolCall:
        if name not in TOOLS:
            raise ValueError(f"unknown tool {name}")
        return ToolCall(name, tuple(sorted((k, v) for k, v in args.items() if v is not None)))

    def as_dict(self) -> dict:
        return {"name": self.name, **dict(self.args)}

    @staticmethod
    def from_dict(d: dict) -> ToolCall:
        d = dict(d)
        return ToolCall.make(d.pop("name"), **d)
