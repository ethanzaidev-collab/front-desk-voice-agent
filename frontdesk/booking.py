"""The scheduling engine. It decides what can be offered, and checks everything again when a visit is booked.

Nothing in here knows about language models. A start time is accepted only if it passes every rule at the moment of
writing, inside the write transaction: a real start on the grid, office hours, the technician's hours and skills,
time off, notice, travel between areas, and no overlap (which the occupancy table enforces a second time).
"""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .config import CELL_MINUTES, WEEKDAYS, Area, Business, Service, Technician
from .db import write
from .times import Clock, day_bounds, local_minutes, to_local, to_minutes

REFERENCE_ALPHABET = "ACDEFHJKLMNPQRTUVWXY34679"  # nothing that sounds or looks like something else
PARTS_OF_DAY = {"morning": (time(0), time(12)), "afternoon": (time(12), time(17)), "evening": (time(17), time(23, 59))}


class BookingError(Exception):
    """A request the calendar refuses. `code` is what the rest of the program reacts to."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Opening:
    technician_id: str
    start: int
    end: int


@dataclass(frozen=True)
class Search:
    """What was found. `requested` says how the asked-for day looked: open, closed, past, too_far, full,
    full_at_that_time when only the wanted part of the day is taken, or nothing_else besides what was declined."""

    openings: tuple[Opening, ...]
    requested: str | None


def new_reference() -> str:
    return "CW" + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(5))


class Scheduler:
    def __init__(self, business: Business, conn: sqlite3.Connection, clock: Clock) -> None:
        self.business = business
        self.conn = conn
        self.clock = clock

    # --- rules -------------------------------------------------------------------------------------------------

    def day_status(self, day: date) -> str:
        today = self.clock.now().astimezone(self.business.tz).date()
        if day < today:
            return "past"
        if day > today + timedelta(days=self.business.booking.max_days_ahead):
            return "too_far"
        return "open" if self.business.office_hours(day) else "closed"

    def _window(self, technician: Technician, day: date) -> tuple[int, int] | None:
        """When this technician can be on site that day: their hours, cut to office hours."""
        office = self.business.office_hours(day)
        if office is None or WEEKDAYS[day.weekday()] not in technician.days:
            return None
        opens = local_minutes(day, max(office[0], technician.opens), self.business.tz)
        closes = local_minutes(day, min(office[1], technician.closes), self.business.tz)
        return (opens, closes) if opens is not None and closes is not None and opens < closes else None

    def _refusal(
        self, technician: Technician, service: Service, area: Area, start: int, ignore: int | None, notice: bool
    ) -> str | None:
        """Why this visit cannot start then, or None when it can."""
        booking, end = self.business.booking, start + service.minutes
        local = to_local(start, self.business.tz)
        if service.skill not in technician.skills:
            return "wrong_skill"
        if (local.hour * 60 + local.minute) % booking.slot_step_minutes:
            return "not_a_start_time"
        window = self._window(technician, local.date())
        if window is None or start < window[0] or end > window[1]:
            return "outside_hours"
        if notice:
            now = to_minutes(self.clock.now())
            if start < now + booking.min_lead_minutes:
                return "too_soon"
            if self.day_status(local.date()) == "too_far":
                return "too_far"
        off = self.conn.execute(
            "SELECT 1 FROM time_off WHERE technician_id = ? AND start_min < ? AND end_min > ?",
            (technician.id, end, start),
        ).fetchone()
        if off:
            return "time_off"
        reach = max(booking.travel_same_area_minutes, booking.travel_other_area_minutes)
        for other in self.conn.execute(
            "SELECT id, area_id, start_min, end_min FROM appointments"
            " WHERE technician_id = ? AND status != 'cancelled' AND start_min < ? AND end_min > ? AND id IS NOT ?",
            (technician.id, end + reach, start - reach, ignore),
        ):
            travel = (
                booking.travel_same_area_minutes if other["area_id"] == area.id else booking.travel_other_area_minutes
            )
            if start < other["end_min"] + travel and other["start_min"] < end + travel:
                return "slot_taken"
        return None

    # --- searching ---------------------------------------------------------------------------------------------

    def openings_on(self, day: date, service: Service, area: Area, ignore: int | None = None) -> Iterator[Opening]:
        """Every start that would be accepted on one day, earliest first. One technician per start time."""
        booking, tz = self.business.booking, self.business.tz
        load = self._load(day)
        crew = sorted(
            (t for t in self.business.technicians.values() if service.skill in t.skills),
            key=lambda t: (load.get(t.id, 0), t.id),
        )
        office = self.business.office_hours(day)
        if office is None:
            return
        at = datetime.combine(day, office[0])
        closing = datetime.combine(day, office[1])
        while at < closing:
            start = local_minutes(day, at.time(), tz)
            at += timedelta(minutes=booking.slot_step_minutes)
            if start is None:
                continue
            for technician in crew:
                if self._refusal(technician, service, area, start, ignore, notice=True) is None:
                    yield Opening(technician.id, start, start + service.minutes)
                    break

    def _load(self, day: date) -> dict[str, int]:
        start, end = day_bounds(day, self.business.tz)
        rows = self.conn.execute(
            "SELECT technician_id, COUNT(*) AS n FROM appointments"
            " WHERE status != 'cancelled' AND start_min >= ? AND start_min < ? GROUP BY technician_id",
            (start, end),
        )
        return {row["technician_id"]: row["n"] for row in rows}

    def search(
        self,
        service_id: str,
        area_id: str,
        on: date | None = None,
        part_of_day: str | None = None,
        ignore: int | None = None,
        declined: Collection[int] = (),
    ) -> Search:
        """A few times to offer, from the requested day onwards.

        `declined` are starts the caller has heard and not taken. They are not offered again, and what is close to them
        only when the requested day has nothing else.
        """
        booking = self.business.booking
        service, area = self.business.services[service_id], self.business.areas[area_id]
        today = self.clock.now().astimezone(self.business.tz).date()
        requested = self.day_status(on) if on else None
        if requested == "too_far":
            return Search((), requested)
        first = on if on and on >= today else today
        last = today + timedelta(days=booking.max_days_ahead)
        found: list[Opening] = []
        day = first
        while day <= last and len(found) < booking.offer_count:
            openings: Iterable[Opening] = self.openings_on(day, service, area, ignore)
            if declined:
                left = [o for o in openings if o.start not in declined]
                apart = [o for o in left if min(abs(o.start - d) for d in declined) >= booking.offer_gap_minutes]
                openings = apart or (left if day == on else [])
            for opening in openings:
                local = to_local(opening.start, self.business.tz).time()
                if part_of_day and not PARTS_OF_DAY[part_of_day][0] <= local < PARTS_OF_DAY[part_of_day][1]:
                    continue
                if found and opening.start - found[-1].start < booking.offer_gap_minutes:
                    continue
                found.append(opening)
                if len(found) == booking.offer_count:
                    break
            if day == on and requested == "open" and not found:
                other_times = part_of_day and next(self.openings_on(day, service, area, ignore), None)
                requested = "full_at_that_time" if other_times else "full"
                if declined:
                    requested = "nothing_else"
            day += timedelta(days=1)
        return Search(tuple(found), requested)

    # --- writing -----------------------------------------------------------------------------------------------

    def _hold(self, appointment_id: int, technician_id: str, start: int, end: int) -> None:
        cells = range(start // CELL_MINUTES, -(-end // CELL_MINUTES))
        try:
            self.conn.executemany(
                "INSERT INTO occupancy (technician_id, cell, appointment_id) VALUES (?, ?, ?)",
                [(technician_id, cell, appointment_id) for cell in cells],
            )
        except sqlite3.IntegrityError as error:
            raise BookingError("slot_taken") from error

    def insert(
        self,
        *,
        customer_id: int,
        service_id: str,
        area_id: str,
        address: str,
        technician_id: str,
        start: int,
        problem: str = "",
        call_id: str | None = None,
        request_key: str | None = None,
        reference: str | None = None,
        notice: bool = True,
    ) -> int:
        """Check and store one visit. Call it inside write(). Used by book() and by the sample data generator."""
        service, area = self.business.services[service_id], self.business.areas[area_id]
        technician = self.business.technicians.get(technician_id)
        if technician is None:
            raise BookingError("unknown_technician")
        refusal = self._refusal(technician, service, area, start, None, notice)
        if refusal:
            raise BookingError(refusal)
        end = start + service.minutes
        cursor = self.conn.execute(
            "INSERT INTO appointments (reference, customer_id, technician_id, service_id, area_id, address, start_min,"
            " end_min, problem, request_key, created_at, call_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                reference or self._unused_reference(),
                customer_id,
                technician_id,
                service_id,
                area_id,
                address,
                start,
                end,
                problem,
                request_key,
                to_minutes(self.clock.now()),
                call_id,
            ),
        )
        self._hold(cursor.lastrowid, technician_id, start, end)
        return cursor.lastrowid

    def _unused_reference(self) -> str:
        while True:
            reference = new_reference()
            if not self.conn.execute("SELECT 1 FROM appointments WHERE reference = ?", (reference,)).fetchone():
                return reference

    def book(self, *, request_key: str, **visit) -> sqlite3.Row:
        """Book a visit once. The same request_key returns the first booking instead of making a second."""
        with write(self.conn):
            done = self.conn.execute("SELECT * FROM appointments WHERE request_key = ?", (request_key,)).fetchone()
            if done:
                if done["status"] != "booked":  # cancelled since: this is a new request, not the old one again
                    raise BookingError("offer_expired")
                return done
            appointment_id = self.insert(request_key=request_key, **visit)
            return self.get(appointment_id)

    def get(self, appointment_id: int) -> sqlite3.Row:
        return self.conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()

    def _booked(self, appointment_id: int, customer_id: int) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM appointments WHERE id = ? AND customer_id = ?", (appointment_id, customer_id)
        ).fetchone()
        if row is None:
            raise BookingError("not_found")
        if row["status"] != "booked" or row["start_min"] <= to_minutes(self.clock.now()):
            raise BookingError("not_changeable")
        return row

    def reschedule(
        self, appointment_id: int, customer_id: int, technician_id: str, start: int, call_id: str | None = None
    ) -> sqlite3.Row:
        """Move a visit. If the new time fails any check, the old one stays exactly as it was."""
        with write(self.conn):
            old = self._booked(appointment_id, customer_id)
            if old["technician_id"] == technician_id and old["start_min"] == start:
                return old
            service, area = self.business.services[old["service_id"]], self.business.areas[old["area_id"]]
            technician = self.business.technicians.get(technician_id)
            if technician is None:
                raise BookingError("unknown_technician")
            refusal = self._refusal(technician, service, area, start, appointment_id, notice=True)
            if refusal:
                raise BookingError(refusal)
            self.conn.execute("DELETE FROM occupancy WHERE appointment_id = ?", (appointment_id,))
            self.conn.execute(
                "UPDATE appointments SET technician_id = ?, start_min = ?, end_min = ?, call_id = ? WHERE id = ?",
                (technician_id, start, start + service.minutes, call_id, appointment_id),
            )
            self._hold(appointment_id, technician_id, start, start + service.minutes)
            return self.get(appointment_id)

    def cancel(self, appointment_id: int, customer_id: int) -> sqlite3.Row:
        with write(self.conn):
            self._booked(appointment_id, customer_id)
            self.conn.execute("DELETE FROM occupancy WHERE appointment_id = ?", (appointment_id,))
            self.conn.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (appointment_id,))
            return self.get(appointment_id)

    def upcoming(self, customer_ids: Sequence[int]) -> list[sqlite3.Row]:
        marks = ",".join("?" * len(customer_ids))
        return self.conn.execute(
            f"SELECT * FROM appointments WHERE customer_id IN ({marks}) AND status = 'booked' AND start_min > ?"
            " ORDER BY start_min LIMIT 5",
            (*customer_ids, to_minutes(self.clock.now())),
        ).fetchall()
