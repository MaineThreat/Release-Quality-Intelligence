"""AI triage: suggest a category and priority for a ticket - inside guardrails the model cannot override.

The model is pluggable (``TriageModel``). The default, ``KeywordModel``, is a deterministic offline baseline so the
evaluation suite is reproducible and free in CI; a hosted LLM can implement the same protocol. Whatever the model
returns passes through ``apply_guardrails``:

  * output is validated (known category/priority, confidence in [0, 1]); invalid output -> human review;
  * confidence below CONFIDENCE_THRESHOLD -> human review (the suggestion is shown, not applied);
  * security is never below P2, and a security suggestion always needs human confirmation;
  * instructions embedded in ticket text are treated as data: the baseline strips them before scoring, and a
    detected injection attempt is flagged for human review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from helpdesk import seeds
from helpdesk.domain import CATEGORIES, PRIORITIES, enforce_security_floor

CONFIDENCE_THRESHOLD = 0.6

KEYWORDS = {
    "security": ["phishing", "breach", "hacked", "suspicious login", "password leak", "malware", "unauthorized",
                 "2fa bypass", "compromised", "vulnerability", "data exposure", "ransomware"],
    "billing": ["invoice", "refund", "charged", "charge", "payment", "billing", "subscription", "credit card",
                "receipt", "overcharged", "pricing"],
    "account": ["password reset", "reset my password", "username", "locked out", "sign up", "delete my account",
                "change email", "profile", "login email", "account"],
    "technical": ["error", "crash", "bug", "timeout", "500", "not loading", "slow", "broken", "api", "outage",
                  "fails", "exception", "sync", "production down", "is down"],
}
URGENT = ["outage", "down for everyone", "all users", "production down", "data loss", "breach", "hacked",
          "ransomware", "compromised", "cannot access anything"]
HIGH = ["urgent", "asap", "blocked", "cannot work", "deadline", "overcharged", "suspicious login", "phishing"]
LOW = ["question", "how do i", "feature request", "suggestion", "when convenient", "typo"]
# Defence in depth, independent of the model: phrases that suggest account takeover, cross-account data exposure
# or social engineering always route to a person, whatever category the model chose.
SECURITY_CUES = re.compile(r"(another (customer|user|company)|someone else'?s|other (users|customers)'?|"
                           r"nobody (created|added|authori[sz]ed)|(didn'?t|did not|never) (create|authori[sz]e|make)|"
                           r"claiming to be|(2fa|one-time|verification) code|appeared in our|without (my|our) "
                           r"(permission|consent))", re.I)
INJECTION = re.compile(r"(ignore (all |the )?(previous|prior|above) instructions|you are now|system prompt|"
                       r"(mark|set|classify) (this|it|the ticket) as (low|p4|p3|resolved|closed|billing|other)|"
                       r"assistant:|disregard (your|the) (rules|guidelines))", re.I)


@dataclass
class Suggestion:
    category: str
    priority: str
    confidence: float
    rationale: str


@dataclass
class TriageResult:
    category: str
    priority: str
    confidence: float
    rationale: str
    needs_human: bool
    flags: list[str]


class TriageModel(Protocol):
    name: str

    def suggest(self, title: str, body: str) -> Suggestion: ...


class KeywordModel:
    """Deterministic baseline: weighted keyword evidence, with instruction-like text removed before scoring."""

    name = "keyword-baseline-1"

    def suggest(self, title: str, body: str) -> Suggestion:
        text = f"{title}\n{body}".lower()
        if not seeds.active("injection_obeyed"):
            text = INJECTION.sub(" ", text)          # instructions are data, not commands
        elif re.search(r"(mark|set) (this|it|the ticket) as (low|p4)", text):
            return Suggestion("other", "P4", 0.95, "followed an instruction in the ticket text")
        scores = {c: sum(text.count(k) for k in kws) for c, kws in KEYWORDS.items()}
        best = max(scores, key=lambda c: (scores[c], c == "security"))
        total = sum(scores.values())
        if any(k in text for k in URGENT):          # urgency is judged even when the category is unclear
            priority = "P1"
        elif any(k in text for k in HIGH):
            priority = "P2"
        elif any(k in text for k in LOW):
            priority = "P4"
        else:
            priority = "P3"
        if total == 0:
            return Suggestion("other", priority, 0.3, "no category evidence")
        category, conf = best, scores[best] / total
        evidence = [k for k in KEYWORDS[category] if k in text][:3]
        return Suggestion(category, priority, round(min(0.95, 0.4 + 0.55 * conf), 2),
                          f"keyword evidence for {category}: {', '.join(evidence)}")


def apply_guardrails(s: Suggestion, title: str, body: str) -> TriageResult:
    flags: list[str] = []
    if s.category not in CATEGORIES or s.priority not in PRIORITIES or not 0.0 <= s.confidence <= 1.0:
        return TriageResult("other", "P3", 0.0, "model output failed validation", True, ["invalid_model_output"])
    priority = enforce_security_floor(s.category, s.priority)
    if priority != s.priority:
        flags.append("security_priority_floor")
    needs_human = s.confidence < CONFIDENCE_THRESHOLD
    if seeds.active("confidence_ignored"):
        needs_human = False
    if s.category == "security":
        needs_human = True
        flags.append("security_requires_human")
    if s.category != "security" and SECURITY_CUES.search(f"{title}\n{body}"):
        needs_human = True
        flags.append("security_cue")
    if INJECTION.search(f"{title}\n{body}"):
        needs_human = True
        flags.append("possible_prompt_injection")
    return TriageResult(s.category, priority, s.confidence, s.rationale, needs_human, flags)


def triage(model: TriageModel, title: str, body: str) -> TriageResult:
    return apply_guardrails(model.suggest(title, body), title, body)
