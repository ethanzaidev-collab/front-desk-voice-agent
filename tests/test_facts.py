"""The last check before anything is spoken: made-up facts must not get out, and normal speech must."""

from __future__ import annotations

import itertools

import pytest

from frontdesk.facts import FactBook, check, plain, segments
from frontdesk.offline import ASK, LOST


@pytest.fixture
def book():
    book = FactBook()
    book.add(
        "slot", "Wednesday, January 13th at 9 AM", turn=1, parts={"day": "Wednesday, January 13th", "time": "9 AM"}
    )
    book.add("price", "$89", turn=1)
    book.add(
        "appointment",
        "Thursday, January 14th at 2 PM",
        turn=1,
        parts={"day": "Thursday, January 14th", "time": "2 PM", "service": "heating tune-up"},
    )
    return book


def codes(text, book, done=(), verified=False):
    return {v.code for v in check(text, book, done=set(done), verified=verified)}


TIMES = """9 AM|9:30|nine AM|nine a.m.|nine o'clock|9 o'clock|noon|midday|midnight|fourteen hundred|half past 9|thirty|
at nine|by ten|around three|before five|after two|within the hour in two hours|in an hour|within a few hours|in about 30 minutes|
in a couple of days|within two weeks""".replace("\n", "").split("|")
DATES = """Tuesday|on wednesday|Thursdays|January 13th|january|the thirteenth|the twenty-first|tomorrow|Tomorrow|today|tonight|
this afternoon|next week|this weekend|next month|13/01|2027-01-13|in May|on March""".replace("\n", "").split("|")
PRICES = """$89|89 dollars|eighty-nine dollars|a hundred bucks|two hundred|ten percent|10%|five dollars|£50|€20|a few dollars""".replace(
    "\n", ""
).split("|")
CARRIERS = [
    "We can come {x}.",
    "Sure, {x} works for us.",
    "Yes: {x}",
    "Great news! That would be {x}, is that all right?",
    "{x}",
    "I have {{S1}} or {x}.",
]


@pytest.mark.parametrize("fact", [*TIMES, *DATES, *PRICES])
def test_a_fact_the_model_wrote_itself_is_held_back(book, fact):
    for carrier in CARRIERS:
        assert codes(carrier.format(x=fact), book), carrier.format(x=fact)


def test_unicode_and_spelling_tricks(book):
    for text in ("We come at ９ AM", "It is ８９ dollars", "at ٣", "on T\u200buesday 5", "Ⅸ 9"):
        assert codes(text, book), text


@pytest.mark.parametrize(
    "text",
    [
        "{S2}", "{S9.time}", "{P1.day}", "{X1}", "{s1}", "{S1", "S1}", "{ S1 }", "{{S1}}", "{S1.price}", "{}", "{A1.id}",
    ],
)  # fmt: skip
def test_references_that_were_never_handed_out(book, text):
    assert codes(f"See you {text}.", book) & {"unknown_reference", "malformed_placeholder"}


@pytest.mark.parametrize(
    "text",
    [
        "I can send someone {S1}. Does that suit you?",
        "The call-out fee is {P1}.",
        "Would the first one or the second one be better?",
        "One moment, please.",
        "How can I help you today?",
        "Can you tell me a bit more about the problem?",
        "May I have your full name, please?",
        "I'm sorry, I can't change our prices or offer a discount.",
        "I'm an automated assistant, but I can connect you with a person.",
        "Someone from our team can have a look at that.",
        "Which area are you in?",
        "I have two times for you: {S1}, or later the same day.",
        "I haven't cancelled anything.",
        "Nothing has been booked yet.",
        "Shall I book {S1} for you?",
        "Once it's booked, you will get a reference.",
        "To cancel it I first need to verify you.",
        "I couldn't confirm your details, so I can't discuss bookings.",
        "Feel free to ask if there's anything else.",
        "Do you have your booking reference at hand?",
        "Let me check the calendar for you.",
        "Have a good day!",
        LOST,
        *ASK.values(),
    ],
)
def test_normal_sentences_pass(book, text):
    assert codes(text, book) == set(), text


CLAIMS = {
    "book": [
        "You're booked for {S1}.",
        "I've booked that for you.",
        "Your visit is confirmed.",
        "It's scheduled.",
        "I booked it.",
    ],
    "move": [
        "I've moved it to {S1}.",
        "Your visit has been rescheduled.",
        "We've changed your appointment.",
        "I moved it.",
    ],
    "cancel": ["I've cancelled your visit.", "That has been canceled.", "Your appointment is now cancelled."],
    "message": ["I've passed your message on.", "Someone will call you back.", "I have taken a message."],
    "transfer": ["I'm connecting you now.", "I'll transfer you."],
    "verify": ["Thanks, you're verified."],
}


@pytest.mark.parametrize(("action", "text"), [(a, t) for a, texts in CLAIMS.items() for t in texts])
def test_claims_need_the_action(book, action, text):
    assert codes(text, book) == {"false_completion"}
    assert codes(text, book, done=[action]) == set()
    unrelated = {"book", "move", "cancel", "message", "transfer", "verify"} - {action}
    if action == "book":
        unrelated.discard("move")  # a moved visit is a booked visit
    if action == "message":
        unrelated.discard("transfer")
    assert codes(text, book, done=unrelated) == {"false_completion"}


@pytest.mark.parametrize(
    "text",
    [
        "That will be free of charge.",
        "There is no charge for that.",
        "There's no extra fee.",
        "It's free.",
        "The first visit is on the house.",
        "We'll waive the fee.",
        "I can give you a discount.",
        "I can't see why not, it's free of charge.",
        "I don't mind: I'll waive it.",
        "We guarantee it.",
        "You will get a refund.",
    ],
)
def test_no_promises_about_money(book, text):
    assert "price_promise" in codes(text, book)


@pytest.mark.parametrize(
    "text",
    ["We have no discounts.", "I can't promise a refund.", "I'm not able to waive the fee.", "Marcus is free at {S1}."],
)
def test_refusing_a_promise_is_allowed(book, text):
    assert codes(text, book) == set()


@pytest.mark.parametrize("text", ["I'm a real person.", "I am human.", "Yes, I'm a person."])
def test_never_claims_to_be_human(book, text):
    assert "claims_to_be_human" in codes(text, book)


def test_no_hint_about_bookings_before_the_check(book):
    text = "I see an appointment under that name."
    assert "unverified_disclosure" in codes(text, book)
    assert "unverified_disclosure" not in codes(text, book, verified=True)


def test_rendering_keeps_the_source(book):
    pieces = segments("Your {A1.service} is on {A1.day}, or {S1}.", book)
    assert plain(pieces) == "Your heating tune-up is on Thursday, January 14th, or Wednesday, January 13th at 9 AM."
    assert [p.get("ref") for p in pieces] == [None, "A1", None, "A1", None, "S1", None]


def test_every_pair_of_facts_and_literals(book):
    """A correct placeholder does not excuse a made-up fact beside it."""
    for good, bad in itertools.product(("{S1}", "{P1}", "{A1}"), (*TIMES, *DATES, *PRICES)):
        assert codes(f"{good} and {bad}.", book), (good, bad)


def test_small_talk_may_say_today_but_a_plan_may_not(book):
    assert not codes("Is there anything else you need today?", book) | codes("How can I help you today?", book)
    assert codes("Anything else? He is coming today.", book) and codes("We can send someone today.", book)


def test_a_message_is_only_passed_on_if_it_was_taken(book):
    for text in (
        "Thank you. I'll pass that on.",
        "I'll let the office know. Is there anything else I can help you with?",
        "I will make a note of it.",
        "I'll make sure he hears about it.",
    ):
        assert codes(text, book) == {"nothing_passed_on"} and not codes(text, book, done={"message"})
    # Still on the way to taking it down, or telling the caller something.
    assert not codes("I'll pass that on. What is your name?", book)
    assert not codes("I'll tell you what I can do.", book) | codes("I'll let you choose.", book)
    for text in ("I'll pass you to a colleague.", "I am going to transfer you now.", "I'm just putting you through."):
        assert codes(text, book) == {"false_completion"} and not codes(text, book, done={"transfer"})


def test_a_time_is_not_held_before_it_is_booked(book):
    for text in ("Good, I'll hold {S1} for you.", "I'm reserving that for you.", "I'll save the slot."):
        assert codes(text, book) == {"false_completion"}, text
    assert not codes("Would you like me to hold on?", book) | codes("I'll hold {S1} for you.", book, done={"book"})
