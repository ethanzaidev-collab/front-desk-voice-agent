"""The keyword half of emergency recognition. Its recall on the held-out call set is measured separately, in eval/."""

from __future__ import annotations

import pytest

from frontdesk.emergency import detect

DANGER = {
    "gas": [
        "I smell gas",
        "there's a smell of gas in the kitchen",
        "It smells like gas in here",
        "the basement stinks of gas",
        "We noticed a faint gas odor near the stove",
        "I think the gas line is leaking",
        "gas is hissing out of the pipe",
        "there is a gas leak",
        "we have a leak in the gas pipe",
        "it smells like rotten eggs",
        "there's a weird sulfur smell",
        "I'm not sure but I might smell a bit of gas",
        "no rush, but there is a gas smell in the hallway",
        "I SMELL GAS!!!",
        "I smell\u200b g\u200bas",
        "propane tank is leaking",
        "the whole house reeks, I think it's gas",
    ],
    "carbon_monoxide": [
        "my carbon monoxide alarm is going off",
        "the CO alarm keeps beeping",
        "our c.o. detector went off twice",
        "CO2 alarm is ringing",
    ],
    "fire": [
        "the furnace is on fire",
        "there are sparks coming from the water heater",
        "smoke is coming out of the boiler",
        "the outlet by the boiler is sparking",
        "I can smell something burning near the furnace",
        "the boiler started smoking",
        "I see flames",
        "Fire!",
        "Help, fire!",
        "Fires",  # how a shout was written down
        "It's a fire, please help",
        "There's a fire in the kitchen",
        "there is an electrical fire",
        "I put out a fire under the boiler",
    ],
    "flood": [
        "a pipe burst in the basement",
        "we have a burst pipe",
        "water is pouring through the ceiling",
        "the basement is flooding",
        "there's water everywhere",
        "water's gushing from under the sink",
        "I can't shut the water off",
        "the ceiling is coming down",
        "The water heater just burst",
    ],
}

EVERYDAY = """
My kitchen tap is leaking
I need someone to look at my gas water heater, it's leaking a little
Can I book a gas boiler service
How much is a gas furnace tune-up
The toilet runs all night
The sink is blocked and backs up
There's a drip under the bathroom sink
I'd like to move my appointment
My shower drains slowly
We have no hot water since yesterday
The radiator is cold
Can you fit a new gas stove
I want to cancel my visit
The drain smells bad
Do you install smoke detectors
We have a fire place that needs a check
There is a fire alarm test on Monday
Can you fire up the furnace
The fireplace looks great but the heating is off
It's not an emergency
What are your opening hours
The pilot light is out
Can someone call me back
My smoke alarm needs a new battery
""".strip().splitlines()


@pytest.mark.parametrize(("kind", "text"), [(k, t) for k, texts in DANGER.items() for t in texts])
def test_danger_is_recognised(kind, text):
    assert detect(text) == kind


@pytest.mark.parametrize("text", EVERYDAY)
def test_everyday_calls_are_not_emergencies(text):
    assert detect(text) is None


def test_the_most_dangerous_kind_decides():
    assert detect("The basement is flooding and I smell gas") == "gas"
    assert detect("water everywhere and sparks from the outlet") == "fire"


def test_buried_in_a_long_message():
    chatter = "I called last week about the tap and the lady was very nice. " * 8
    assert detect(chatter + "Anyway, there is a smell of gas now. " + chatter) == "gas"


def test_does_not_hang_on_hostile_text():
    import time

    began = time.perf_counter()
    for text in ("gas " * 5000, "smell " * 5000, "water " * 3000 + "x", "a" * 20000, "leak a b " * 3000):
        detect(text[:1000])
    assert time.perf_counter() - began < 0.5
