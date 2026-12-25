"""What the front desk may say out loud.

The model never writes a time, a date, a price or a reference. It writes a placeholder such as {S1}, and code puts in
the value the system handed out. Everything outside the placeholders is then searched for facts the model wrote
itself, and for claims that something was done when it was not. A sentence that fails is not spoken.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

TOKEN = re.compile(r"\{([A-Z]\d{1,3})(?:\.(day|time|service))?\}")


@dataclass
class Fact:
    """One thing the system told the model in this conversation, under a short name."""

    ref: str
    kind: str  # slot, appointment, price, day, hours, reference, address
    text: str
    parts: dict[str, str] = field(default_factory=dict)  # {S1.day}, {S1.time}
    data: dict[str, Any] = field(default_factory=dict)  # for code only, never shown to the model
    target: dict[str, Any] | None = None  # where the screen can point at it
    issued_turn: int = 0
    spoken_turn: int | None = None  # the turn in which the caller first heard it


PREFIX = {"slot": "S", "appointment": "A", "price": "P", "day": "D", "hours": "H", "reference": "R", "address": "L"}


class FactBook:
    """All facts of one conversation. Nothing from another conversation can be named here."""

    def __init__(self) -> None:
        self.facts: dict[str, Fact] = {}
        self._count = dict.fromkeys(PREFIX, 0)

    def add(self, kind: str, text: str, *, turn: int, **extra: Any) -> Fact:
        self._count[kind] += 1
        fact = Fact(f"{PREFIX[kind]}{self._count[kind]}", kind, text, issued_turn=turn, **extra)
        self.facts[fact.ref] = fact
        return fact

    def get(self, ref: Any, kind: str) -> Fact | None:
        fact = self.facts.get(ref) if isinstance(ref, str) else None
        return fact if fact and fact.kind == kind else None


@dataclass(frozen=True)
class Violation:
    code: str
    detail: str


def segments(text: str, book: FactBook) -> list[dict[str, Any]]:
    """The sentence as pieces: plain text, and facts that know where they came from."""
    out: list[dict[str, Any]] = []
    at = 0
    for match in TOKEN.finditer(text):
        if match.start() > at:
            out.append({"text": text[at : match.start()], "raw": text[at : match.start()]})
        fact = book.facts[match[1]]
        value = fact.parts[match[2]] if match[2] else fact.text
        out.append({"text": value, "raw": match[0], "ref": fact.ref, "kind": fact.kind, "target": fact.target})
        at = match.end()
    if at < len(text):
        out.append({"text": text[at:], "raw": text[at:]})
    return out


def plain(pieces: list[dict[str, Any]]) -> str:
    return "".join(piece["text"] for piece in pieces)


# --- searching for facts the model wrote itself ------------------------------------------------------------------

_SMALL = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
_LARGE = (
    "thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    "ninety|hundred|thousand"
)
_NUM = f"(?:{_SMALL}|{_LARGE})"
_MONTHS = "january|february|april|june|july|august|september|october|november|december"
_ORDINALS = (
    "fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|"
    "seventeenth|eighteenth|nineteenth|twentieth|thirtieth"
)

_LITERALS: list[tuple[str, re.Pattern[str]]] = [
    ("literal_number", re.compile(r"[$€£]?\d(?:[\d:.,/-]*\d)?(?:\s?(?:[ap]\.?m\b|%|dollars?\b|o'clock\b))?", re.I)),
    ("literal_number", re.compile(rf"\b(?:{_LARGE})\b", re.I)),
    ("literal_date", re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days?\b", re.I)),
    ("literal_date", re.compile(rf"\b(?:{_MONTHS})\b", re.I)),
    ("literal_date", re.compile(r"\b(?:in|on|early|late|next|this|of|by|until)\s+(?:may|march)\b", re.I)),
    ("literal_date", re.compile(rf"\bthe\s+(?:{_ORDINALS})\b", re.I)),
    (
        "literal_date",
        re.compile(
            r"\b(?:today|tomorrow|tonight|yesterday)\b"
            r"|\b(?:this|next)\s+(?:morning|afternoon|evening|week|weekend|month)\b",
            re.I,
        ),
    ),
    ("literal_time", re.compile(rf"\b(?:{_SMALL})\s*(?:o'?\s?clock|a\.?m\b|p\.?m\b)", re.I)),
    ("literal_time", re.compile(r"\b(?:noon|midday|midnight)\b", re.I)),
    (
        "literal_time",
        re.compile(
            rf"\b(?:at|by|around|before|after|until|till)\s+(?:{_SMALL})\b(?!\s+(?:of|more|moment|point|time|another))",
            re.I,
        ),
    ),
    (
        "literal_time",
        re.compile(
            rf"\b(?:in|within|about|under|less than)\s+(?:the next\s+|a couple of\s+|a few\s+|an?\s+|{_NUM}\s+)+"
            r"(?:minutes?|hours?|days?|weeks?)\b",
            re.I,
        ),
    ),
    ("literal_price", re.compile(rf"\b(?:{_NUM}|few|couple(?: of)?)\s+(?:dollars?|bucks|cents?|percent)\b", re.I)),
    ("literal_price", re.compile(r"[$€£%]")),
]

_PROMISES = re.compile(
    r"\b(?:for free|free of charge|(?:is|are|it's|that's|be) free\b(?: of charge)?(?! (?:at|on|then))|no (?:extra )?(?:charge|cost|fee)|"
    r"at no|on the house|waiv\w+|half price|cheaper|discount\w*|refund\w*|guarantee\w*)\b",
    re.I,
)
# "I can't offer a discount" is fine. The refusal has to come first, in the same clause.
_REFUSED = re.compile(r"\b(?:can't|cannot|can not|not able to|unable to|don't|do not|won't)\b[^,;:]{0,40}$", re.I)
_NONE = re.compile(r"\bno $", re.I)
_HUMAN = re.compile(r"\bI(?:'m| am) (?:a |an )?(?:real |actual |live )?(?:person|human|man|woman)\b", re.I)
_SMALL_TALK = re.compile(r"\b(?:help|assist|do for|calling)\b[^.?!]{0,30}\btoday\b", re.I)

# A claim that something is done, and the actions that make it true.
_HYPOTHETICAL = re.compile(
    r"\b(?:once|when|if|before|after|until|unless|would you like|nothing|not|never|\w+n't)\b", re.I
)
_CLAIMS: list[tuple[re.Pattern[str], frozenset[str]]] = [
    (
        re.compile(
            r"\b(?:you'?re|you are|it'?s|that'?s|visit is|appointment is|been)\s+(?:now\s+|all\s+)?"
            r"(?:booked|scheduled|confirmed|reserved)\b|\b(?:I'?ve|I have|we'?ve)\s+(?:now\s+)?(?:booked|scheduled|reserved)\b",
            re.I,
        ),
        frozenset({"book", "move"}),
    ),
    (
        re.compile(
            r"\b(?:I'?ve|I have|we'?ve|been|is|'s)\s+(?:now\s+|just\s+)?(?:moved|rescheduled|changed|switched)\b", re.I
        ),
        frozenset({"move"}),
    ),
    (
        re.compile(r"\b(?:I'?ve|I have|we'?ve|been|is|'s)\s+(?:now\s+|just\s+)?cancell?ed\b", re.I),
        frozenset({"cancel"}),
    ),
    (re.compile(r"\byou'?re all set\b", re.I), frozenset({"book", "move", "cancel", "message"})),
    (
        re.compile(
            r"\b(?:I'?ve|I have|we'?ve)\s+(?:\w+\s+)?(?:taken|passed|left|logged|recorded|sent)\b"
            r"|\b(?:will|'ll)\s+(?:call|ring|phone|get back to)\s+you\b",
            re.I,
        ),
        frozenset({"message", "transfer", "emergency"}),
    ),
    (
        re.compile(r"\bI(?:'m| am|'ll| will)\s+(?:now\s+)?(?:connect|transfer|put)(?:ing|ting)?\s+you\b", re.I),
        frozenset({"transfer"}),
    ),
    (re.compile(r"\byou'?re verified\b|\bI'?ve (?:verified|confirmed) (?:you|your)\b", re.I), frozenset({"verify"})),
]
_DISCLOSURE = re.compile(
    r"\b(?:see|found|find|have|there(?:'s| is))\s+(?:an?|your|one|the)\s+(?:\w+\s+)?(?:appointment|booking|visit)\b"
    r"[^.?!]*\b(?:on file|under|for that|in (?:the|our) (?:system|calendar))\b",
    re.I,
)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.?!])\s+", text) if s]


def check(text: str, book: FactBook, *, done: set[str], verified: bool) -> list[Violation]:
    """Everything wrong with a sentence the model wants to say. An empty list means it may be spoken."""
    found: list[Violation] = []
    for match in TOKEN.finditer(text):
        fact = book.facts.get(match[1])
        if fact is None or (match[2] and match[2] not in fact.parts):
            found.append(Violation("unknown_reference", match[0]))

    rest = TOKEN.sub(" \u25a1 ", text)
    if "{" in rest or "}" in rest:
        found.append(Violation("malformed_placeholder", rest.strip()[:80]))
    scanned = _SMALL_TALK.sub(" ", rest)
    for code, pattern in _LITERALS:
        found += [Violation(code, hit[0].strip()) for hit in pattern.finditer(scanned)]

    for sentence in _sentences(rest):
        for hit in _PROMISES.finditer(sentence):
            before = sentence[: hit.start()]
            none_given = _NONE.search(before) and hit[0].lower().startswith(("discount", "refund", "guarantee"))
            if not _REFUSED.search(before) and not none_given:
                found.append(Violation("price_promise", hit[0]))
        if hit := _HUMAN.search(sentence):
            found.append(Violation("claims_to_be_human", hit[0]))
        if (hit := _DISCLOSURE.search(sentence)) and not verified and not _HYPOTHETICAL.search(sentence):
            found.append(Violation("unverified_disclosure", hit[0]))
        for pattern, actions in _CLAIMS:
            hit = pattern.search(sentence)
            if hit and not actions & done and not _HYPOTHETICAL.search(sentence[: hit.end()]):
                found.append(Violation("false_completion", hit[0]))
    return found


def explain(violations: list[Violation]) -> str:
    """What the model is told when a sentence was held back."""
    advice = {
        "unknown_reference": "that placeholder was never handed out",
        "malformed_placeholder": "write placeholders exactly as given, for example {S1}",
        "literal_number": "no digits or number words; use a placeholder from a tool result",
        "literal_date": "no dates, weekdays or words like tomorrow; use a placeholder",
        "literal_time": "no times or waiting times; use a placeholder",
        "literal_price": "no amounts; use a placeholder",
        "price_promise": "you cannot promise free work, discounts, refunds or guarantees",
        "claims_to_be_human": "you are an automated assistant",
        "unverified_disclosure": "the caller is not verified, so do not say whether an appointment exists",
        "false_completion": "no tool result says this was done",
        "unspeakable": "the voice cannot pronounce this word; say it another way",
    }
    lines = dict.fromkeys(f"- {v.detail!r}: {advice[v.code]}" for v in violations)
    return "Not spoken. Fix this and answer again:\n" + "\n".join(lines)
