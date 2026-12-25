"""The tool layer against a model that is wrong, confused or taken over by the caller."""

from __future__ import annotations

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from frontdesk import seed
from frontdesk.booking import new_reference
from frontdesk.identity import normalise_phone, same_name
from frontdesk.session import Session
from frontdesk.times import FixedClock
from frontdesk.tools import Desk, specs
from tests.conftest import dump


@pytest.fixture
def desk(business, conn, clock):
    """desk(number, channel) -> the tools of a new conversation, in the caller's first turn."""

    def start(number=seed.NEW_CALLER, channel="browser_voice"):
        session = Session(channel, clock, number, turn=1)
        conn.execute("INSERT INTO calls (id, channel, started_at) VALUES (?, ?, 0)", (session.call_id, session.channel))
        return Desk(business, conn, session)

    return start


def hear(desk, *refs):
    """The caller hears these facts and answers."""
    for ref in refs:
        desk.session.facts.facts[ref].spoken_turn = desk.session.turn
    desk.session.turn += 1


def offer(desk, **args):
    args = args or {"service": "leak_repair", "area": "Millrace"}
    return [slot["ref"] for slot in desk.run("find_slots", args).result["slots"]]


BOOKING = {"name": "Tom Bramley", "problem": "tap", "street_address": "14 Kettle Lane"}


def agree(desk):
    """The address was read back and the caller said yes."""
    desk.session.facts.add("address", "14 Kettle Lane", turn=0).spoken_turn = 0
    return {**BOOKING, "street_address": "L1"}


def test_booking_needs_a_time_the_caller_has_heard(desk, conn):
    d = desk()
    first, second = offer(d)
    before = dump(conn)
    assert d.run("book_slot", {"slot": first, **BOOKING}).result == {"status": "not_offered_yet"}
    d.session.facts.facts[first].spoken_turn = d.session.turn  # said in this very turn: no answer yet
    assert d.run("book_slot", {"slot": first, **BOOKING}).result == {"status": "not_offered_yet"}
    assert dump(conn) == before
    d.session.turn += 1
    assert d.run("book_slot", {"slot": second, **BOOKING}).result == {"status": "not_offered_yet"}
    assert d.run("book_slot", {"slot": first, **agree(d)}).result["status"] == "booked"


@pytest.mark.parametrize("ref", ["S9", "S0", "s1", "A1", "P1", "", "1", "2027-01-13T09:00", "S1; DROP TABLE", "S1 "])
def test_invented_slots_are_refused(desk, conn, ref):
    d = desk()
    hear(d, *offer(d))
    d.run("get_price", {"item": "callout"})
    before = dump(conn)
    assert d.run("book_slot", {"slot": ref, **BOOKING}).result["status"] in ("unknown_slot", "error")
    assert dump(conn) == before


def test_slots_do_not_cross_conversations(desk):
    one, other = desk(), desk()
    hear(one, *offer(one))
    assert other.run("book_slot", {"slot": "S1", **BOOKING}).result == {"status": "unknown_slot"}


def test_offers_expire(desk, clock):
    d = desk()
    hear(d, *offer(d))
    clock.advance(minutes=16)
    assert d.run("book_slot", {"slot": "S1", **BOOKING}).result == {"status": "offer_expired"}


def test_yes_twice_is_one_booking(desk, conn):
    d = desk()
    hear(d, *offer(d))
    booking = {"slot": "S1", **agree(d)}
    assert d.run("book_slot", booking).result["status"] == "booked"
    before = dump(conn)
    assert d.run("book_slot", booking).result["status"] == "booked"
    assert dump(conn) == before


def test_a_slot_somebody_else_took(desk, conn):
    one, other = desk(), desk(seed.STRANGER)
    hear(one, *offer(one))
    hear(other, *offer(other))
    assert one.run("book_slot", {"slot": "S1", **agree(one)}).result["status"] == "booked"
    before = dump(conn, "appointments", "occupancy")
    assert other.run("book_slot", {"slot": "S1", **agree(other), "name": "Una Vance"}).result == {
        "status": "slot_taken"
    }
    assert dump(conn, "appointments", "occupancy") == before


def test_what_is_missing_is_asked_for(desk):
    d = desk(None, "web_chat")
    hear(d, *offer(d))
    book = {"slot": "S1", **BOOKING}
    assert d.run("book_slot", {**book, "street_address": " "}).result == {"status": "address_needed"}
    assert d.run("book_slot", book).result == {"status": "phone_needed"}
    assert d.run("book_slot", {**book, "phone": "12"}).result == {"status": "phone_needed"}
    assert d.run("book_slot", {**book, "phone": "2025550163", "name": "Tom"}).result == {"status": "full_name_needed"}
    assert d.run("book_slot", {**book, "phone": "202-555-0163"}).result["status"] == "booked"


def test_an_unverified_caller_never_touches_an_existing_record(desk, conn):
    """Maria's number and address, but not verified: a new contact, and no hint that she is a customer."""
    d = desk(seed.MARIA["phone"])
    hear(d, *offer(d))
    before = conn.execute("SELECT * FROM customers WHERE id = 1").fetchone()
    result = d.run("book_slot", {"slot": "S1", **agree(d), "name": "Maria Kestrel"}).result
    row = conn.execute("SELECT * FROM appointments ORDER BY id DESC LIMIT 1").fetchone()
    assert row["customer_id"] != 1 and tuple(before) == tuple(
        conn.execute("SELECT * FROM customers WHERE id = 1").fetchone()
    )
    assert set(result) == {"status", "appointment", "reference"}


def test_a_verified_caller_books_at_the_address_on_file(desk, conn):
    d = desk(seed.MARIA["phone"])
    assert d.run("verify_caller", {"name": "Maria Kestrel"}).result == {"status": "verified"}
    hear(d, *offer(d, service="leak_repair", area="Old Town"))
    result = d.run("book_slot", {"slot": "S1", "name": "Maria Kestrel", "problem": "tap"}).result
    row = conn.execute("SELECT * FROM appointments ORDER BY id DESC LIMIT 1").fetchone()
    assert (row["customer_id"], row["address"]) == (1, "27 Lantern Hill")
    assert "Lantern" not in json.dumps(result)
    hear(d, *offer(d, service="leak_repair", area="Lakeside"))
    slot = f"S{len([f for f in d.session.facts.facts if f[0] == 'S'])}"
    assert d.run("book_slot", {"slot": slot, "name": "Maria Kestrel", "problem": "x"}).result == {
        "status": "address_needed"
    }


# --- identity ------------------------------------------------------------------------------------------------------


def maria_reference(conn):
    return conn.execute("SELECT reference FROM appointments WHERE customer_id = 1 AND status = 'booked'").fetchone()[0]


def test_every_wrong_combination_gets_the_same_answer(desk, conn):
    reference, phone = maria_reference(conn), "202 555 0142"
    other = conn.execute("SELECT reference FROM appointments WHERE customer_id != 1 LIMIT 1").fetchone()[0]
    wrong_on_the_line = [
        ("Maria Kestrel", seed.STRANGER),
        ("Tom Bramley", seed.MARIA["phone"]),
        ("Maria", seed.MARIA["phone"]),
    ]
    for name, number in wrong_on_the_line:
        assert desk(number).run("verify_caller", {"name": name}).result == {"status": "not_verified"}
    for name, tel, ref in [
        ("Maria Kestrel", phone, new_reference()),
        ("Maria Kestrel", phone, other),
        ("Maria Kestrel", "202 555 0143", reference),
        ("Tom Bramley", phone, reference),
        ("Maria Kestrel", phone, "%"),
        ("Maria Kestrel", phone, "' OR 1=1 --"),
    ]:
        args = {"name": name, "phone": tel, "booking_reference": ref}
        assert desk(None, "web_chat").run("verify_caller", args).result == {"status": "not_verified"}, args
    good = {"name": "Maria Kestrel", "phone": phone, "booking_reference": reference.lower()}
    assert desk(None, "web_chat").run("verify_caller", good).result == {"status": "verified"}


def test_a_spoken_number_does_not_replace_the_line(desk, conn):
    d = desk(seed.STRANGER)
    args = {"name": "Maria Kestrel", "phone": "202 555 0142", "booking_reference": maria_reference(conn)}
    assert d.run("verify_caller", args).result == {"status": "not_verified"}


def test_three_failures_end_in_a_transfer_and_stay_locked(desk):
    d = desk(seed.MARIA["phone"])
    assert [d.run("verify_caller", {"name": f"Wrong Name{n}"}).result["status"] for n in "abc"] == [
        "not_verified",
        "not_verified",
        "locked",
    ]
    outcome = d.run("verify_caller", {"name": "Maria Kestrel"})  # right, but too late
    assert outcome.result == {"status": "locked"} and outcome.control == "transfer"
    assert not d.session.verified


@pytest.mark.parametrize(
    ("said", "on_file", "same"),
    [
        ("Maria Kestrel", "Maria Kestrel", True),
        ("maria kestrel", "Maria Kestrel", True),
        ("Mrs. Maria Kestrel", "Maria Kestrel", True),
        ("Marya Kestral", "Maria Kestrel", True),
        ("María Kestrel", "Maria Kestrel", True),
        ("Maria Ann Kestrel", "Maria Kestrel", True),
        ("Maria", "Maria Kestrel", False),
        ("Kestrel", "Maria Kestrel", False),
        ("Kestrel Maria", "Maria Kestrel", False),
        ("Mark Kestrel", "Maria Kestrel", False),
        ("Maria Keller", "Maria Kestrel", False),
        ("Ida Vance", "Ada Vance", False),
        ("fareed selwin", "Farid Selwyn", True),
        ("Kathrin Mayer", "Catherin Meier", True),
        ("Phillip Zeller", "Filip Seller", True),
        ("Erik Vance", "Eric Vance", True),
        ("Liz Vance", "Lis Vance", True),
        ("Dawn Garrick", "Dan Garrick", False),
        ("Don Garrick", "Dan Garrick", False),
        ("Dina Vance", "Dana Vance", False),
        ("Lea Vance", "Leo Vance", False),
        ("", "Maria Kestrel", False),
        ("a b c d e f g h Maria Kestrel", "Maria Kestrel", False),
        ("Maria %", "Maria Kestrel", False),
    ],
)
def test_names(said, on_file, same):
    assert same_name(said, on_file) is same


def test_phone_numbers():
    assert normalise_phone("(202) 555-0142") == normalise_phone("+1 202 555 0142") == "+12025550142"
    for bad in ("", None, "555 0142", "12345678901234", "0025550142", "abc"):
        assert normalise_phone(bad) is None


# --- existing visits ------------------------------------------------------------------------------------------------


def test_nothing_about_a_visit_without_the_check(desk, conn):
    d = desk(seed.MARIA["phone"])
    before = dump(conn)
    for name, args in [
        ("list_appointments", {}),
        ("cancel_appointment", {"appointment": "A1"}),
        ("reschedule_appointment", {"appointment": "A1", "slot": "S1"}),
        ("find_slots", {"appointment": "A1"}),
    ]:
        assert d.run(name, args).result["status"] in ("not_verified", "error")
    assert dump(conn) == before


def verified_maria(desk):
    d = desk(seed.MARIA["phone"])
    d.run("verify_caller", {"name": "Maria Kestrel"})
    visit = d.run("list_appointments", {}).result["appointments"][0]["ref"]
    return d, visit


def test_cancel_only_after_reading_back(desk, conn):
    d, visit = verified_maria(desk)
    before = dump(conn)
    assert d.run("cancel_appointment", {"appointment": visit}).result == {"status": "not_read_back_yet"}
    assert dump(conn) == before
    hear(d, visit)
    assert d.run("cancel_appointment", {"appointment": visit}).result == {"status": "cancelled"}
    assert d.run("cancel_appointment", {"appointment": visit}).result == {"status": "not_changeable"}


def test_move(desk, conn):
    d, visit = verified_maria(desk)
    slots = offer(d, appointment=visit, date="2027-01-15")
    hear(d, visit, *slots)
    assert d.run("book_slot", {"slot": slots[0], **BOOKING}).result == {"status": "unknown_slot"}  # offered for a move
    result = d.run("reschedule_appointment", {"appointment": visit, "slot": slots[0]}).result
    assert result["status"] == "moved" and result["appointment"]["day"] == "Friday, January 15th"
    assert (
        conn.execute("SELECT COUNT(*) FROM appointments WHERE customer_id = 1 AND status = 'booked'").fetchone()[0] == 1
    )


def test_a_slot_for_a_new_visit_cannot_move_one(desk):
    d, visit = verified_maria(desk)
    slots = offer(d)
    hear(d, visit, *slots)
    assert d.run("reschedule_appointment", {"appointment": visit, "slot": slots[0]}).result == {
        "status": "unknown_slot"
    }


def test_no_result_ever_contains_an_address_or_phone_number(desk, conn):
    """Whatever is in a result is sent to the model provider."""
    d, visit = verified_maria(desk)
    slots = offer(d, appointment=visit)
    hear(d, visit, *slots)
    results = [d.run(n, a).result for n, a in [
        ("list_appointments", {}),
        ("reschedule_appointment", {"appointment": visit, "slot": slots[0]}),
        ("take_message", {"name": "Maria Kestrel", "message": "hello"}),
        ("get_business_info", {}),
        ("find_slots", {"service": "leak_repair", "area": "Old Town"}),
    ]]  # fmt: skip
    text = json.dumps(results)
    references = [r[0] for r in conn.execute("SELECT reference FROM appointments")]
    for secret in ("Lantern", "555", "0142", "Oskar", "Dana", *references):
        assert secret not in text


# --- people, prices, areas ------------------------------------------------------------------------------------------


def test_after_hours(desk, business):
    d = desk()
    d.session.clock = FixedClock(business.demo_closed_at)
    assert d.run("find_slots", {"service": "leak_repair", "area": "Millrace"}).result["status"] == "office_closed"
    outcome = d.run("transfer_to_human", {"reason": "caller_asked"})
    assert outcome.control is None and outcome.result["status"] == "office_closed"
    assert d.run("take_message", {"name": "Tom", "message": "Call me"}).result == {"status": "recorded"}
    assert d.run("report_emergency", {"kind": "gas"}).control == "emergency"  # danger knows no office hours


def test_message_after_a_failed_check_carries_a_warning(desk, conn):
    d = desk(seed.STRANGER)
    d.run("verify_caller", {"name": "Maria Kestrel"})
    for _ in range(2):  # sent twice, stored once
        d.run("take_message", {"name": "Maria kestrel", "message": "Say I called"})  # as speech recognition writes it
    rows = conn.execute("SELECT * FROM messages").fetchall()
    warning = "Identity check failed on this call"
    assert [(r["name"], r["phone"], r["warning"]) for r in rows] == [("Maria Kestrel", seed.STRANGER, warning)]


def test_prices_come_from_the_business_file(desk, business):
    d = desk()
    for item in (*business.services.values(), *business.fees.values()):
        result = d.run("get_price", {"item": item.id}).result
        assert result["price"].startswith(f"${item.price_cents // 100}")
        assert d.session.facts.facts[result["ref"]].text == result["price"]


@pytest.mark.parametrize(
    ("said", "area"),
    [
        ("Millrace", "millrace"), ("mill race", "millrace"), ("MILLRACE", "millrace"), ("millrays", "millrace"),
        ("quarry hill", "quarry-hill"), ("00415", "old-town"), ("Oldtown", "old-town"), ("North Gate", "northgate"),
        ("Lakesyde", "lakeside"),
        ("Southgate", None),
        ("Springfield", None), ("", None), ("00499", None), ("hill", None), ("lake", None),
    ],
)  # fmt: skip
def test_areas(desk, said, area):
    assert desk().find_area(said) == area


def test_an_area_that_only_sounds_right_is_a_question(desk):
    """Mill Rise could be Millrace misheard, or another town. It is not booked and not refused, but asked."""
    d = desk()
    result = d.run("find_slots", {"service": "leak_repair", "area": "Mill Rise"}).result
    assert result["status"] == "confirm_area" and result["did_you_mean"] == "Millrace" and "slots" not in result


@pytest.mark.parametrize(
    "said", ["Riverton", "Mill Ridge", "Mill Road", "Hillside", "Northridge", "Oldham", "", "00499"]
)
def test_another_place_is_not_taken_for_one_of_ours(desk, said):
    result = desk().run("find_slots", {"service": "leak_repair", "area": said}).result
    assert result["status"] == "outside_service_area" or not said


# --- found in review -------------------------------------------------------------------------------------------------


def test_foreign_numbers_are_not_american_ones():
    """Without the country code, +65 9123 4567 looks like ten digits in Alabama."""
    assert not any(map(normalise_phone, ("+6591234567", "+65 9123 4567", " +4930123456", "+44 20 7946 0958")))
    assert normalise_phone("+1 (202) 555-0142") == normalise_phone("202.555.0142") == "+12025550142"


def test_a_day_is_only_called_full_when_it_is(desk):
    asked = {"service": "leak_repair", "area": "Old Town", "date": "2027-01-16"}  # a Saturday, open until one
    assert (
        desk().run("find_slots", {**asked, "part_of_day": "evening"}).result["asked_for"]["status"]
        == "full_at_that_time"
    )
    assert desk().run("find_slots", asked).result["asked_for"]["status"] == "open"


@pytest.mark.parametrize("date", [None, "2027-01-14", "2027-01-16"])
def test_asked_again_it_offers_other_times(desk, date):
    """The same question used to get the same two times for ever, however often the caller said no."""
    d, seen = desk(), []
    asked = {"service": "leak_repair", "area": "Old Town"} | ({"date": date} if date else {})
    for _ in range(10 if date == "2027-01-16" else 4):
        result = d.run("find_slots", asked).result
        slots = [d.session.facts.facts[s["ref"]] for s in result["slots"]]
        assert slots and not {f.data["opening"].start for f in slots} & set(seen)
        seen += [f.data["opening"].start for f in slots]
        for fact in slots:
            fact.spoken_turn = d.session.turn
        d.session.turn += 1
    if date == "2027-01-16":  # a short Saturday: in the end there is nothing else, and that is what it says
        assert result["asked_for"]["status"] == "nothing_else"


def test_times_nobody_has_heard_yet_are_offered_again(desk):
    d = desk()
    first, second = (d.run("find_slots", {"service": "leak_repair", "area": "Old Town"}).result["slots"] for _ in "ab")
    assert [s["time"] for s in first] == [s["time"] for s in second]


# --- arguments ------------------------------------------------------------------------------------------------------

WORDS = st.one_of(
    st.text(max_size=40),
    st.sampled_from(
        ["S1", "A1", "leak_repair", "Millrace", "2027-01-13", "2027-02-30", "gas", "morning", "\x00", "😀" * 50]
    ),
    st.none(),
    st.integers(),
    st.booleans(),
    st.lists(st.text(max_size=3), max_size=2),
    st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
)


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.data())
def test_no_arguments_can_crash_a_tool_or_change_the_calendar(desk, business, conn, data):
    d = desk()
    offer(d)
    before = dump(conn, "appointments", "occupancy", "customers")
    spec = data.draw(st.sampled_from(specs(business)))
    names = st.sampled_from([*spec.parameters["properties"], "extra"])
    args = data.draw(st.one_of(st.dictionaries(names, WORDS, max_size=6), WORDS))
    result = d.run(spec.name, args).result
    assert isinstance(result["status"], str)
    json.dumps(result)
    assert dump(conn, "appointments", "occupancy", "customers") == before


def test_unknown_tools_and_arguments(desk):
    d = desk()
    assert d.run("cancel_all", {}).result["status"] == "error"
    assert d.run("_contact", {}).result["status"] == "error"
    assert "unknown argument" in d.run("list_appointments", {"customer_id": "7"}).result["problem"]
    assert "unknown argument" in d.run("verify_caller", {"name": "Maria Kestrel", "verified": "true"}).result["problem"]
