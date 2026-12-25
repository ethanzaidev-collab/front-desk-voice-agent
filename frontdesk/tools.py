"""The tools a model may call. This is the whole list of things it can cause to happen.

Arguments are untrusted. Each one is checked here, and a reference (S1, A1) is accepted only if this conversation was
given it. Changing the calendar needs one more thing: the caller must have heard the time, and spoken since.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, time
from difflib import get_close_matches
from typing import Any

from . import address, identity
from .booking import PARTS_OF_DAY, BookingError, Opening, Scheduler
from .config import WEEKDAYS, Business
from .db import write
from .facts import Fact
from .session import Session
from .times import say_day, say_money, say_time, to_local, to_minutes

UNSORTED = "The AI model was not available. These are the caller's own words."


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class Outcome:
    result: dict[str, Any]
    control: str | None = None  # transfer, emergency, end: code takes over from the model
    detail: str = ""


def _object(required: list[str], **properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def _text(description: str, limit: int = 120) -> dict[str, Any]:
    return {"type": "string", "description": description, "maxLength": limit}


def specs(business: Business) -> list[ToolSpec]:
    services = list(business.services)
    return [
        ToolSpec("get_business_info", "Opening hours and the areas we serve.", _object([])),
        ToolSpec(
            "get_price",
            "The listed price of a service or fee.",
            _object(["item"], item={"type": "string", "enum": [*services, *business.fees]}),
        ),
        ToolSpec(
            "find_slots",
            "Free times for a visit. Give a date only if the caller asked for one. To move a visit, pass its reference "
            "as appointment and leave out service and area.",
            _object(
                [],
                service={"type": "string", "enum": services},
                area=_text("Area name or ZIP code, as the caller said it.", 60),
                date=_text("YYYY-MM-DD, the first day to look at.", 10),
                part_of_day={"type": "string", "enum": list(PARTS_OF_DAY)},
                appointment=_text("Reference such as A1 of the visit to move.", 5),
            ),
        ),
        ToolSpec(
            "book_slot",
            "Book a time the caller has heard and agreed to.",
            _object(
                ["slot", "name", "problem"],
                slot=_text("Reference such as S1.", 5),
                name=_text("The caller's full name."),
                problem=_text("What is wrong, in a few words.", 200),
                street_address=_text(
                    "House number and street as the caller said it, or the reference such as L1 once they have confirmed it. "
                    "Needed unless the caller is verified and the visit is at the address on file."
                ),
                phone=_text("Needed only when there is no number from the line.", 30),
            ),
        ),
        ToolSpec(
            "verify_caller",
            "Check who the caller is. Needed before anything about an existing visit is said or changed.",
            _object(
                ["name"],
                name=_text("The caller's full name, as they gave it."),
                phone=_text("In web chat: the phone number on the booking.", 30),
                booking_reference=_text("In web chat: the booking reference.", 20),
            ),
        ),
        ToolSpec("list_appointments", "The verified caller's upcoming visits.", _object([])),
        ToolSpec(
            "reschedule_appointment",
            "Move a visit to a time the caller has heard and agreed to.",
            _object(["appointment", "slot"], appointment=_text("Such as A1.", 5), slot=_text("Such as S1.", 5)),
        ),
        ToolSpec(
            "cancel_appointment",
            "Cancel a visit after the caller has heard which one and confirmed.",
            _object(["appointment"], appointment=_text("Such as A1.", 5)),
        ),
        ToolSpec(
            "take_message",
            "Record a message or a callback request for the office.",
            _object(
                ["name", "message"],
                name=_text("Who the message is from."),
                message=_text("The message in the caller's words.", 500),
                phone=_text("Needed only when there is no number from the line.", 30),
            ),
        ),
        ToolSpec(
            "transfer_to_human",
            "Hand the conversation to a colleague.",
            _object(
                ["reason"],
                reason={
                    "type": "string",
                    "enum": ["caller_asked", "staff_request", "complaint", "identity", "cannot_help"],
                },
            ),
        ),
        ToolSpec(
            "report_emergency",
            "Use at the first sign of danger: a gas smell, carbon monoxide, fire, smoke, sparks, a burst pipe, flooding.",
            _object(
                ["kind"],
                kind={"type": "string", "enum": list(business.emergencies)},
                details=_text("What the caller described.", 200),
            ),
        ),
        ToolSpec("end_call", "The caller is finished and has said goodbye.", _object([])),
    ]


def invalid(schema: dict[str, Any], args: Any) -> str | None:
    """Why these arguments do not fit the tool, or None."""
    if not isinstance(args, dict):
        return "arguments must be an object"
    known = schema["properties"]
    if extra := sorted(set(args) - set(known)):
        return f"unknown argument: {', '.join(map(str, extra))[:80]}"
    if missing := [name for name in schema["required"] if name not in args]:
        return f"missing argument: {', '.join(missing)}"
    for name, value in args.items():
        rule = known[name]
        if not isinstance(value, str):
            return f"{name} must be text"
        if "enum" in rule and value not in rule["enum"]:
            return f"{name} must be one of: {', '.join(rule['enum'])}"
        if len(value) > rule.get("maxLength", 10_000):
            return f"{name} is too long"
        if name in schema["required"] and not value.strip():
            return f"{name} is empty"
    return None


def hours_text(business: Business) -> str:
    """Opening hours in one sentence. Days in a row with the same hours are said together."""
    groups: list[tuple[list[int], tuple[time, time]]] = []
    for index, day in enumerate(WEEKDAYS):
        hours = business.hours.get(day)
        if hours is None:
            continue
        if groups and groups[-1][1] == hours and groups[-1][0][-1] == index - 1:
            groups[-1][0].append(index)
        else:
            groups.append(([index], hours))
    names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    said = []
    for days, (opens, closes) in groups:
        label = names[days[0]] if len(days) == 1 else f"{names[days[0]]} to {names[days[-1]]}"
        said.append(f"{label} from {say_time(opens)} to {say_time(closes)}")
    return " and ".join(said)


class Desk:
    """Runs tool calls for one conversation."""

    def __init__(self, business: Business, conn: sqlite3.Connection, session: Session) -> None:
        self.business = business
        self.conn = conn
        self.session = session
        self.scheduler = Scheduler(business, conn, session.clock)
        self.specs = specs(business)
        self._schemas = {spec.name: spec.parameters for spec in self.specs}
        self._run: dict[str, Callable[..., Outcome]] = {name: getattr(self, f"_{name}") for name in self._schemas}

    def run(self, name: str, args: Any) -> Outcome:
        if name not in self._schemas:
            return Outcome({"status": "error", "problem": "no such tool"})
        if problem := invalid(self._schemas[name], args):
            return Outcome({"status": "error", "problem": problem})
        try:
            return self._run[name](**args)
        except BookingError as error:
            return Outcome({"status": "error" if error.code == "not_found" else error.code})

    # --- facts -------------------------------------------------------------------------------------------------

    def _fact(self, kind: str, text: str, **extra: Any) -> Fact:
        return self.session.facts.add(kind, text, turn=self.session.turn, **extra)

    def _when(self, start: int) -> dict[str, str]:
        local = to_local(start, self.business.tz)
        return {"day": say_day(local.date()), "time": say_time(local.time())}

    def _board_target(self, technician_id: str, start: int, minutes: int) -> dict[str, Any]:
        local = to_local(start, self.business.tz)
        return {
            "type": "board",
            "date": local.date().isoformat(),
            "technician": technician_id,
            "start": local.hour * 60 + local.minute,
            "minutes": minutes,
        }

    def _slot(self, opening: Opening, wanted: tuple) -> dict[str, str]:
        when, (service_id, area_id, _, _, moving) = self._when(opening.start), wanted
        fact = self._fact(
            "slot",
            f"{when['day']} at {when['time']}",
            parts=when,
            data={
                "opening": opening,
                "service": service_id,
                "area": area_id,
                "moving": moving,
                "wanted": wanted,
                "expires": to_minutes(self.session.clock.now()) + self.business.booking.offer_ttl_minutes,
            },
            target=self._board_target(opening.technician_id, opening.start, opening.end - opening.start),
        )
        return {"ref": fact.ref, **when}

    def _appointment(self, row: sqlite3.Row) -> dict[str, str]:
        when, service = self._when(row["start_min"]), self.business.services[row["service_id"]].name
        fact = self._fact(
            "appointment",
            f"{when['day']} at {when['time']}",
            parts={**when, "service": service},
            data={"id": row["id"]},
            target=self._board_target(row["technician_id"], row["start_min"], row["end_min"] - row["start_min"]),
        )
        return {"ref": fact.ref, "service": service, **when}

    def _heard(self, fact: Fact) -> bool:
        """The caller was told this in an earlier turn, and has said something since."""
        return fact.spoken_turn is not None and fact.spoken_turn < self.session.turn

    def _open(self) -> bool:
        return self.business.is_open(self.session.clock.now())

    # --- information -------------------------------------------------------------------------------------------

    def hours_fact(self) -> Fact:
        return self._fact("hours", hours_text(self.business), target={"type": "hours"})

    def _get_business_info(self) -> Outcome:
        fact = self.hours_fact()
        return Outcome(
            {
                "status": "ok",
                "open_now": self._open(),
                "hours": {"ref": fact.ref, "text": fact.text},
                "areas": [area.name for area in self.business.areas.values()],
            }
        )

    def _price(self, item_id: str) -> dict[str, str]:
        service = self.business.services.get(item_id)
        item = service or self.business.fees[item_id]
        text = say_money(item.price_cents) + (" and up" if service and service.starting_price else "")
        fact = self._fact("price", text, target={"type": "price", "id": item.id})
        return {"ref": fact.ref, "name": item.name, "price": text, "note": item.description}

    def _get_price(self, item: str) -> Outcome:
        result: dict[str, Any] = {"status": "ok", **self._price(item)}
        if item in self.business.services and "callout" in self.business.fees:
            result["plus"] = self._price("callout")
        return Outcome(result)

    # --- booking -----------------------------------------------------------------------------------------------

    def find_area(self, said: str) -> str | None:
        """The area a caller means. Close spellings count, but only if they point at one area and no other name."""

        def bare(text: str) -> str:
            return "".join(c for c in text.casefold() if c.isalnum())

        wanted, names = bare(said), {}
        for area in self.business.areas.values():
            names |= {bare(n): area.id for n in (area.name, area.zip, *area.also)}
        if wanted in names:
            return names[wanted]
        close = {names[n] for n in get_close_matches(wanted, [n for n in names if n.isalpha()], n=3, cutoff=0.8)}
        return close.pop() if len(close) == 1 else None

    def _area_by_sound(self, said: str) -> str | None:
        """Mill Rise may be Millrace, misheard, or another town. Only the caller knows, so this is a question."""

        def heard(text: str) -> str:
            return address.sound(re.findall(r"[a-z]+", text.lower()))

        same = [a.name for a in self.business.areas.values() if heard(a.name) == heard(said)]
        return same[0] if len(same) == 1 else None

    def _find_slots(
        self,
        service: str | None = None,
        area: str | None = None,
        date: str | None = None,
        part_of_day: str | None = None,
        appointment: str | None = None,
    ) -> Outcome:
        if not self._open() and not self.business.booking.after_hours_booking:
            return Outcome({"status": "office_closed", "next": "take a message for a callback"})
        moving = None
        if appointment is not None:
            row = self._own_appointment(appointment)
            moving, service, area_id = row["id"], row["service_id"], row["area_id"]
        else:
            if not service or not area:
                return Outcome({"status": "error", "problem": "service and area are needed"})
            area_id = self.find_area(area)
            if area_id is None and (maybe := self._area_by_sound(area)):
                return Outcome(
                    {"status": "confirm_area", "did_you_mean": maybe, "next": "ask; if yes, search with that"}
                )
            if area_id is None:
                served = [a.name for a in self.business.areas.values()]
                return Outcome({"status": "outside_service_area", "areas_we_serve": served})
        day = None
        if date is not None:
            day = _iso_date(date)
            if day is None:
                return Outcome({"status": "error", "problem": "date must be YYYY-MM-DD"})
        wanted = (service, area_id, date, part_of_day, moving)
        found = self.scheduler.search(service, area_id, day, part_of_day, moving, self._declined(wanted))
        result: dict[str, Any] = {"status": "ok" if found.openings else "nothing_free"}
        if day is not None:
            asked = self._fact("day", say_day(day))
            result["asked_for"] = {"ref": asked.ref, "day": asked.text, "status": found.requested}
        result["slots"] = [self._slot(opening, wanted) for opening in found.openings]
        return Outcome(result)

    def _declined(self, wanted: tuple) -> set[int]:
        """Times the caller has heard in answer to the same question and could still take. Asked again, they want
        others. An offer that has run out, or one that was booked and called off, cannot be taken any more: that time
        has to be offered again, or the caller could never have it.
        """
        now = to_minutes(self.session.clock.now())
        return {
            fact.data["opening"].start
            for fact in self.session.facts.facts.values()
            if fact.kind == "slot"
            and fact.data["wanted"] == wanted
            and self._heard(fact)
            and fact.data["expires"] >= now
            and "booked" not in fact.data
        }

    def _note(self, label: str, row: sqlite3.Row) -> None:
        when = self._when(row["start_min"])
        who = self.business.technicians[row["technician_id"]].name
        self.session.details.append((label, f"{when['day']} at {when['time']}, {who}"))

    def _agreed_slot(self, ref: str, moving: int | None) -> Fact:
        fact = self.session.facts.get(ref, "slot")
        if fact is None or fact.data["moving"] != moving:
            raise BookingError("unknown_slot")
        if not self._heard(fact):
            raise BookingError("not_offered_yet")
        if fact.data["expires"] < to_minutes(self.session.clock.now()):
            raise BookingError("offer_expired")
        return fact

    def _booked(self, row: sqlite3.Row, status: str) -> dict[str, Any]:
        reference = self._fact("reference", row["reference"])
        return {"status": status, "appointment": self._appointment(row), "reference": {"ref": reference.ref}}

    def _book_slot(
        self, slot: str, name: str, problem: str, street_address: str | None = None, phone: str | None = None
    ) -> Outcome:
        fact = self._agreed_slot(slot, None)
        if row_id := fact.data.get("booked"):  # said yes twice: one booking, same answer
            row = self.scheduler.get(row_id)
            if row["status"] != "booked":  # and cancelled since, so it has to be looked up again
                raise BookingError("offer_expired")
            return Outcome(self._booked(row, "booked"))
        opening, area_id, customer = fact.data["opening"], fact.data["area"], None
        if self.session.verified:
            customer = self.conn.execute("SELECT * FROM customers WHERE id = ?", (self.session.customer_id,)).fetchone()
        given = (street_address or "").strip()
        if not given and not (customer and customer["area_id"] == area_id):
            return Outcome({"status": "address_needed"})
        customer_id = customer["id"] if customer else None
        if customer_id is None:
            number = self.session.caller_number or identity.normalise_phone(phone)
            if number is None:
                return Outcome({"status": "phone_needed"})
            if len(identity.tokens(name)) < 2:
                return Outcome({"status": "full_name_needed"})
        line = customer["phone"] if customer else number
        if self._visits_from(line) >= self.business.limits.max_visits_per_number:
            return Outcome({"status": "too_many_visits", "next": "transfer the caller"})
        door = self._confirmed_address(given) if given else customer["address"]
        if isinstance(door, Outcome):
            return door
        if customer_id is None:
            customer_id = self._contact(_capitals(name.strip()), number, area_id, door)
        try:
            row = self.scheduler.book(
                request_key=f"{self.session.call_id}:{slot}",
                customer_id=customer_id,
                service_id=fact.data["service"],
                area_id=area_id,
                address=door,
                technician_id=opening.technician_id,
                start=opening.start,
                problem=problem.strip(),
                call_id=self.session.call_id,
            )
        except BookingError:
            self._drop_contact(customer_id)
            raise
        fact.data["booked"] = row["id"]
        self.session.done.add("book")
        self.session.called_off = False
        self._note("Booked", row)
        self.session.details.append(("Reference", row["reference"]))
        return Outcome(self._booked(row, "booked"))

    def _confirmed_address(self, given: str) -> str | Outcome:
        """The address to send somebody to, or what has to happen first.

        What was typed is taken as typed. What was heard is matched against the streets we know and read back.
        """
        if known := self.session.facts.get(given, "address"):
            if not self._heard(known):
                raise BookingError("address_not_read_back_yet")
            return known.text
        found = address.resolve(given, self.business.streets)
        if self.session.channel == "web_chat":
            return found.text if _letters(found.text) == _letters(given) else given
        if found.problem:
            self.session.unclear_addresses += 1
            tired = self.session.unclear_addresses >= self.business.limits.max_unclear_addresses
            return Outcome(
                {
                    "status": "address_unclear",
                    "problem": found.problem,
                    "next": "transfer the caller or take a message"
                    if tired
                    else "ask for house number and street again",
                }
            )
        fact = self._fact("address", found.text)
        return Outcome(
            {
                "status": "confirm_address",
                "address": {"ref": fact.ref, "text": fact.text},
                "next": "read it back, and book with this reference once the caller agrees",
            }
        )

    def _contact(self, name: str, phone: str, area_id: str, address: str) -> int:
        """A new record for a caller who is not verified. An existing customer is never reused or mentioned."""
        with write(self.conn):
            row = self.conn.execute(
                "SELECT id FROM customers WHERE source = ? AND name = ? AND address = ?",
                (f"call:{self.session.call_id}", name, address),
            ).fetchone()
            if row:
                return row["id"]
            return self.conn.execute(
                "INSERT INTO customers (name, phone, area_id, address, source, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (name, phone, area_id, address, f"call:{self.session.call_id}", to_minutes(self.session.clock.now())),
            ).lastrowid

    def _drop_contact(self, customer_id: int) -> None:
        """A record made for this call that ended up without a visit would be somebody's address, kept for nothing."""
        with write(self.conn):
            self.conn.execute(
                "DELETE FROM customers WHERE id = ? AND source = ?"
                " AND NOT EXISTS (SELECT 1 FROM appointments WHERE customer_id = customers.id)",
                (customer_id, f"call:{self.session.call_id}"),
            )

    # --- existing visits ---------------------------------------------------------------------------------------

    def _verify_caller(self, name: str, phone: str | None = None, booking_reference: str | None = None) -> Outcome:
        if self.session.verified:
            return Outcome({"status": "already_verified"})
        limit = self.business.limits.max_failed_verifications
        # Kept apart, so that somebody in the web chat cannot lock out the real customer on the phone.
        number = self.session.caller_number or identity.normalise_phone(phone)
        # What is no number at all is not counted: it would be one line for everybody, and one person could block it.
        line = number and f"{'phone' if self.session.caller_number else 'chat'}:{number}"
        if self.session.failed_verifications < limit and not (line and self._guessed_too_often(line)):
            if not self.session.caller_number and not (phone and booking_reference):
                return Outcome({"status": "more_needed", "needed": ["phone", "booking_reference"]})
            found = identity.find_customers(
                self.conn,
                name=name,
                caller_number=self.session.caller_number,
                phone=phone,
                reference=booking_reference,
            )
            if found:
                self.session.customer_ids = tuple(found)
                self.session.done.add("verify")
                return Outcome({"status": "verified"})
            self.session.failed_verifications += 1
            if line:
                with write(self.conn):
                    self.conn.execute("INSERT INTO failed_checks (line, at) VALUES (?, ?)", (line, self._now()))
            if self.session.failed_verifications < limit:
                return Outcome({"status": "not_verified"})
        return Outcome({"status": "locked"}, "transfer" if self._open() else None, "identity")

    def _now(self) -> int:
        return to_minutes(self.session.clock.now())

    def _guessed_too_often(self, line: str) -> bool:
        """Over all conversations of the last day. The answer is the same whether or not the number is a customer's."""
        with write(self.conn):
            self.conn.execute("DELETE FROM failed_checks WHERE at < ?", (self._now() - 24 * 60,))
        count = self.conn.execute("SELECT COUNT(*) FROM failed_checks WHERE line = ?", (line,)).fetchone()[0]
        return count >= self.business.limits.max_failed_checks_per_day

    def _visits_from(self, number: str) -> int:
        """Upcoming visits that callers have booked from this number."""
        return self.conn.execute(
            "SELECT COUNT(*) FROM appointments a JOIN customers c ON c.id = a.customer_id"
            " WHERE c.phone = ? AND a.call_id IS NOT NULL AND a.status = 'booked' AND a.start_min >= ?",
            (number, self._now()),
        ).fetchone()[0]

    def _own_appointment(self, ref: str) -> sqlite3.Row:
        fact = self.session.facts.get(ref, "appointment")
        if fact is None or not self.session.verified:
            raise BookingError("not_found")
        row = self.scheduler.get(fact.data["id"])
        if row is None or row["customer_id"] not in self.session.customer_ids:
            raise BookingError("not_found")
        return row

    def _list_appointments(self) -> Outcome:
        if not self.session.verified:
            return Outcome({"status": "not_verified"})
        rows = self.scheduler.upcoming(self.session.customer_ids)
        return Outcome({"status": "ok", "appointments": [self._appointment(row) for row in rows]})

    def _reschedule_appointment(self, appointment: str, slot: str) -> Outcome:
        row = self._own_appointment(appointment)
        opening = self._agreed_slot(slot, row["id"]).data["opening"]
        moved = self.scheduler.reschedule(
            row["id"], row["customer_id"], opening.technician_id, opening.start, self.session.call_id
        )
        self.session.done.add("move")
        self.session.called_off = False
        self._note("Moved from", row)
        self._note("Moved to", moved)
        return Outcome(self._booked(moved, "moved"))

    def _cancel_appointment(self, appointment: str) -> Outcome:
        row = self._own_appointment(appointment)
        if not self._heard(self.session.facts.facts[appointment]):
            raise BookingError("not_read_back_yet")
        self.scheduler.cancel(row["id"], row["customer_id"])
        self.session.done.add("cancel")
        self.session.called_off = True
        self._note("Cancelled", row)
        return Outcome({"status": "cancelled"})

    # --- people ------------------------------------------------------------------------------------------------

    def _take_message(self, name: str, message: str, phone: str | None = None) -> Outcome:
        number = self.session.caller_number or identity.normalise_phone(phone)
        if number is None:
            return Outcome({"status": "phone_needed"})
        name = _capitals(name.strip())
        same = (self.session.call_id, name, message.strip())
        left = self.conn.execute("SELECT COUNT(*) FROM messages WHERE call_id = ?", same[:1]).fetchone()[0]
        failed = self.session.failed_verifications and not self.session.verified
        warning = "Identity check failed on this call" if failed else None
        with write(self.conn):
            if not self.conn.execute(
                "SELECT 1 FROM messages WHERE call_id = ? AND name = ? AND body = ?", same
            ).fetchone():
                if left >= self.business.limits.max_messages:
                    return Outcome({"status": "enough_messages", "next": "say that the office has the messages"})
                self.conn.execute(
                    "INSERT INTO messages (call_id, name, body, phone, warning, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (*same, number, warning, to_minutes(self.session.clock.now())),
                )
        self.session.done.add("message")
        if ("Message from", name) not in self.session.details:
            self.session.details.append(("Message from", name))
        return Outcome({"status": "recorded"})

    def leave_words(self, words: str) -> bool:
        """The model is not answering and the office is closed: what the caller says is kept as it is."""
        number = self.session.caller_number or next(filter(None, map(identity.normalise_phone, _numbers(words))), "")
        with write(self.conn):
            left = self.conn.execute(
                "SELECT COUNT(*) FROM messages WHERE call_id = ?", (self.session.call_id,)
            ).fetchone()[0]
            if left >= self.business.limits.max_messages:
                return False
            self.conn.execute(
                "INSERT INTO messages (call_id, name, body, phone, warning, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (self.session.call_id, "Caller, see below", words, number, UNSORTED, self._now()),
            )
        self.session.done.add("message")
        self.session.details.append(("Message", "Kept in the caller's own words"))
        return True

    def _transfer_to_human(self, reason: str) -> Outcome:
        if not self._open():
            return Outcome({"status": "office_closed", "next": "take a message for a callback"})
        return Outcome({"status": "transferring"}, "transfer", reason)

    def _report_emergency(self, kind: str, details: str = "") -> Outcome:
        return Outcome({"status": "handled"}, "emergency", kind)

    def _end_call(self) -> Outcome:
        return Outcome({"status": "ended"}, "end")


def _numbers(text: str) -> list[str]:
    return re.findall(r"\+?\d[\d ().-]{7,}\d", text)


def _letters(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _capitals(name: str) -> str:
    """Speech recognition writes "Tom bramley"."""
    return " ".join(word[:1].upper() + word[1:] if word.islower() else word for word in name.split())


def _iso_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if len(value) == 10 else None
    except ValueError:
        return None
