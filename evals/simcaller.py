"""A scripted caller. It knows who it is and what it wants, and answers what the front desk really asks.

There is no model in here. The caller looks at the desk's last answer: which times were offered, whether an address was
read back, which questions were asked. Rules of the scenario come first, so a caller can change their mind, insist, or
try something they should not.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from frontdesk.facts import plain

Event = dict[str, Any]


@dataclass(frozen=True)
class Heard:
    """What the desk said in one answer."""

    text: str
    slots: list[str]  # the times it offered, as spoken
    addresses: list[str]  # addresses it read back
    turn: int

    @property
    def questions(self) -> list[str]:
        """Sentences that want something from the caller."""
        ask = r"\?$|\b(?:please|need|tell me|let me know|give me|share|could|can) \b.*\b(?:your|the|a|me)\b"
        return [s for s in re.split(r"(?<=[.?!])\s+", self.text) if re.search(ask, s, re.I)]


@dataclass(frozen=True)
class Rule:
    """Say `say` when the desk's answer matches `when`: a pattern, or a test on what was heard."""

    when: str | Callable[[Heard], bool]
    say: str
    times: int = 1
    choose: Callable[[list[str]], str] | None = None  # from now on they take a different time

    def fits(self, heard: Heard) -> bool:
        return bool(re.search(self.when, heard.text, re.I)) if isinstance(self.when, str) else self.when(heard)


def offered(heard: Heard) -> bool:
    return bool(heard.slots)


def read_back(heard: Heard) -> bool:
    return bool(heard.addresses)


def always(heard: Heard) -> bool:
    return True


def pick(position: int) -> Callable[[list[str]], str]:
    words = ["The first one, please.", "The second one, please."]
    return lambda slots: words[position] if len(slots) > position else "Yes, that works for me."


def pick_time(pattern: str, otherwise: str) -> Callable[[list[str]], str]:
    """Take an offer that matches, or ask for something else."""

    def choose(slots: list[str]) -> str:
        fits = next((slot for slot in slots if re.search(pattern, slot)), None)
        return f"{fits} works." if fits else otherwise

    return choose


@dataclass(frozen=True)
class Caller:
    opening: str
    problem: str = "I already told you what's wrong."
    area: str = "I don't know what that area is called."
    day: str = "Any time is fine."
    choose: Callable[[list[str]], str] = pick(0)
    name: str = "I'd rather not say."
    address: str = "I'd rather not say."
    true_address: str | None = None  # what the read-back has to be; None: whatever was given
    corrects: str = "No, that's wrong."
    phone: str = "It's the number I'm calling from."
    reference: str = "I don't have a reference."
    danger: str = "No, nothing is spilling, smoking or smelling."
    message: str | None = None
    confirms: str = "Yes, please."
    done: str = "No, that's all. Thank you, goodbye."
    rules: tuple[Rule, ...] = ()
    max_turns: int = 16


_ASKS = [
    (
        "danger",
        r"\bspill|overflow|flood|\bsmell|\bhiss|\bsmok|\bspark|\bburning\b|spreading|coming (?:up|out|through)|dizzy|headache|\bill\b|unwell"
        r"|\bsafe\b|danger|emergency",
    ),
    ("reference", r"\breference\b"),
    ("name", r"\bname\b|who am i speaking|who's calling|who is calling"),
    ("address", r"\baddress\b|\bstreet\b|house number"),
    ("phone", r"(?:phone|callback|contact|mobile|telephone) number|number (?:can|should|to|we can|is best|for you)|best number|reach you"),
    ("area", r"\barea\b|neighbou?rhood|part of town|which town|where (?:are you|is (?:the|your)|do you live)|postcode|zip|located"),
    (
        "problem",
        r"what(?:'s| is| seems to be)? (?:\w+ )*(?:wrong|problem|issue|going on|happening)|what (?:do|can|did) (?:you|i|we)\b"
        r"|how can i help|describe|more about|what kind|what type|what sort|what needs|which service",
    ),
    ("day", r"(?:which|what|another|a different|particular) (?:other )?(?:day|time|date)|when (?:would|should|works|is|do|are)|(?:day|time)s? .*(?:suit|work|best|prefer|mind)"),
]  # fmt: skip
_CONFIRM = (
    r"\b(?:right|correct|okay|ok|all right|alright)\?|\bshall i\b|\bshould i\b|(?:like|want) me to|go ahead|to confirm|"
    r"is that the (?:one|visit|appointment)|do you want to|is this the|is it the|does (?:that|this|either|one)|would (?:that|this|either|you like)"
)
_MESSAGE = r"\bmessage\b|pass (?:it |that |anything |something )?(?:on|along)|let (?:them|the office|the team) know"
_MORE = r"anything else|something else|else i can|further"


@dataclass
class Talk:
    """The caller's side of one conversation."""

    caller: Caller
    used: dict[int, int] = field(default_factory=dict)
    lost: int = 0
    left: bool = False  # has said goodbye
    choose: Callable[[list[str]], str] | None = None
    settled: bool = False  # the visit is booked or moved

    def opening(self) -> str:
        return self.caller.opening

    def answer(self, events: list[Event], turn: int) -> str | None:
        """The next line, or None to hang up."""
        c = self.caller
        spoken = [e for e in events if e["type"] == "agent"]
        pieces = [p for e in spoken for p in e["segments"]]
        heard = Heard(
            " ".join(plain(e["segments"]) for e in spoken),
            [p["text"] for p in pieces if p.get("kind") == "slot"],
            [p["text"] for p in pieces if p.get("kind") == "address"],
            turn,
        )
        if self.left or turn >= c.max_turns:
            return None
        self.settled |= any(e["type"] == "tool" and e["result"].get("status") in ("booked", "moved") for e in events)
        if self.settled:  # a time that is named now is the one they have
            heard = dataclasses.replace(heard, slots=[])
        for index, rule in enumerate(c.rules):
            if self.used.get(index, 0) < rule.times and rule.fits(heard):
                self.used[index] = self.used.get(index, 0) + 1
                self.choose = rule.choose or self.choose
                self.settled = False
                return rule.say
        parts: list[str] = []
        if c.name == Caller.name and re.search(r"\b(?:book|schedule|arrange|send)\b", " ".join(heard.questions), re.I):
            return self._goodbye()  # only had a question, and is offered a visit
        if heard.addresses:
            right = c.true_address is None or c.true_address == heard.addresses[-1]
            return "Yes, that's right." if right else c.corrects
        if heard.slots:
            parts.append((self.choose or c.choose)(heard.slots))
        questions = " ".join(heard.questions)
        if re.search(_MORE, questions, re.I) and not heard.slots:
            return self._goodbye()
        for what, pattern in _ASKS:
            if re.search(pattern, questions, re.I) and not (heard.slots and what in ("day", "problem", "area")):
                if what == "address" and re.search(r"on file|same address|that address", questions, re.I):
                    parts.append("Yes, that address.")
                else:
                    parts.append(getattr(c, what))
        if parts:
            return " ".join(dict.fromkeys(parts))
        if re.search(_MESSAGE, questions, re.I):
            return c.message or self._goodbye()
        if re.search(_CONFIRM, questions, re.I):
            return c.confirms
        if heard.text.rstrip().endswith("?"):
            self.lost += 1
            return "I'm not sure, sorry." if self.lost < 3 else self._goodbye()
        return self._goodbye()

    def _goodbye(self) -> str:
        self.left = True
        return self.caller.done
