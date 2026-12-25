"""From written text to sounds, with nothing left out.

The speech library drops every word that is not in its dictionary, without an error: "$89", "12th" and "2 PM" would
simply not be said. So the words are chosen here. Numbers, prices, times and booking references are written out, every
word is looked up, and a sentence with a word that has no sounds is refused instead of being spoken with a hole in it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ONES = """zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen
seventeen eighteen nineteen""".split()
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
IRREGULAR = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth"}
IRREGULAR |= {"twelve": "twelfth"}
PAUSES = {",": ",", ";": ",", ":": ",", ".": ".", "!": "!", "?": "?", "\u2014": ",", "\u2013": ","}


def number(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (f" {ONES[n % 10]}" if n % 10 else "")
    if n < 1000:
        return f"{ONES[n // 100]} hundred" + (f" {number(n % 100)}" if n % 100 else "")
    if n < 1_000_000:
        return f"{number(n // 1000)} thousand" + (f" {number(n % 1000)}" if n % 1000 else "")
    return " ".join(ONES[int(d)] for d in str(n))


def ordinal(n: int) -> str:
    *start, last = number(n).split()
    if last in IRREGULAR:
        last = IRREGULAR[last]
    else:
        last = last[:-1] + "ieth" if last.endswith("y") else last + "th"
    return " ".join([*start, last])


def _money(m: re.Match[str]) -> str:
    dollars, cents = int(m[1].replace(",", "")), int(m[2] or 0)
    words = f"{number(dollars)} dollar{'' if dollars == 1 else 's'}"
    return words + (f" and {number(cents)} cent{'' if cents == 1 else 's'}" if cents else "")


def _time(m: re.Match[str]) -> str:
    hour, minute, half = int(m[1]), int(m[2] or 0), m[3].upper()
    past = "" if not minute else f" oh {ONES[minute]}" if minute < 10 else f" {number(minute)}"
    return f"{number(hour)}{past} {half[0]} {half[1]}"


def _spelled(m: re.Match[str]) -> str:
    """A booking reference, character by character with a short pause between them."""
    return ", ".join(ONES[int(c)] if c.isdigit() else c for c in m[0])


def _digits(text: str) -> str:
    return " ".join(ONES[int(d)] for d in text)


_RULES: list[tuple[re.Pattern[str], object]] = [
    (re.compile(r"\bCW[A-Z0-9]{5}\b"), _spelled),
    (re.compile(r"\$(\d[\d,]*)(?:\.(\d\d))?\b"), _money),
    (re.compile(r"\b(\d{1,2})(?::(\d\d))?\s?([AaPp][Mm])\b"), _time),
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b"), lambda m: ordinal(int(m[1]))),
    (re.compile(r"\b911\b"), lambda m: "nine one one"),
    # Phone numbers and anything that starts with a zero are said digit by digit.
    (re.compile(r"\(?\b(\d{3})\)?[ .-](\d{3})[ .-](\d{4})\b"), lambda m: ", ".join(map(_digits, m.groups()))),
    (re.compile(r"\b(?:0\d+|\d{7,})\b"), lambda m: _digits(m[0])),
    (re.compile(r"\b(\d+)([A-Z])\b"), lambda m: f"{number(int(m[1]))} {m[2]}"),
    (re.compile(r"\b\d+\b"), lambda m: number(int(m[0]))),
    (re.compile(r"&"), " and "),
    (re.compile(r"%"), " percent"),
]


def in_words(text: str) -> str:
    """Everything written out as it is said. The result has no digits and no symbols that carry meaning."""
    text = unicodedata.normalize("NFKC", text).replace("\u2019", "'").replace("\u2018", "'")
    for pattern, how in _RULES:
        text = pattern.sub(how, text)
    return " ".join(text.split())


def _with_s(sounds: str) -> str:
    return sounds + ("s" if sounds[-1] in "ptkfθ" else "ᵻz" if sounds[-1] in "szʃʒʧʤ" else "z")


def _with_ed(sounds: str) -> str:
    if sounds[-1] in "td":
        return _with_vowel(sounds, "ᵻd")
    return sounds + ("t" if sounds[-1] in "pkfθʃsʧ" else "d")


def _with_vowel(sounds: str, ending: str) -> str:
    """In American speech the t of "wait" turns into a quick d in "waited"."""
    if sounds[-1] == "t" and sounds[-2:-1] in set("AIOWYiuæɑəɛɪɹʊʌ"):
        sounds = sounds[:-1] + "ɾ"
    return sounds + ending


class Unspeakable(ValueError):
    """A sentence contains words nobody taught the voice to say."""

    def __init__(self, words: list[str]) -> None:
        super().__init__(f"no pronunciation for: {', '.join(words)}")
        self.words = words


@dataclass
class Pronouncer:
    """Looks up the sounds of every word: the business's own names first, then the dictionary, then its parts."""

    dictionary: dict[str, str]
    names: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.names = {word.casefold(): sounds for word, sounds in self.names.items()}
        self._cache: dict[str, str | None] = {}

    def word(self, word: str) -> str | None:
        key = word.casefold()
        if key not in self._cache:
            self._cache[key] = self._find(key, word)
        return self._cache[key]

    def _find(self, key: str, word: str) -> str | None:
        known = self.names.get(key) or self.dictionary.get(key)
        if known:
            return known
        if key.endswith("'s") and (owner := self.word(key[:-2])):
            return _with_s(owner)
        if key.endswith("'ll") and (owner := self.word(key[:-3])):
            return owner + "əl"
        if formed := self._regular_form(key):
            return formed
        if "-" in key:
            parts = [self.word(part) for part in key.split("-") if part]
            return " ".join(parts) if parts and all(parts) else None
        # Northgate, Bramley's neighbour Whitcombe: two dictionary words written together
        for cut in range(len(key) - 3, 2, -1):
            left, right = self.dictionary.get(key[:cut]), self.dictionary.get(key[cut:])
            if left and right:
                return left + right.replace("ˈ", "ˌ")
        return None

    def _regular_form(self, key: str) -> str | None:
        """Visits, waited, tapping. The dictionary leaves out what follows from the word they are made of."""

        def stem(*candidates: str) -> str | None:
            return next((self.dictionary[c] for c in candidates if len(c) > 2 and c in self.dictionary), None)

        if key.endswith("s") and not key.endswith("ss"):
            bases = [key[:-1]]
            bases += [key[:-3] + "y"] if key.endswith("ies") else [key[:-2]] if key.endswith("es") else []
            base = stem(*bases)
            return base and _with_s(base)
        for ending, short in (("ed", 2), ("ing", 3)):
            if key.endswith(ending):
                rest = key[:-short]
                bases = [rest, rest + "e"]
                bases += [rest[:-1] + "y"] if ending == "ed" and rest.endswith("i") else []
                bases += [rest[:-1]] if len(rest) > 3 and rest[-1] == rest[-2] else []
                base = stem(*bases)
                return base and (_with_ed(base) if ending == "ed" else _with_vowel(base, "ɪŋ"))
        return None

    def missing(self, text: str) -> list[str]:
        """Words that would be left out. Empty when all of it can be said."""
        words = re.findall(r"[^\W_]+(?:['-][^\W_]+)*", in_words(text))
        return list(dict.fromkeys(w for w in words if self.word(w) is None))

    def sounds(self, text: str) -> str:
        """The phonemes of a sentence. Raises Unspeakable rather than skipping a word."""
        if lost := self.missing(text):
            raise Unspeakable(lost)
        out: list[str] = []
        for piece in re.findall(r"[^\W_]+(?:['-][^\W_]+)*|[,;:.!?\u2014\u2013]", in_words(text)):
            if piece in PAUSES:
                if out and out[-1][-1] not in ",.!?":
                    out[-1] += PAUSES[piece]
            else:
                out.append(self.word(piece) or "")
        return " ".join(out)


@lru_cache(maxsize=2)
def load_dictionary(path: Path) -> dict[str, str]:
    words: dict[str, str] = {}
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            word, *sounds = line.split()
            words.setdefault(word.casefold(), "".join(sounds))
    return words


def sentences(text: str) -> list[tuple[int, int]]:
    """Where each sentence starts and ends. Each one is synthesised by itself, so the first can start early."""
    spans, start = [], 0
    for match in re.finditer(r"[.!?]+(?=\s|$)", text):
        if text[: match.end()].rstrip(".").endswith((" A.M", " P.M", "Mr", "Mrs", "Dr")):
            continue
        spans.append((start, match.end()))
        start = match.end() + 1
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans
