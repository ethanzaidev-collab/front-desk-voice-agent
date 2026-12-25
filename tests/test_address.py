"""Addresses given out loud: matched by sound, read back, and only then used."""

from __future__ import annotations

import pytest

from frontdesk import seed
from frontdesk.address import resolve
from tests.conftest import Script, dump, spoken, use
from tests.test_tools import BOOKING, desk, hear, offer  # noqa: F401 - desk is a fixture


# Everything on the left was written by the speech recogniser from a synthetic voice reading the address on the right.
@pytest.mark.parametrize(
    ("heard", "meant"),
    [
        ("14-cat-o-lane", "14 Kettle Lane"),
        ("Fourteen cattle lane.", "14 Kettle Lane"),
        ("Fore cattle lane.", "4 Kettle Lane"),
        ("For a gable street.", "4 Gable Street"),
        ("For a copper rose.", "4 Copper Row"),
    ],
)
def test_what_the_recogniser_really_wrote(business, heard, meant):
    assert resolve(heard, business.streets).text == meant


@pytest.mark.parametrize(
    ("heard", "meant"),
    [
        ("It's twenty seven Lantern Hill", "27 Lantern Hill"),
        ("one twenty three ferrymans path", "123 Ferryman's Path"),
        ("twelve oh four Heron Walk", "1204 Heron Walk"),
        ("two hundred and five Anvil Road", "205 Anvil Road"),
        ("three hundred Anvil Road", "300 Anvil Road"),
        ("9b Larder Lane, please", "9B Larder Lane"),
        ("the 14th Kettle Lane", "14 Kettle Lane"),
        ("8 Skylark", "8 Skylark Close"),
        ("40 Old Pump Street apartment three", "40 Old Pump Street, apartment 3"),
        ("40 Old Pump Street, unit c", "40 Old Pump Street, apartment C"),
        ("14 Kettle Lane in Millrace", "14 Kettle Lane"),
    ],
)
def test_ways_to_say_it(business, heard, meant):
    assert resolve(heard, business.streets).text == meant


@pytest.mark.parametrize(
    ("heard", "problem"),
    [
        ("Kettle Lane", "number_missing"),
        ("", "number_missing"),
        ("202 555 0142 Kettle Lane", "number_missing"),
        ("14", "street_unknown"),
        ("14 Pennsylvania Avenue", "street_unknown"),
        ("14 lane", "street_unknown"),
        ("fourteen of the usual", "street_unknown"),
    ],
)
def test_no_guessing(business, heard, problem):
    found = resolve(heard, business.streets)
    assert (found.text, found.problem) == ("", problem)


def test_between_two_streets_that_sound_alike_it_asks():
    streets = ["Kettle Lane", "Kettle Road", "Cattle Lane", "Heron Walk"]
    assert resolve("14 Kettle", streets).problem == "street_unknown"
    assert resolve("14 cattle lane", streets).problem == "street_unknown"  # Kettle Lane sounds the same to a recogniser
    assert resolve("14 Kettle Road", streets).text == "14 Kettle Road"
    assert resolve("9 herring walk", streets).text == "9 Heron Walk"


def test_every_street_is_itself_and_far_from_the_others(business):
    for street in business.streets:
        assert resolve(f"14 {street}", business.streets).text == f"14 {street}"
        assert resolve(f"14 {street}", [s for s in business.streets if s != street]).text == ""


def test_nothing_is_booked_before_the_address_was_agreed(desk, conn):  # noqa: F811
    d = desk()
    hear(d, *offer(d))
    before = dump(conn)
    heard = {**BOOKING, "street_address": "14-cat-o-lane"}
    first = d.run("book_slot", {"slot": "S1", **heard}).result
    assert first["status"] == "confirm_address" and first["address"] == {"ref": "L1", "text": "14 Kettle Lane"}
    # Not said yet, only just said, or never handed out: no booking, and no new customer either.
    for ref, status in (("L1", "address_not_read_back_yet"), ("L7", "address_unclear")):
        assert d.run("book_slot", {"slot": "S1", **BOOKING, "street_address": ref}).result["status"] == status
    assert dump(conn) == before
    hear(d, "L1")
    booked = d.run("book_slot", {"slot": "S1", **BOOKING, "street_address": "L1", "name": "Tom bramley"}).result
    assert booked["status"] == "booked"
    row = conn.execute(
        "SELECT a.address, c.name FROM appointments a JOIN customers c ON c.id = customer_id ORDER BY a.id DESC"
    ).fetchone()
    assert tuple(row) == ("14 Kettle Lane", "Tom Bramley")


def test_after_three_tries_a_person_takes_over(desk):  # noqa: F811
    d = desk()
    hear(d, *offer(d))
    answers = [d.run("book_slot", {"slot": "S1", **BOOKING, "street_address": "14 milk"}).result for _ in range(3)]
    assert {a["status"] for a in answers} == {"address_unclear"}
    assert ["message" in a["next"] for a in answers] == [False, False, True]


def test_what_was_typed_is_taken_as_typed(desk, conn):  # noqa: F811
    d = desk(None, "web_chat")
    hear(d, *offer(d))
    book = {"slot": "S1", **BOOKING, "phone": "2025550163", "street_address": "Unit 5, 70 Riverside Mews"}
    assert d.run("book_slot", book).result["status"] == "booked"
    assert (
        conn.execute("SELECT address FROM appointments ORDER BY id DESC").fetchone()[0] == "Unit 5, 70 Riverside Mews"
    )


def test_a_correction_in_the_conversation(talk, conn):
    c = talk()
    for line in ("My tap is leaking, I'm in Millrace.", "The second one", "Tom Bramley"):
        c.turn(line)
    assert spoken(c.turn("Fourteen cattle lane")) == "That's 14 Kettle Lane. Is that right?"
    assert "street address" in spoken(c.turn("No"))
    assert spoken(c.turn("cattle lane")).startswith("Sorry, I didn't catch that.")
    assert spoken(c.turn("15 Kettle Lane")) == "That's 15 Kettle Lane. Is that right?"
    assert spoken(c.turn("No, 40 Kettle Lane")) == "That's 40 Kettle Lane. Is that right?"
    assert "You're booked for" in spoken(c.turn("Yes, that's right"))
    row = conn.execute("SELECT address FROM appointments WHERE call_id = ?", (c.session.call_id,)).fetchone()
    assert row["address"] == "40 Kettle Lane"


def test_the_model_cannot_write_the_address_itself(talk):
    slots = use("find_slots", service="leak_repair", area="Millrace")
    c = talk(Script(slots, "I'll send someone to 14 Kettle Lane.", "Which street is it?"), number=seed.NEW_CALLER)
    events = c.turn("Leak in Millrace, 14 Kettle Lane")
    assert [e["type"] for e in events].count("blocked") == 1 and spoken(events).endswith("Which street is it?")
