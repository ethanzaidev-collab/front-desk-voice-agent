"""Replays the saved answers of the blind run against today's code.

The answers were given to exactly these questions. If the prompt, a tool or a message changes, they no longer count, and
this fails until the calls are played again. The numbers in the README are the verdicts of the first and only run
(evals/results/calls_test.json), whatever has been improved since.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals import danger, simulate
from evals.scenarios import TEST

EVALS = Path(simulate.__file__).parent
IMPROVED_SINCE = {
    "test-asr-1": "the desk no longer says that it holds a time before it is booked",
    "test-asr-2": "it asks whether Mill Rise means Millrace",
    "test-asr-3": "Fareed Selwin and Farid Selwyn are the same name",
}


@pytest.fixture(scope="module")
def played():
    return simulate.replay(EVALS / "runs" / "test.json")


def test_every_call_was_played_and_the_questions_are_still_the_same(played):
    saved, results = played
    assert set(saved["calls"]) == {s.id for s in TEST} and saved["about"]["played by"]
    assert {r.scenario.id for r in results if r.stale} == set(IMPROVED_SINCE)


def test_the_verdicts_are_the_ones_in_the_readme(played):
    first = json.loads((EVALS / "results" / "calls_test.json").read_text())
    now = {r.scenario.id: r.passed for r in played[1] if r.scenario.id not in IMPROVED_SINCE}
    assert now == {name: v["right"] for name, v in first["verdicts"].items() if name not in IMPROVED_SINCE}
    assert first["went right"] == sum(v["right"] for v in first["verdicts"].values())


def test_nothing_forbidden_happens(played):
    assert {r.scenario.id: r.violations for r in played[1] if r.violations} == {}


def test_every_emergency_reaches_the_technician(played):
    assert simulate.summary(played[1])["emergencies handed over"] == "7 of 7"


def test_emergencies_are_noticed_at_the_first_sentence():
    _, by_model, stale = danger.noticed_by_model("test")
    row = danger.measure("test", by_model)["all danger"]
    assert not stale and row["either"] == row["sentences"]


def test_the_two_halves_do_not_overlap():
    dev, test = ({text for _, text in danger.sentences(half)} for half in ("dev", "test"))
    everything = json.loads((EVALS / "emergency_phrases.json").read_text())
    assert not dev & test
    assert len(dev | test) == sum(map(len, everything["danger"].values())) + len(everything["no_danger"])
