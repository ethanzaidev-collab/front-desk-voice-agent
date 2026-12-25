"""The README may only claim what was measured."""

from __future__ import annotations

from evals import report
from frontdesk.scenes import SCENES


def test_the_numbers_come_from_the_result_files():
    assert f"{report.START}\n{report.section()}\n{report.END}" in report.README.read_text()


def test_the_calls_are_counted_right():
    everyday, hard = (sum(s.hard is kind for s in SCENES.values()) for kind in (False, True))
    assert (everyday, hard, len(SCENES)) == (5, 5, 10)
    text = report.README.read_text()
    assert "**Ten ready-made calls" in text and "Five are everyday calls" in text and "Five test the desk" in text
