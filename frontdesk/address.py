"""Street addresses as they are heard on the phone.

Speech recognition gets everyday words right and names wrong: "14 Kettle Lane" came back as "14-cat-o-lane". A wrong
address sends somebody to the wrong door, so what was heard is matched by sound against the streets of the service
area. A match is only a proposal. On a call it is read back, and nothing is booked before the caller has agreed: 14 and
40 sound alike, and no list of streets can tell them apart.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher

ALIKE = 0.72  # how close the sounds have to be, 1.0 is the same
AHEAD = 0.1  # and by how much the best street has to beat the next one

_ONES = """zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen
seventeen eighteen nineteen""".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_VALUE = {word: n for n, word in enumerate(_ONES)} | {word: 20 + 10 * n for n, word in enumerate(_TENS)}
_VALUE |= {"oh": 0, "fourty": 40}
_SOUNDS_LIKE = {"for": "4", "fore": "4", "to": "2", "too": "2", "won": "1", "ate": "8"}
_UNIT = {"apartment", "apt", "unit", "flat", "suite"}

# Spellings that sound the same end up the same. Vowels only count as "a vowel here": they are what gets misheard most.
_FOLD = [
    (r"ce$", "s"),
    (r"(?<=[a-z])e$", ""),
    (r"e(?=s$)", ""),
    (r"igh|ough|augh", "a"),
    (r"tch|ch|sh|dge|j|ge(?=$)", "J"),
    (r"ph", "f"),
    (r"^wr", "r"),
    (r"^kn", "n"),
    (r"^wh", "w"),
    (r"c(?=[eiy])|z|x", "s"),
    (r"ck|c|q", "k"),
    (r"(?<=.)h", ""),
    (r"(?<=.)y", "a"),
    (r"[aeiou]+", "a"),
    (r"(.)\1+", r"\1"),
]


def sound(words: Iterable[str]) -> str:
    key = ""
    for word in words:
        for pattern, plain in _FOLD:
            word = re.sub(pattern, plain, word)
        key += word
    return re.sub(r"(.)\1+", r"\1", key)


@dataclass(frozen=True)
class Address:
    text: str = ""
    problem: str | None = None  # number_missing, street_unknown


def _number(words: list[str]) -> tuple[str, int]:
    """The house number at the start, and how many words it took. "One twenty three" is 123, "twelve oh four" 1204."""
    out, used, i = "", 0, 0
    while i < len(words):
        word = words[i]
        if digits := re.fullmatch(r"(\d+)(st|nd|rd|th)?", word):
            out += digits[1]
        elif re.fullmatch(r"\d+[a-z]", word) and not out:
            return word.upper(), i + 1
        elif word in _VALUE:
            value = _VALUE[word]
            if value >= 20 and i + 1 < len(words) and 0 < _VALUE.get(words[i + 1], 0) < 10:
                i += 1
                value += _VALUE[words[i]]
            if i + 1 < len(words) and words[i + 1] == "hundred" and 0 < value < 100:
                i += 1
                rest, more = _number(words[i + 1 + (words[i + 1 : i + 2] == ["and"]) :])
                if more and int(rest) < 100:
                    return out + str(value * 100 + int(rest)), i + 1 + (words[i + 1] == "and") + more
                value *= 100
            out += str(value)
        else:
            break
        i += 1
        used = i
    return out, used


def _likeness(heard: list[str], street: str) -> float:
    words = re.findall(r"[a-z]+", street.lower().replace("'", ""))
    full, name = sound(words), sound(words[:-1])  # people leave out "Lane"
    best = 0.0
    for length in range(1, min(len(heard), len(words) + 3) + 1):
        said = sound(heard[:length])
        best = max(best, SequenceMatcher(None, said, full).ratio())
        if len(name) >= 4:
            best = max(best, SequenceMatcher(None, said, name).ratio() - 0.05)
    return best


def resolve(said: str, streets: Iterable[str]) -> Address:
    """The address somebody most likely meant."""
    words = re.findall(r"[a-z0-9]+", said.lower().replace("'", "").replace("\u2019", ""))
    start = next((i for i, w in enumerate(words) if _number(words[i:])[1]), None)
    if start is None and words and words[0] in _SOUNDS_LIKE:  # "For Anvil Road": they are asked whether that is right
        start, words[0] = 0, _SOUNDS_LIKE[words[0]]
    if start is None:
        return Address(problem="number_missing")
    number, used = _number(words[start:])
    if len(re.sub(r"\D", "", number)) > 5:
        return Address(problem="number_missing")
    rest = words[start + used :]
    ranked = sorted(((_likeness(rest, street), street) for street in streets), reverse=True)
    if not rest or not ranked:
        return Address(problem="street_unknown")
    (score, street), rival = ranked[0], ranked[1][0] if len(ranked) > 1 else 0.0
    if score < ALIKE or (score - rival < AHEAD and not rival < score == 1):  # a perfect match may have near neighbours
        return Address(problem="street_unknown")
    text = f"{number} {street}"
    unit = next((i for i, w in enumerate(rest) if w in _UNIT), None)
    if unit is not None and rest[unit + 1 :]:
        door, length = _number(rest[unit + 1 :])
        text += f", apartment {door if length else rest[unit + 1].upper()[:4]}"
    return Address(text)
