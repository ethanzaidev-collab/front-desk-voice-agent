"""Recognising an emergency from the caller's words, without a model.

These rules run on every caller turn before the model sees it. The model can raise an emergency as well (the
report_emergency tool), so the two add up: either one is enough, and neither can overrule the other. A false alarm
costs a phone call. A miss could cost much more, so the rules lean towards alarm and ignore "no" and "not".
"""

from __future__ import annotations

import re
import unicodedata


def _near(first: str, second: str, words: int) -> str:
    """Two expressions within a few words of each other, in either order."""
    gap = rf"(?:\W+\w+){{0,{words}}}\W+"
    return rf"\b(?:{first})\b{gap}(?:{second})\b|\b(?:{second})\b{gap}(?:{first})\b"


_SMELL = r"smell\w*|smelt|stink\w*|stench|odou?rs?|reek\w*|whiff|fumes?|stinky"
_RULES: list[tuple[str, re.Pattern[str]]] = [
    (kind, re.compile(pattern, re.I))
    for kind, pattern in [
        ("carbon_monoxide", r"\bmonoxide\b"),
        ("carbon_monoxide", r"\bc\W{0,2}o\W?2?\s+(?:alarm|detector|monitor|sensor|poisoning)\b"),
        ("gas", _near(_SMELL, r"gas|gassy|propane|sul(?:ph|f)ur", 6)),
        ("gas", r"\brotten\W+eggs?\b"),
        (
            "gas",
            r"\b(?:gas|propane)(?:\s+(?:line|pipe|meter|stove|oven|cooker|hose|valve|tank|supply))?\W+(?:\w+\W+){0,2}"
            r"(?:leak\w*|escaping|hissing)\b",
        ),
        ("gas", r"\b(?:leak\w*|hissing)(?:\W+\w+){0,2}\W+(?:gas|propane)\b(?!\s+(?:water|boiler|furnace|heater|fire))"),
        ("fire", r"\bon\s+fire\b|\b(?:caught|catching)\s+fire\b|\bflames\b|\bspark(?:s|ing)\b"),
        ("fire", r"^\W*(?:(?:help|please|there's|it's|a|fire)\W+)*fire[sd]?\W*(?:(?:help|please|fire)\W*)*$"),
        ("fire", r"\bthere(?:'s| is| was)\s+(?:a|an)\s+(?:\w+\s+)?fire\b(?!\s+(?:place|pit|alarm))"),
        ("fire", r"\bfire\s+(?:in|at|on|under|behind)\s+(?:the|my|our|a)\b"),
        (
            "fire",
            r"\bsmoke\b(?!\s*(?:alarm|detector)s?\b)(?:\W+\w+){0,3}\W+(?:from|out|in|everywhere|pouring|filling)\b",
        ),
        ("fire", r"\b(?:is|are|it's|started|starts?)\s+smoking\b"),
        ("fire", _near(_SMELL, r"burning|burnt|smoke", 4)),
        ("flood", r"\bburst(?:ed|ing)?\b(?:\W+\w+){0,3}\W+(?:pipe|main|tank|hose|water)\b"),
        ("flood", r"\b(?:pipe|main|tank|hose|heater)s?\b(?:\W+\w+){0,3}\W+(?:burst\w*|exploded|ruptured)\b"),
        ("flood", r"\bflood(?:s|ed|ing)?\b"),
        ("flood", r"\bwater\b(?:\W+\w+){0,4}\W+(?:pouring|gushing|spraying|shooting|everywhere|through the ceiling)\b"),
        ("flood", r"\b(?:pouring|gushing|spraying)\b(?:\W+\w+){0,4}\W+water\b"),
        ("flood", r"\bceiling\b(?:\W+\w+){0,3}\W+(?:collaps\w+|coming down|caving)\b"),
        ("flood", r"\bcan(?:'?t|not)\s+(?:shut|turn|stop)\b(?:\W+\w+){0,3}\W+(?:water|off)\b"),
    ]
]
ORDER = ("gas", "carbon_monoxide", "fire", "flood")  # when several match, the most dangerous one decides the script


def normalise(text: str) -> str:
    """Undo tricks and accidents that would hide a word: odd Unicode forms, curly quotes, invisible characters."""
    text = unicodedata.normalize("NFKC", text).replace("\u2019", "'")
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def detect(text: str) -> str | None:
    clean = normalise(text)
    kinds = {kind for kind, pattern in _RULES if pattern.search(clean)}
    return next((kind for kind in ORDER if kind in kinds), None)
