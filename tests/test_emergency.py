"""The keyword half of emergency recognition. Its recall on sentences by another author is measured in evals/danger.py."""

from __future__ import annotations

import time

import pytest

from frontdesk.emergency import detect, shouted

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


@pytest.mark.parametrize(
    "said",
    [
        "There is a gas smell in the hallway.",
        "It smells like gas.",
        "Something smells like rotten eggs in here.",
        "My carbon monoxide alarm is beeping.",
        "The CO detector went off.",
        "Water is coming through the ceiling.",
        "The basement is flooding.",
        "A pipe burst in the kitchen.",
        "There's water everywhere.",
        "My basement has a foot of water in it.",
        "It's raining in my living room.",
        "The water is up to my ankles.",
        "There's smoke coming out of the furnace.",
        "I see sparks at the water heater.",
        "The boiler is on fire.",
        "Something is burning behind the panel.",
        "The outlet is smoking.",
        "My wife fainted next to the furnace.",
        "My husband is unconscious and the heater is on.",
        "We all feel dizzy.",
        "The hose came off the washer and water is going everywhere.",
        "I can't turn the water off.",
        "The gas pipe is leaking.",
        "I think we hit a gas line.",
        "The furnace just exploded.",
        "The pipe you repaired last week just burst again",
        "Water is dripping through the ceiling onto the fuse box",
        "It's leaking from the bathroom ceiling",
        "The battery is new but the alarm keeps beeping and I have a headache",
        "We have a new carbon monoxide detector and it won't stop beeping",
        "The detector goes crazy, and it's not the low battery chirp",
    ],
)
def test_more_ways_to_say_it(said):
    assert detect(said) is not None


@pytest.mark.parametrize(
    "said",
    [
        "The pilot light went out and there's no hot water coming.",
        "My water heater is broken, no hot water since Monday.",
        "I was sick last week so I missed the furnace visit.",
        "The tap in the kitchen drips all night.",
        "Our boiler makes a loud banging noise.",
        "Can you install a gas stove for us?",
        "Do you do gas line work?",
        "The heater broke and it's cold in here, my kids are freezing.",
        "I'd like a quote for a new water heater, gas or electric.",
        "How much is it to replace a broken tap?",
        "The toilet won't stop running.",
        "The faucet won't shut off all the way, it drips.",
        "My drain smells bad.",
        "The kitchen sink stinks.",
        "There's a funny smell from the drain in the bathroom.",
        "Can you put in a carbon monoxide detector?",
        "My smoke alarm needs a new battery.",
        "I need the furnace checked before winter, everyone says so.",
        "My husband was home sick when your technician came to fix the boiler.",
        "The water pressure in the shower is weak.",
        "Is the call-out fee charged everywhere?",
        "The main line is slow, probably roots.",
        "The heater split system needs a service.",
        "Water comes out brown in the tub.",
        "The water coming out of the tap is cloudy.",
        "I can hear water running in the wall at night.",
        "My alarm goes off at six so call after that.",
        "The fireplace needs a service.",
        "We have a fire place insert, gas.",
        "Is it loud when you replace the boiler?",
        "The detector chirps because of the battery.",
        "You replaced a burst pipe for us last year.",
    ],
)
def test_ordinary_work_with_dangerous_words(said):
    assert detect(said) is None


@pytest.mark.parametrize(
    "words", ["smell ", "a ", "water gas smell sick ", "it ", "fire ", " ", "help fire! ", "pipe x ", "sewage water "]
)
def test_no_sentence_takes_long(words):
    """These rules run while the caller waits, on whatever the caller says."""
    start = time.perf_counter()
    detect((words * 2000)[:2000])
    assert time.perf_counter() - start < 0.2


def test_a_single_shouted_word():
    assert shouted("Gas!") == shouted("Guess") == shouted("gaff.") == "gas"
    assert shouted("Smoke!") == shouted("Smoking.") == "fire"
    assert not any(map(shouted, ["Yes", "Gosh!", "Good", "Guess what", "", "Goodbye", "Glass", "No"]))
