"""The business file, the .env file and the sample data."""

from __future__ import annotations

import os
import re

import pytest

from frontdesk import seed
from frontdesk.config import DEFAULT_CONFIG, ConfigError, load_business
from frontdesk.env import load_env
from frontdesk.tools import hours_text
from tests.conftest import dump

GOOD = DEFAULT_CONFIG.read_text()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('mon = ["08:00", "18:00"]', 'mon = ["18:00", "08:00"]'),
        ('mon = ["08:00", "18:00"]', 'monday = ["08:00", "18:00"]'),
        ('mon = ["08:00", "18:00"]', 'mon = "all day"'),
        ("slot_step_minutes = 30", "slot_step_minutes = 20"),
        ("minutes = 90", "minutes = 100"),
        ("price_cents = 14500", "price_cents = 145.00"),
        ("price_cents = 8900", "price_cents = 0"),
        ('skill = "plumbing"', 'skill = "roofing"'),
        ('id = "northgate"', 'id = "millrace"'),
        ('id = "callout"', 'id = "leak_repair"'),
        ("[emergency.gas]", "[emergency.gass]"),
        ("max_turns = 40", "max_turn = 40"),
        ('on_call_number = "+12025550199"', 'on_call_number = "+12025550198"'),  # the chat texts still give the old one
        ('spoken_name = "Copperwren Plumbing and Heating"', ""),
    ],
)
def test_a_wrong_business_file_stops_the_start(tmp_path, old, new):
    assert old in GOOD
    path = tmp_path / "business.toml"
    path.write_text(GOOD.replace(old, new))
    with pytest.raises(ConfigError):
        load_business(path)


def test_hours_in_words(business):
    assert hours_text(business) == "Monday to Friday from 8 AM to 6 PM and Saturday from 9 AM to 1 PM"


def test_env_file(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", {"PORT": "1"})
    path = tmp_path / ".env"
    path.write_text("# a comment\nPORT=2\nHOST = 127.0.0.1  # local\nexport A=\"x # y\"\nEMPTY=\nnot a line\nB='1'\n")
    load_env(path)
    load_env(tmp_path / "missing")
    assert os.environ == {"PORT": "1", "HOST": "127.0.0.1", "A": "x # y", "B": "1"}


def test_the_sample_is_the_same_every_time_and_obviously_invented(business, conn):
    before = dump(conn, "customers", "appointments", "occupancy")
    seed.rebuild(conn, business)
    assert dump(conn, "customers", "appointments", "occupancy") == before
    customers = conn.execute("SELECT * FROM customers").fetchall()
    assert len(customers) == 200 == len({c["phone"] for c in customers}) == len({c["name"] for c in customers})
    assert all(re.fullmatch(r"\+1\d{3}55501\d\d", c["phone"]) for c in customers)
    assert not {c["phone"] for c in customers} & {seed.NEW_CALLER, seed.STRANGER}
    assert all(area.zip.startswith("004") for area in business.areas.values())
