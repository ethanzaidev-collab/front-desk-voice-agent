"""The synthetic company: 200 invented customers, their past visits and a partly filled calendar.

Everything is generated from a fixed random seed. Names are combined from word lists, streets do not exist, postcodes
start with an unassigned prefix, and every phone number is from the 555-01xx range that is reserved for fiction.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, time, timedelta
from pathlib import Path

from .booking import REFERENCE_ALPHABET, BookingError, Scheduler
from .config import Business
from .db import connect, write
from .times import FixedClock, local_minutes, to_minutes

SEED = 20270112
CUSTOMERS = 200
PAST_VISITS = 420
UPCOMING_VISITS = 150

FIRST = """Ada Alec Amara Anton Bea Boris Bruno Carla Cedric Clara Colin Cora Dario Della Desmond Edith Elias Elsa
Emil Esther Farid Felix Fiona Flora Gideon Greta Hana Harvey Hugo Ida Imani Ines Ivor Jasper Jonas Judith Kamal Keira
Lena Leopold Lydia Magnus Malik Marta Milo Mina Nadia Nils Noor Odette Omar Otis Paula Quentin Ravi Rosa Rufus Selma
Silas Sonja Tessa Theo Una Vera Viktor Wanda Wesley Yara Yusuf Zelda""".split()
LAST = """Applewhite Barlowe Birchall Bramley Brookhart Calloway Carden Cotterill Crane Dunmore Eastwick Elderby
Fairburn Fenwright Garrick Goldfinch Greaves Hallam Harkness Hollis Ingram Jessop Kestrel Kingsley Lockhart Loxley
Marchbank Merriden Mossman Nettleton Norwell Oakes Orchard Pemberton Pickering Quillfeather Ravenscar Redfern Rookwood
Sandover Selwyn Stannard Tarleton Thackery Umber Vance Waverly Wexcombe Whitcombe Winterbourne Yardley""".split()
PROBLEMS = {
    "leak_repair": ["Kitchen tap drips", "Leak under the bathroom sink", "Shower valve leaks", "Toilet runs all night"],
    "drain_clearing": ["Kitchen sink blocked", "Shower drains slowly", "Main drain backs up"],
    "water_heater": ["No hot water", "Water heater makes a banging noise", "Quote for a new water heater"],
    "heating_repair": ["Furnace does not start", "Two radiators stay cold", "Boiler loses pressure"],
    "heating_tuneup": ["Yearly furnace service", "Yearly boiler service"],
    "fixture_install": ["Fit a new kitchen tap", "Replace the toilet", "Install a garbage disposal"],
}

# People used in the demo and the tests. The first one is booked for Thursday; the numbers are fictional.
MARIA = {"name": "Maria Kestrel", "phone": "+12025550142", "area": "old-town", "address": "27 Lantern Hill"}
NEW_CALLER = "+12025550163"  # belongs to nobody in the sample data
STRANGER = "+12035550177"  # neither does this one


def _phones(rng: random.Random) -> list[str]:
    reserved = {MARIA["phone"], NEW_CALLER, STRANGER, "+12025550100", "+12025550199"}
    numbers = [f"+1{npa}55501{n:02d}" for npa in ("201", "202", "203", "205") for n in range(100)]
    numbers = [n for n in numbers if n not in reserved]
    rng.shuffle(numbers)
    return numbers


def build(conn: sqlite3.Connection, business: Business) -> None:
    """Fill an empty database. The same seed always gives the same company."""
    rng = random.Random(SEED)
    clock = FixedClock(business.demo_open_at)
    scheduler = Scheduler(business, conn, clock)
    today, now = business.demo_open_at.date(), to_minutes(clock.now())
    references: set[str] = set()

    def reference() -> str:
        while True:
            code = "CW" + "".join(rng.choice(REFERENCE_ALPHABET) for _ in range(5))
            if code not in references:
                references.add(code)
                return code

    with write(conn):
        customers = [_customer(conn, now, **MARIA)]
        names = rng.sample([f"{f} {last}" for f in FIRST for last in LAST if last != "Kestrel"], CUSTOMERS - 1)
        for name, phone in zip(names, _phones(rng), strict=False):
            area = rng.choice(list(business.areas))
            address = f"{rng.randint(1, 98)} {rng.choice(business.streets)}"
            customers.append(_customer(conn, now, name=name, phone=phone, area=area, address=address))

        for technician_id, offset, reason in (("priya", 2, "Training day"), ("marcus", 6, "Day off")):
            day = today + timedelta(days=offset)
            conn.execute(
                "INSERT INTO time_off (technician_id, start_min, end_min, reason) VALUES (?, ?, ?, ?)",
                (technician_id, *_whole_day(business, day), reason),
            )

        def visit(customer: tuple[int, str, str], service_id: str, technician_id: str, start: int) -> bool:
            customer_id, area_id, address = customer
            try:
                scheduler.insert(
                    customer_id=customer_id,
                    service_id=service_id,
                    area_id=area_id,
                    address=address,
                    technician_id=technician_id,
                    start=start,
                    problem=rng.choice(PROBLEMS.get(service_id, [""])),
                    reference=reference(),
                    notice=False,
                )
            except BookingError:
                return False
            return True

        thursday = today + timedelta(days=2)
        booked = visit(customers[0], "heating_tuneup", "oskar", _at(business, thursday, 14))
        if not booked:
            raise RuntimeError("the demo customer's visit does not fit the calendar")

        _fill(business, rng, visit, customers, today - timedelta(days=170), today - timedelta(days=1), PAST_VISITS)
        _fill(business, rng, visit, customers[1:], today, today + timedelta(days=16), UPCOMING_VISITS)
        conn.execute("UPDATE appointments SET status = 'completed' WHERE end_min <= ?", (now,))


def _customer(
    conn: sqlite3.Connection, now: int, name: str, phone: str, area: str, address: str
) -> tuple[int, str, str]:
    cursor = conn.execute(
        "INSERT INTO customers (name, phone, area_id, address, source, created_at) VALUES (?, ?, ?, ?, 'sample', ?)",
        (name, phone, area, address, now),
    )
    return cursor.lastrowid, area, address


def _at(business: Business, day: date, hour: int, minute: int = 0) -> int:
    start = local_minutes(day, time(hour, minute), business.tz)
    assert start is not None
    return start


def _whole_day(business: Business, day: date) -> tuple[int, int]:
    return _at(business, day, 0), _at(business, day, 23, 45)


def _fill(business: Business, rng: random.Random, visit, customers, first: date, last: date, wanted: int) -> None:
    made = tries = 0
    span = (last - first).days
    while made < wanted and tries < wanted * 60:
        tries += 1
        day = first + timedelta(days=rng.randint(0, span))
        if business.office_hours(day) is None:
            continue
        service = rng.choice(list(business.services.values()))
        crew = [t.id for t in business.technicians.values() if service.skill in t.skills]
        start = _at(business, day, rng.randint(8, 16), rng.choice((0, 30)))
        made += visit(rng.choice(customers), service.id, rng.choice(crew), start)
    if made < wanted:
        raise RuntimeError(f"only {made} of {wanted} sample visits fit the calendar")


def rebuild(conn: sqlite3.Connection, business: Business) -> None:
    """Back to the untouched sample data, in place, so that open connections keep working."""
    with write(conn):
        for table in (
            "events",
            "messages",
            "tickets",
            "calls",
            "occupancy",
            "appointments",
            "customers",
            "time_off",
            "failed_checks",
        ):
            conn.execute(f"DELETE FROM {table}")
    build(conn, business)


def create(path: Path | str, business: Business) -> sqlite3.Connection:
    """A new sample database at this path. An existing one is emptied first."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)  # names, addresses and numbers: for this user only
    conn = connect(path, create=True)
    rebuild(conn, business)
    return conn
