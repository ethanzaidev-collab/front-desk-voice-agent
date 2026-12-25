"""The calendar. An oracle written separately from the scheduler decides what is bookable, and the two must agree."""

from __future__ import annotations

import random
import threading
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta

import pytest

from frontdesk.booking import BookingError, Scheduler
from frontdesk.config import WEEKDAYS
from frontdesk.db import connect, write
from frontdesk.times import FixedClock, day_bounds, local_minutes, to_local, to_minutes
from tests.conftest import dump


@pytest.fixture
def scheduler(business, conn, clock):
    return Scheduler(business, conn, clock)


def visit(start, technician="marcus", service="leak_repair", area="millrace", **more):
    return {
        "customer_id": 2,
        "service_id": service,
        "area_id": area,
        "address": "1 Kettle Lane",
        "technician_id": technician,
        "start": start,
        **more,
    }


def bookable(business, rows, off, now, technician_id, service_id, area_id, start) -> bool:
    """The rules of the business in the plainest form, on wall-clock datetimes."""
    b, tech, service = business.booking, business.technicians[technician_id], business.services[service_id]
    begins = datetime.fromtimestamp(start * 60, business.tz)
    ends = begins + timedelta(minutes=service.minutes)
    day = WEEKDAYS[begins.weekday()]
    if day not in business.hours or day not in tech.days or begins.date() in b.closed_dates:
        return False
    opens, closes = business.hours[day]
    if begins.time() < opens or begins.time() < tech.opens or ends.time() > closes or ends.time() > tech.closes:
        return False
    if ends.date() != begins.date() or begins.minute not in (0, 30) or service.skill not in tech.skills:
        return False
    if start - now < b.min_lead_minutes or (begins.date() - to_local(now, business.tz).date()).days > b.max_days_ahead:
        return False
    if any(t == technician_id and start < e and s < start + service.minutes for t, s, e in off):
        return False
    for other in rows:
        if other["technician_id"] != technician_id or other["status"] == "cancelled":
            continue
        gap = 15 if other["area_id"] == area_id else 30
        if other["start_min"] - (start + service.minutes) < gap and start - other["end_min"] < gap:
            return False
    return True


def test_every_start_time_is_judged_like_the_oracle(business, conn, clock, scheduler):
    """Two weeks, every quarter of an hour, every technician and service, two areas."""
    rows = conn.execute("SELECT * FROM appointments").fetchall()
    off = [(r["technician_id"], r["start_min"], r["end_min"]) for r in conn.execute("SELECT * FROM time_off")]
    now, today = to_minutes(clock.now()), clock.now().astimezone(business.tz).date()
    accepted = refused = 0
    for ahead in range(-1, 14):
        opens, _ = day_bounds(today + timedelta(days=ahead), business.tz)
        near = [r for r in rows if opens - 600 < r["start_min"] < opens + 2000]
        for start in range(opens + 7 * 60, opens + 19 * 60, 15):
            for technician in business.technicians.values():
                for service in business.services.values():
                    for area in ("millrace", "old-town"):
                        mine = scheduler._refusal(technician, service, business.areas[area], start, None, True) is None
                        theirs = bookable(business, near, off, now, technician.id, service.id, area, start)
                        assert mine == theirs, (technician.id, service.id, area, to_local(start, business.tz))
                        accepted, refused = accepted + mine, refused + (not mine)
    assert accepted > 500 and refused > 10_000


def test_everything_offered_can_be_booked(business, conn, clock, scheduler):
    today = clock.now().astimezone(business.tz).date()
    for ahead in range(0, 12):
        for service in business.services.values():
            for opening in scheduler.openings_on(today + timedelta(days=ahead), service, business.areas["quarry-hill"]):
                with pytest.raises(ZeroDivisionError), write(conn):  # undone again
                    scheduler.insert(**visit(opening.start, opening.technician_id, service.id, "quarry-hill"))
                    raise ZeroDivisionError


def test_sample_calendar_has_no_overlap(business, conn):
    by_tech: dict[str, list] = {}
    for row in conn.execute("SELECT * FROM appointments WHERE status != 'cancelled' ORDER BY start_min"):
        by_tech.setdefault(row["technician_id"], []).append(row)
    assert sum(map(len, by_tech.values())) == 571
    for rows in by_tech.values():
        for before, after in zip(rows, rows[1:], strict=False):
            needed = 15 if before["area_id"] == after["area_id"] else 30
            assert after["start_min"] - before["end_min"] >= needed


def test_twenty_callers_one_slot(business, db_path, clock):
    start = local_minutes(date(2027, 1, 13), time(9), business.tz)
    results, barrier = [], threading.Barrier(20)

    def caller(n):
        mine = connect(db_path)
        try:
            barrier.wait()
            Scheduler(business, mine, clock).book(request_key=f"caller-{n}", **visit(start, "tomas"))
            results.append("booked")
        except BookingError as error:
            results.append(error.code)
        finally:
            mine.close()

    threads = [threading.Thread(target=caller, args=(n,)) for n in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["booked"] + ["slot_taken"] * 19


def test_random_storm_never_double_books(business, db_path, clock):
    """Threads book, move and cancel at random. Afterwards the calendar must still satisfy every rule."""
    today = clock.now().astimezone(business.tz).date()
    crashes = []

    def worker(n):
        rng, mine = random.Random(n), connect(db_path)
        scheduler, own = Scheduler(business, mine, clock), []
        try:
            for i in range(40):
                day = today + timedelta(days=rng.randint(1, 4))
                start = day_bounds(day, business.tz)[0] + 60 * rng.randint(8, 16) + rng.choice((0, 30))
                tech = rng.choice(("marcus", "tomas", "dana"))
                try:
                    if own and rng.random() < 0.3:
                        scheduler.reschedule(rng.choice(own), 2, tech, start)
                    elif own and rng.random() < 0.2:
                        scheduler.cancel(own.pop(), 2)
                    else:
                        own.append(scheduler.book(request_key=f"{n}-{i}", **visit(start, tech))["id"])
                except BookingError:
                    pass
        except Exception as error:  # noqa: BLE001 - anything else is a failure of the test
            crashes.append(repr(error))
        finally:
            mine.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not crashes
    conn = connect(db_path)
    test_overlap = conn.execute(
        "SELECT COUNT(*) FROM appointments a JOIN appointments b ON a.technician_id = b.technician_id AND a.id < b.id"
        " AND a.start_min < b.end_min AND b.start_min < a.end_min"
        " WHERE a.status != 'cancelled' AND b.status != 'cancelled'"
    ).fetchone()[0]
    assert test_overlap == 0
    # The held cells are exactly the cells of the visits that stand.
    held = {tuple(r) for r in conn.execute("SELECT technician_id, cell, appointment_id FROM occupancy")}
    expected = {
        (r["technician_id"], cell, r["id"])
        for r in conn.execute("SELECT * FROM appointments WHERE status != 'cancelled'")
        for cell in range(r["start_min"] // 15, r["end_min"] // 15)
    }
    assert held == expected
    conn.close()


def test_the_database_refuses_even_if_the_code_does_not(business, conn, scheduler, monkeypatch):
    start = local_minutes(date(2027, 1, 13), time(9), business.tz)
    scheduler.book(request_key="first", **visit(start, "tomas"))
    monkeypatch.setattr(Scheduler, "_refusal", lambda *a, **k: None)
    before = dump(conn)
    with pytest.raises(BookingError, match="slot_taken"):
        scheduler.book(request_key="second", **visit(start + 45, "tomas"))
    assert dump(conn) == before


def test_same_request_twice_is_one_booking(business, conn, scheduler):
    start = local_minutes(date(2027, 1, 13), time(9), business.tz)
    first = scheduler.book(request_key="again", **visit(start, "tomas"))
    before = dump(conn)
    assert tuple(scheduler.book(request_key="again", **visit(start, "tomas"))) == tuple(first)
    assert dump(conn) == before


def test_failed_move_changes_nothing(business, conn, scheduler):
    day = date(2027, 1, 13)
    a = scheduler.book(request_key="a", **visit(local_minutes(day, time(9), business.tz), "tomas"))
    scheduler.book(request_key="b", **visit(local_minutes(day, time(13), business.tz), "tomas"))
    before = dump(conn)
    for start in (time(13), time(12), time(3), time(17, 30)):
        with pytest.raises(BookingError):
            scheduler.reschedule(a["id"], 2, "tomas", local_minutes(day, start, business.tz))
    assert dump(conn) == before


def test_a_visit_can_move_onto_its_own_time(business, scheduler):
    day = date(2027, 1, 13)
    row = scheduler.book(request_key="a", **visit(local_minutes(day, time(9), business.tz), "tomas"))
    later = local_minutes(day, time(9, 30), business.tz)
    assert scheduler.reschedule(row["id"], 2, "tomas", later)["start_min"] == later


def test_cancelled_time_is_free_again(business, scheduler):
    start = local_minutes(date(2027, 1, 13), time(9), business.tz)
    row = scheduler.book(request_key="a", **visit(start, "tomas"))
    scheduler.cancel(row["id"], 2)
    assert scheduler.book(request_key="b", **visit(start, "tomas"))["status"] == "booked"


@pytest.mark.parametrize("change", ["reschedule", "cancel"])
def test_only_the_owner_and_only_the_future(business, conn, scheduler, change):
    now = to_minutes(scheduler.clock.now())
    past = conn.execute("SELECT * FROM appointments WHERE start_min < ? LIMIT 1", (now,)).fetchone()
    coming = conn.execute("SELECT * FROM appointments WHERE start_min > ? LIMIT 1", (now + 3000,)).fetchone()
    before = dump(conn)
    free = local_minutes(date(2027, 1, 13), time(9), business.tz)
    more = ("tomas", free) if change == "reschedule" else ()
    with pytest.raises(BookingError, match="not_changeable"):
        getattr(scheduler, change)(past["id"], past["customer_id"], *more)
    with pytest.raises(BookingError, match="not_found"):
        getattr(scheduler, change)(coming["id"], coming["customer_id"] + 1, *more)
    assert dump(conn) == before


def night_shift(business):
    """Open around the clock changes, which the real office never is."""
    crew = {
        k: replace(t, days=frozenset(WEEKDAYS), opens=time(0), closes=time(8)) for k, t in business.technicians.items()
    }
    return replace(business, hours=dict.fromkeys(WEEKDAYS, (time(0), time(8))), technicians=crew)


def test_spring_clock_change(business, conn):
    """On March 14th, 2027 the clock jumps from 2 to 3. Nothing may be offered in the hour that does not exist."""
    night, day = night_shift(business), date(2027, 3, 14)
    scheduler = Scheduler(night, conn, FixedClock(datetime(2027, 3, 12, 12, tzinfo=UTC)))
    starts = [
        to_local(o.start, night.tz)
        for o in scheduler.openings_on(day, night.services["heating_repair"], night.areas["millrace"])
    ]
    assert {s.hour for s in starts} == {0, 1, 3, 4, 5, 6}
    assert len(starts) == len(set(starts))  # 2 AM must not come back as a second 3 AM
    first = scheduler.book(
        request_key="dst", **visit(to_minutes(starts[0].replace(hour=1, minute=0)), "dana", "heating_repair")
    )
    assert first["end_min"] - first["start_min"] == 120  # two real hours: from 1 AM to 4 AM on the wall
    assert to_local(first["end_min"], night.tz).hour == 4


def test_autumn_clock_change(business, conn):
    """On November 7th, 2027 the hour from 1 to 2 happens twice. It is offered once."""
    night, day = night_shift(business), date(2027, 11, 7)
    scheduler = Scheduler(night, conn, FixedClock(datetime(2027, 11, 5, 12, tzinfo=UTC)))
    starts = [o.start for o in scheduler.openings_on(day, night.services["heating_tuneup"], night.areas["millrace"])]
    said = [to_local(s, night.tz).replace(tzinfo=None) for s in starts]
    assert len(said) == len(set(said)) and starts == sorted(starts)
    assert day_bounds(day, night.tz)[1] - day_bounds(day, night.tz)[0] == 25 * 60


def test_search_explains_the_requested_day(business, conn, scheduler):
    def asked(day, **more):
        return scheduler.search("leak_repair", "millrace", day, **more)

    assert asked(date(2027, 1, 17)).requested == "closed"  # Sunday
    assert asked(date(2027, 1, 18)).requested == "closed"  # a holiday in the business file
    assert asked(date(2027, 1, 11)).requested == "past"
    assert asked(date(2027, 6, 1)).openings == () and asked(date(2027, 6, 1)).requested == "too_far"
    assert asked(date(2027, 1, 13)).requested == "open"
    with write(conn):
        conn.execute(
            "INSERT INTO time_off (technician_id, start_min, end_min, reason) SELECT DISTINCT technician_id, ?, ?, 'x'"
            " FROM appointments",
            day_bounds(date(2027, 1, 13), business.tz),
        )
    full = asked(date(2027, 1, 13))
    assert full.requested == "full" and to_local(full.openings[0].start, business.tz).date() > date(2027, 1, 13)
