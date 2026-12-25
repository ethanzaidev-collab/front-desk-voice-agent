"""Who is calling. The rules are here, not in the prompt, and the answer never says which part was wrong.

On a phone line the number the call comes from is one factor and the name is the other. In web chat there is no such
number, so a booking reference is needed on top of the phone number and the name.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from difflib import SequenceMatcher

_TITLES = {"mr", "mrs", "ms", "miss", "dr", "sir", "madam"}
_CLOSE = 0.8  # speech recognition writes Marya for Maria; more different than that is a different name
# Farid and Fareed, Kathryn and Cathrin: spellings of one sound. Vowels that sound different stay apart, because Dan and
# Dawn may live in the same house.
_SPELLINGS = [
    (r"ph", "f"),
    (r"c(?=[eiy])|z", "s"),
    (r"ck|c|q", "k"),
    (r"ee|ea|ie|y", "i"),
    (r"ai|ei|ay", "e"),
    (r"ou|oo", "u"),
    (r"(.)\1", r"\1"),
]


def tokens(name: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", name).casefold()
    letters = "".join(c for c in folded if not unicodedata.combining(c))
    return [t for t in re.findall(r"[a-z]+", letters.replace("'", "")) if t not in _TITLES]


def _plain(name: str) -> str:
    for pattern, letter in _SPELLINGS:
        name = re.sub(pattern, letter, name)
    return name


def _alike(a: str, b: str) -> bool:
    if a == b or _plain(a) == _plain(b):
        return True
    return min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= _CLOSE


def same_name(said: str, on_file: str) -> bool:
    """First name and last name must both match. A single name is never enough."""
    heard, known = tokens(said), tokens(on_file)
    if len(heard) < 2 or len(known) < 2 or len(heard) > 6:
        return False
    return _alike(heard[0], known[0]) and any(_alike(h, k) for h in heard[1:] for k in known[1:])


def normalise_phone(raw: str | None) -> str | None:
    """A US number as +1 and ten digits, or None if it is not one."""
    digits = re.sub(r"\D", "", raw or "")
    if (raw or "").lstrip().startswith("+") and not digits.startswith("1"):
        return None  # +65 9123 4567 has ten digits as well, but it is a number in Singapore
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    return f"+1{digits}" if len(digits) == 10 and digits[0] not in "01" else None


def normalise_reference(raw: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (raw or "").upper())


def find_customers(
    conn: sqlite3.Connection, *, name: str, caller_number: str | None, phone: str | None, reference: str | None
) -> list[int]:
    """The customer this caller has proved to be: all records under that name and number, or none.

    There can be several, because somebody who books without being verified gets a record of their own. caller_number
    comes from the phone line. phone is only what somebody typed or said, so it needs a reference, and then it opens
    nothing but the record with that reference: anybody can book in a chat under somebody else's name and number.
    """
    if caller_number:
        rows = conn.execute("SELECT id, name FROM customers WHERE phone = ? ORDER BY id", (caller_number,))
    else:
        number = normalise_phone(phone)
        if not number or not reference:
            return []
        rows = conn.execute(
            "SELECT DISTINCT c.id, c.name FROM customers c JOIN appointments a ON a.customer_id = c.id"
            " WHERE c.phone = ? AND a.reference = ? ORDER BY c.id",
            (number, normalise_reference(reference)),
        )
    return [row["id"] for row in rows.fetchall() if same_name(name, row["name"])]
