"""The voice layer with stand-ins for the speech models: what counts as heard, who may interrupt, what gets said."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import re
import sqlite3
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from frontdesk import engine, seed
from frontdesk.engine import Conversation
from frontdesk.facts import plain
from frontdesk.llm import Reply
from frontdesk.offline import OfflineModel
from frontdesk.records import path_of
from frontdesk.server import unsayable
from frontdesk.session import Session
from frontdesk.times import say_day, say_money, say_time
from frontdesk.voice import HEAR_RATE, SAY_RATE, local
from frontdesk.voice import call as voice_call
from frontdesk.voice.call import AT_THE_CALENDAR, HOLDING, ONE_MOMENT, VoiceCall, characters_heard, only_nodding
from frontdesk.voice.listener import Listener
from frontdesk.voice.recording import Recording
from frontdesk.voice.speakable import Pronouncer, Unspeakable, in_words, sentences
from tests.conftest import Script, dump, use


def written_in(module) -> list[str]:
    """Every sentence in the source of a module, so that nobody has to remember to list a new one here."""
    parts = [n.value for n in ast.walk(ast.parse(inspect.getsource(module))) if isinstance(n, ast.Constant)]
    return [
        p
        for p in parts
        if isinstance(p, str) and re.fullmatch(r"[A-Z ]?[A-Za-z',. ?-]*[a-z]{2} [a-z][A-Za-z',. ?-]*", p)
    ]


# --- written text to spoken words -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("Tuesday, January 12th at 2:30 PM", "Tuesday, January twelfth at two thirty P M"),
        ("at 9:05 AM", "at nine oh five A M"),
        ("12 PM", "twelve P M"),
        ("$89 and up", "eighty nine dollars and up"),
        ("$1,145.50", "one thousand one hundred forty five dollars and fifty cents"),
        ("$1", "one dollar"),
        ("call 911.", "call nine one one."),
        ("CW7QQWA", "C, W, seven, Q, Q, W, A"),
        ("the 21st, 22nd, 23rd and 30th", "the twenty first, twenty second, twenty third and thirtieth"),
        ("Plumbing & Heating", "Plumbing and Heating"),
        ("202 555 0163", "two zero two, five five five, zero one six three"),
        ("(202) 555-0163", "two zero two, five five five, zero one six three"),
        ("code 0042", "code zero zero four two"),
        ("14B Kettle Lane", "fourteen B Kettle Lane"),
    ],
)
def test_in_words(written, spoken):
    assert in_words(written) == spoken


def test_no_fact_leaves_a_digit_behind():
    """Every price up to $2,000, every time of day and every date the desk could say."""
    from datetime import date, time, timedelta

    said = [say_money(c) for c in range(100, 200_100, 25)]
    said += [say_time(time(h, m)) for h in range(24) for m in range(60)]
    said += [say_day(date(2027, 1, 1) + timedelta(days=n)) for n in range(366)]
    assert len(set(map(in_words, said))) == len(set(said))  # no two facts sound the same
    for text in said:
        assert re.fullmatch(r"[A-Za-z, ]+", in_words(text)), text


WORDS = {w: "x" for w in "we come at on tuesday two thirty p m north gate quarry hill the boss".split()}


def test_a_word_without_sounds_is_never_skipped():
    voice = Pronouncer(WORDS, {"Bramley": "bɹˈæmli"})
    assert voice.missing("We come on Tuesday at 2:30 PM.") == []
    assert voice.missing("Mr. Bramley, Northgate") == ["Mr"]  # a name from the list, and two words written as one
    assert voice.missing("The boss's gate") == []
    with pytest.raises(Unspeakable) as error:
        voice.sounds("We come to Xylophon at 3 PM")
    assert error.value.words == ["to", "Xylophon", "three"]


def test_regular_forms_come_from_the_word_they_are_made_of():
    voice = Pronouncer(
        {"visit": "vˈɪzət", "wait": "wˈAt", "try": "tɹˈI", "tap": "tˈæp", "fix": "fˈɪks", "that": "ðæt", "book": "bˈʊk"}
    )
    forms = "visits visiting waited waiting tries tried tapped tapping fixes fixed bookings".split()
    assert [voice.word(w) for w in (*forms[:-1], "that'll")] == [
        "vˈɪzəts", "vˈɪzəɾɪŋ", "wˈAɾᵻd", "wˈAɾɪŋ", "tɹˈIz", "tɹˈId", "tˈæpt", "tˈæpɪŋ", "fˈɪksᵻz", "fˈɪkst", "ðætəl"
    ]  # fmt: skip
    assert voice.missing("glass visitz wass ing ed s") == ["glass", "visitz", "wass", "ing", "ed", "s"]


def test_everything_the_desk_says_by_itself_can_be_said(business):
    """With the real dictionary, where the models are installed."""
    from pathlib import Path

    from frontdesk import offline
    from frontdesk.config import ROOT
    from frontdesk.scenes import SCENES
    from frontdesk.voice.speakable import load_dictionary

    path = Path(ROOT / "models/kokoro/lexicon-us-en.txt")
    if not path.exists():
        pytest.skip("speech models are not installed")
    voice = Pronouncer(load_dictionary(path), business.pronunciations)
    texts = [engine.TRANSFER, engine.CANNOT_ANSWER_OPEN, engine.CANNOT_ANSWER_CLOSED, engine.LIMIT_OPEN]
    texts += [*HOLDING, engine.LIMIT_CLOSED, business.spoken_name, *written_in(offline), *written_in(engine)]
    texts += [e.script for e in business.emergencies.values()] + [a.name for a in business.areas.values()]
    texts += [*business.streets, "14B Kettle Lane, apartment C", "205 Anvil Road, apartment 3"]
    texts += [t.name for t in business.technicians.values()] + [s.name for s in business.services.values()]
    texts += [line for scene in SCENES.values() for line in scene.lines] + list("ACDEFHJKLMNPQRTUVWXY34679")
    assert {w for text in texts for w in voice.missing(text)} == set()


def test_sentences():
    text = "I have 2:30 PM. Does that suit you? Yes!"
    assert [text[a:b] for a, b in sentences(text)] == ["I have 2:30 PM.", "Does that suit you?", "Yes!"]
    assert sentences("No full stop") == [(0, 12)]


# --- hearing --------------------------------------------------------------------------------------------------------


def sound(ms, level=0.5):
    return np.full(HEAR_RATE * ms // 1000, level, np.float32)


class FakeEars:
    """Loud samples are speech. What was said comes from a list, one entry per utterance."""

    def __init__(self, *lines, done=1.0, others=()):
        self.lines, self.done, self.others, self.lengths = list(lines), done, list(others), []

    def speech(self):
        return lambda frame: float(np.abs(frame).mean() > 0.1)

    def finished(self, audio):
        return self.done

    def listen(self):
        ears, words = self, self.lines.pop(0) if self.lines else ""

        class Transcript:
            heard = 0

            def feed(self, audio):
                self.heard += int((np.abs(audio) > 0.1).sum())
                return words[: self.heard * 1000 // HEAR_RATE // 40]  # a letter every 40 ms

            def finish(self, audio):
                ears.lengths.append(len(audio))
                return [words, *ears.others]

        return Transcript()


class FakeMouth:
    def __init__(self, unknown=()):
        self.unknown, self.said = set(unknown), []

    def missing(self, text):
        return [w for w in re.findall(r"\w+", text) if w in self.unknown]

    def say(self, text, voice="desk"):
        self.said.append(text)
        return np.zeros(len(text) * SAY_RATE // 20, np.float32)  # 50 ms a letter


def feed(listener, *parts):
    events = []
    for part in parts:
        for i in range(0, len(part), 1600):
            events += listener.feed(part[i : i + 1600])
    return events


def test_a_turn_from_start_to_end():
    ears = FakeEars("hello there")
    events = feed(Listener(ears), sound(500, 0), sound(600), sound(500, 0))
    assert [events[0].type, events[-1].type, events[-1].text] == ["start", "end", "hello there"]
    assert {e.type for e in events[1:-1]} == {"words"}
    assert 200 <= events[-1].silence_ms <= 260 and 850 <= ears.lengths[0] / 16 <= 1200  # with some sound from before


def test_a_click_is_not_speech():
    assert feed(Listener(FakeEars("x")), sound(300, 0), sound(30), sound(1000, 0)) == []


def test_a_pause_does_not_end_the_turn_but_a_long_silence_does():
    pause = feed(Listener(FakeEars("fourteen Kettle Lane", done=0.1)), sound(1500), sound(900, 0), sound(500))
    assert "end" not in [e.type for e in pause]
    for spoken, silence in ((1500, 1400), (400, 700)):  # after a word or two, less silence is enough
        over = feed(Listener(FakeEars("hm", done=0.1)), sound(spoken), sound(1600, 0))
        assert over[-1].type == "end" and abs(over[-1].silence_ms - silence) <= 60


def test_nobody_talks_forever():
    assert "end" in [e.type for e in feed(Listener(FakeEars("la la")), sound(31_000))]


# --- a call ---------------------------------------------------------------------------------------------------------


class Client:
    """The browser's side: gets audio, reports what it played."""

    def __init__(self, plays=True):
        self.plays, self.log, self.speech, self.call = plays, [], [], None

    async def json(self, message):
        json.dumps(message)
        self.log.append(message)
        if message["type"] in ("speech", "hold"):
            self.speech += [message] if message["type"] == "speech" else []
            if self.plays:
                asyncio.get_running_loop().call_soon(self._done, message["id"])

    def _done(self, number):
        asyncio.ensure_future(self.call.message({"type": "done", "id": number}))

    async def audio(self, data):
        assert len(data) % 2 == 0

    def events(self, kind=None):
        found = [e for m in self.log if m["type"] == "events" for e in m["events"]]
        return [e for e in found if kind is None or e["type"] == kind]

    def types(self):
        return [m["type"] for m in self.log]


@pytest.fixture
def ring(business, conn, clock):
    """ring(test, ears, model) runs an async test against a call that has been answered."""

    def run(scenario, ears, model=None, number=seed.NEW_CALLER, plays=True, mouth=None, recording=None, ahead=False):
        async def main():
            client = Client(plays)
            mouth_ = mouth or FakeMouth()
            session = Session("phone", clock, number)
            talk = Conversation(business, conn, session, model or OfflineModel(), mouth_.missing)
            holding = {words: mouth_.say(words) for words in HOLDING} if ahead else None
            call = VoiceCall(talk, ears, mouth_, client.json, client.audio, recording, holding)
            client.call = call
            await call.start()
            await rest(call)
            await scenario(call, client)
            await call.close()
            return call, client

        return asyncio.run(main())

    return run


async def rest(call):
    """Until nothing is going on. A slow machine may take its time; only a call that hangs has to fail."""
    until = time.perf_counter() + 20
    while time.perf_counter() < until:
        await asyncio.sleep(0.005)
        if not call._tasks:
            await asyncio.sleep(0.01)
            if not call._tasks:
                return
    raise AssertionError("the call never came to rest")


async def speak(call, ms=700, silence=400):
    for part in (sound(ms), sound(silence, 0)):
        for i in range(0, len(part), 1600):
            await call.audio((part[i : i + 1600] * 32767).astype("<i2").tobytes())


SLOTS = use("find_slots", service="leak_repair", area="Millrace")
BOOK = {"name": "Tom Bramley", "problem": "tap", "street_address": "14 Kettle Lane"}


def test_a_whole_booking_by_voice(ring, conn):
    lines = [
        "Hi, my kitchen tap is leaking and I'm in Mill Race.",
        "The second one, please.",
        "Tom Bramley.",
        "Fourteen cattle lane.",
        "Yes, that's right.",
    ]

    async def scenario(call, client):
        for _ in lines:
            await speak(call)
            await rest(call)

    call, client = ring(scenario, FakeEars(*lines))
    row = conn.execute("SELECT * FROM appointments WHERE call_id = ?", (call.conversation.session.call_id,)).fetchone()
    assert row["address"] == "14 Kettle Lane"
    timings = client.events("timing")
    assert len(timings) == len(lines) and all(t["total"] >= t["waiting"] >= 200 for t in timings)
    assert not {"duck", "unduck", "stop"} & set(client.types())  # nobody talked over anybody


def test_a_time_that_was_cut_off_was_not_offered(ring, conn):
    """The caller hears the first time and cuts in. The second one was never said, so it cannot be booked."""
    model = Script(SLOTS, "I have {S1}, or as another choice {S2}.", use("book_slot", slot="S2", **BOOK), "I have {S2}. Is that all right?",
                   use("book_slot", slot="S1", **BOOK), "You're booked for {S1}.")  # fmt: skip
    before = dump(conn, "appointments")

    async def scenario(call, client):
        client.plays = False
        await speak(call)  # "leak in Millrace"
        await rest(call)
        offer = client.speech[-1]
        await speak(call, ms=500, silence=0)  # the caller cuts in
        assert "stop" in client.types()
        await call.message({"type": "stopped", "id": offer["id"], "ms": 46 * 50 + 150})
        await speak(call, ms=100)
        await rest(call)

    call, client = ring(scenario, FakeEars("Leak in Millrace", "no the other one"), model)
    results = [e["result"]["status"] for e in client.events("tool")]
    assert results == ["ok", "not_offered_yet"]
    assert dump(conn, "appointments") == before
    assert "[interrupted here" in str(call.conversation.session.history)
    heard = {ref: fact.spoken_turn for ref, fact in call.conversation.session.facts.facts.items()}
    assert heard["S1"] == 1 and client.events("interrupted")[0]["heard"] < client.events("interrupted")[0]["of"]


@pytest.mark.parametrize(
    "reply",
    [
        None,
        {"id": 999, "ms": 1e12},
        {"id": -1, "ms": -5},
        {"id": "x"},
        {"id": 1, "ms": "all"},
        {"id": 1, "ms": -(10**400)},
    ],
)
def test_a_client_that_lies_or_stays_silent_gains_nothing(ring, reply):
    model = Script(SLOTS, "I have {S1}.", "Pardon?")

    async def scenario(call, client):
        client.plays = False
        await speak(call)
        await rest(call)
        await call.message({"type": "done", "id": 12345})
        await speak(call, ms=500, silence=0)
        if reply:
            await call.message({"type": "stopped", **reply})
        await speak(call, ms=100)
        await rest(call)

    call, _ = ring(scenario, FakeEars("Leak in Millrace", "yes that one"), model)
    assert call.conversation.session.facts.facts["S1"].spoken_turn is None


@pytest.mark.parametrize("ms", [float("nan"), float("inf"), -float("inf"), 1e300, True])
def test_strange_numbers_from_the_client(ms):
    from frontdesk.voice.call import Sentence

    assert 0 <= characters_heard([Sentence(1, 10, 20, 500)], 1, ms) <= 20


def test_how_far_the_caller_got():
    from frontdesk.voice.call import MARGIN_MS, Sentence

    sent = [Sentence(4, 0, 20, 2000), Sentence(5, 21, 41, 2000)]
    heard = [
        characters_heard(sent, n, ms) for n, ms in ((4, 0), (4, 1000 + MARGIN_MS), (5, MARGIN_MS), (5, 9999), (6, 9999))
    ]
    assert heard == [0, 10, 21, 41, 0]


def test_the_next_words_wait_until_it_is_known_what_was_heard(ring):
    """The report about the cut-off comes late, after the caller has already finished speaking."""
    model = Script(SLOTS, "I have {S1}, or as another choice {S2}.", "All right.")

    async def scenario(call, client):
        client.plays = False
        await speak(call)
        await rest(call)
        offer = client.speech[-1]
        await speak(call, ms=700)
        await asyncio.sleep(0.05)
        assert len(client.events("caller")) == 1
        await call.message({"type": "stopped", "id": offer["id"], "ms": 46 * 50 + 150})
        await rest(call)

    call, client = ring(scenario, FakeEars("Leak in Millrace", "the first one then"), model)
    facts = call.conversation.session.facts.facts
    assert (facts["S1"].spoken_turn, facts["S2"].spoken_turn) == (1, None) and len(client.events("caller")) == 2


def test_nodding_does_not_take_the_turn(ring):
    model = Script(SLOTS, "I have {S1}. Does that suit you?")

    async def scenario(call, client):
        client.plays = False
        await speak(call)
        await rest(call)
        await speak(call, ms=300)
        await rest(call)

    call, client = ring(scenario, FakeEars("Leak in Millrace", "uh-huh"), model)
    assert "stop" not in client.types() and client.types()[-1] == "unduck"
    assert len(client.events("caller")) == 1
    assert only_nodding("uh-hu", unfinished=True) and not only_nodding("uh-hu")
    assert not only_nodding("no", unfinished=True)
    assert only_nodding("Mm-hmm.") and not only_nodding("okay cancel it") and not only_nodding("no")


@pytest.mark.parametrize(("later", "taken"), [(0, True), (1.6, False)])
def test_a_quick_yeah_at_the_end_of_a_question_is_the_answer(ring, later, taken):
    """Otherwise both sides would wait for each other."""
    model = Script(SLOTS, "I have {S1}. Does that suit you?", "Can I have your full name?")

    async def scenario(call, client):
        client.plays = False
        await speak(call)
        await rest(call)
        await speak(call, ms=300)
        await asyncio.sleep(later)
        await call.message({"type": "done", "id": client.speech[-1]["id"]})
        client.plays = True
        await rest(call)

    _, client = ring(scenario, FakeEars("Leak in Millrace", "yeah"), model)
    assert [e["text"] for e in client.events("caller")] == ["Leak in Millrace", "yeah"][: 1 + taken]
    assert "stop" not in client.types()


def test_okay_is_an_answer_when_nobody_else_is_talking(ring):
    model = Script(SLOTS, "I have {S1}. Does that suit you?", "Can I have your full name?")

    async def scenario(call, client):
        await speak(call)
        await rest(call)
        await speak(call, ms=300)
        await rest(call)

    _, client = ring(scenario, FakeEars("Leak in Millrace", "okay"), model)
    assert [e["text"] for e in client.events("caller")] == ["Leak in Millrace", "okay"]


def test_the_safety_text_cannot_be_interrupted(ring, business):
    async def scenario(call, client):
        client.plays = False
        await speak(call)
        await speak(call, ms=900)  # they keep talking over it
        await speak(call, ms=900)
        await rest(call)

    _, client = ring(scenario, FakeEars("I smell gas", "wait wait wait", "hello hello"), Script())
    script = business.emergencies["gas"].script
    said = "".join(script[s["from"] : s["to"]] + " " for s in client.speech[-len(sentences(script)) :]).strip()
    assert said == script
    assert "stop" not in client.types()[client.types().index("events", 3) :]


def test_an_emergency_only_one_recogniser_heard(ring):
    async def scenario(call, client):
        await speak(call)
        await rest(call)

    _, client = ring(scenario, FakeEars("Hired", others=["Fire!"]), Script())
    assert client.events("caller")[0]["text"] == "Hired" and client.events("emergency")[0]["kind"] == "fire"
    _, client = ring(scenario, FakeEars("", others=["No."]), Script("All right."))
    assert client.events("caller")[0]["text"] == "No."


def test_what_was_done_is_shown_even_if_the_caller_talks_on(ring, conn):
    """The booking goes through while the caller is already saying the next thing. The screen must not miss it."""
    model = Script(
        SLOTS,
        "I have {S1}.",
        use("book_slot", slot="S1", **BOOK),
        "That's {L1}, right?",
        use("book_slot", slot="S1", **{**BOOK, "street_address": "L1"}),
        "You're booked for {S1}.",
        "Anything else?",
    )

    async def scenario(call, client):
        await speak(call)
        await rest(call)
        await speak(call)
        await rest(call)
        await speak(call)
        await speak(call, ms=300)
        await rest(call)

    call, client = ring(scenario, FakeEars("Leak in Millrace", "the first one", "yes book it", "oh and thanks"), model)
    assert "booked" in [e["result"]["status"] for e in client.events("tool")]
    assert conn.execute("SELECT COUNT(*) FROM appointments WHERE call_id IS NOT NULL").fetchone()[0] == 1


class SlowMouth(FakeMouth):
    """Takes its time over everything except the greeting, until it is let go."""

    def __init__(self):
        super().__init__()
        self.go = threading.Event()

    def say(self, text, voice="desk"):
        assert text != "Old answer." or self.go.wait(5)
        return super().say(text, voice)


@pytest.mark.parametrize(("next_words", "answers"), [("and the heating is off", 0), ("mm-hmm", 1), ("", 1)])
def test_it_never_starts_talking_over_the_caller(ring, next_words, answers):
    """The answer is ready while the caller is saying more. It waits, and is dropped if they said something new."""
    model, mouth = Script("Old answer.", "New answer."), SlowMouth()

    async def scenario(call, client):
        await speak(call)
        for _ in range(3):
            await call.audio((sound(100) * 32767).astype("<i2").tobytes())
        sent = len(client.speech)
        mouth.go.set()
        await asyncio.sleep(0.1)
        assert len(client.speech) == sent
        await call.audio(bytes(HEAR_RATE))
        await rest(call)

    _, client = ring(scenario, FakeEars("Leak in Millrace", next_words), model, mouth=mouth)
    assert mouth.said.count("Old answer.") == 1  # it was ready
    assert ("New answer." in mouth.said) == (answers == 0)
    said = [plain(e["segments"]) for e in client.events("agent")]
    assert said[-1] == ("Old answer." if answers else "New answer.")
    assert client.speech[-1]["to"] == len(said[-1]) and len(client.events("caller")) == 2 - answers
    assert len(client.speech) == 3 + 1  # the greeting, and one of the two answers


def test_a_sentence_the_voice_cannot_say_is_rephrased(ring):
    model = Script("Thanks, Xylophon.", "Thank you. How can I help?")

    async def scenario(call, client):
        await speak(call)
        await rest(call)

    _, client = ring(scenario, FakeEars("hello"), model, mouth=FakeMouth({"Xylophon"}))
    assert client.events("blocked")[0]["reasons"] == [{"code": "unspeakable", "detail": "Xylophon"}]
    assert plain(client.events("agent")[-1]["segments"]) == "Thank you. How can I help?"


# --- recordings -----------------------------------------------------------------------------------------------------


def test_recording_keeps_sides_apart_and_drops_what_was_not_played(tmp_path):
    keep = Recording(tmp_path, "abc123")
    keep.caller(500, sound(500))
    keep.desk(1000, np.full(SAY_RATE, 0.25, np.float32), first=True)
    keep.desk(1010, np.full(SAY_RATE, 0.25, np.float32), first=False)  # follows the first, does not overlap it
    keep.cut(2500)
    keep.save()
    with wave.open(str(path_of(tmp_path, "abc123"))) as file:
        assert (file.getnchannels(), file.getframerate()) == (2, 16_000)
        audio = np.frombuffer(file.readframes(file.getnframes()), "<i2").reshape(-1, 2) / 32767
    assert len(audio) == 2.5 * 16_000
    assert audio[4000, 0] > 0.4 and audio[4000, 1] == 0 and audio[12_000, 0] == 0
    assert audio[17_000:39_000, 1] == pytest.approx(0.25, abs=0.01)


def test_recording_names_cannot_leave_the_folder(tmp_path):
    for name in ("../x", "a/b", "", "a.b"):
        with pytest.raises(ValueError):
            path_of(tmp_path, name)


@pytest.mark.parametrize(
    ("streamed", "whole", "cut"),
    [
        ("Do you come out to Millra", "Do you come out to Mill Race?", True),
        ("The second one", "The second one, please.", True),
        ("Sixty three Heron", "63, heron walk.", True),
        ("I live in Lakes", "I live in Lakeside.", True),
        ("", "Fire.", True),
        ("Tomorrow would be fine", "Tomorrow would be fine.", False),
        ("My sink is blocked", "My sink is locked.", False),
        ("Sixty three Heron Walk", "63 Heron walk.", False),
        ("On Monday morning", "On Monday mornings.", False),
        ("The heating is out", "The heating's out", False),
        ("Hello", "", False),
        ("", "", False),
    ],
)
def test_a_swallowed_ending_is_noticed(streamed, whole, cut):
    assert local.looks_cut(streamed, whole) is cut


def test_the_two_recognisers_share_the_work():
    """Who is believed: the whole-utterance one for a few words, the streaming one for sentences."""

    class Ears:
        _streaming = type("R", (), {"create_stream": lambda self: None})()
        second = ThreadPoolExecutor(1)

        def __init__(self, whole):
            self.recognise = lambda audio: whole

    def finish(seconds, streams, whole):
        transcript = local.LocalTranscript(Ears(whole))
        rest = iter(streams)
        transcript.feed = lambda audio: next(rest)
        return transcript.finish(np.zeros(int(16_000 * seconds), np.float32))

    assert finish(1, ["No"], "Yes.")[0] == "Yes."
    assert finish(3, ["My sink is blocked"], "My sink is locked.")[0] == "My sink is blocked"
    assert finish(1, ["", "Okay"], "")[1] == "Okay"  # a second push, because nothing was heard
    assert finish(3, ["I am in Mill", "I am in Millrace"], "I am in Millrace.")[0] == "I am in Millrace"
    assert finish(1, ["Quarry Hill"], "Quarry Hills.")[0] == "Quarry Hill"


# --- found in review -------------------------------------------------------------------------------------------------


class Revised(FakeEars):
    """The live caption says one thing, the final text another."""

    def __init__(self, *pairs):
        super().__init__()
        self.pairs = list(pairs)

    def listen(self):
        live, final = self.pairs.pop(0)

        class Transcript:
            pieces = 0

            def feed(self, audio):
                self.pieces += 1
                return live if self.pieces > 2 else ""

            def finish(self, audio):
                return [final]

        return Transcript()


async def cut_in(call, client):
    client.plays = False
    await speak(call)
    await rest(call)
    await speak(call, ms=900, silence=0)
    assert "stop" in client.types()
    await call.message({"type": "stopped", "id": client.speech[-1]["id"], "ms": 500})
    await speak(call, ms=100, silence=1500)
    await rest(call)


@pytest.mark.parametrize("final", ["Okay.", "Yeah."])
def test_okay_is_an_answer_once_the_desk_has_stopped(ring, final):
    """It used to be taken for a sign of listening to a desk that was silent. Then both waited for each other."""
    model = Script("Which day suits you?", "Go on.")
    _, client = ring(cut_in, Revised(("a", "Leak in Millrace"), ("wait what", final)), model)
    assert [e["text"] for e in client.events("caller")] == ["Leak in Millrace", final]


def test_the_desk_asks_when_it_was_cut_off_and_understood_nothing(ring):
    _, client = ring(cut_in, Revised(("a", "Leak in Millrace"), ("wait what", "")), Script("Which day suits you?"))
    assert plain(client.events("agent")[-1]["segments"]) == engine.PARDON
    assert len(client.events("caller")) == 1


class Thinking:
    """A model that takes far too long."""

    name = "slow"

    def __init__(self):
        self.go = threading.Event()

    def reply(self, *_):
        self.go.wait(20)
        return Reply("Which day suits you?")


def test_an_emergency_does_not_wait_for_the_model(ring, business):
    model = Thinking()

    async def scenario(call, client):
        await speak(call)
        await speak(call)
        for _ in range(100):
            await asyncio.sleep(0.02)
            if client.events("status"):
                break
        assert not model.go.is_set() and client.events("emergency")[0]["kind"] == "gas"
        await rest(call)
        model.go.set()

    _, client = ring(scenario, FakeEars("my boiler is broken", "I smell gas"), model)
    assert plain(client.events("agent")[-1]["segments"]) == business.emergencies["gas"].script


def test_hanging_up_does_not_wait_for_the_model(ring):
    """The wait would stop every other call on the server."""
    model = Thinking()

    async def scenario(call, client):
        await speak(call)
        await asyncio.sleep(0.1)
        began = time.perf_counter()
        await call.close()
        assert time.perf_counter() - began < 1
        model.go.set()

    ring(scenario, FakeEars("my boiler is broken"), model)


def test_a_sentence_the_voice_fails_at_does_not_silence_the_rest(ring, business):
    class Hoarse(FakeMouth):
        def say(self, text, voice="desk"):
            if "switches" in text:
                raise RuntimeError("no sound")
            return super().say(text, voice)

    mouth = Hoarse()

    async def scenario(call, client):
        await speak(call)
        await rest(call)

    ring(scenario, FakeEars("I smell gas"), mouth=mouth)
    assert any("call 911" in text for text in mouth.said)


def test_a_business_file_with_words_the_voice_cannot_say_is_refused(business):
    voice = FakeMouth(unknown=["Kettle", "alert"])
    assert unsayable(business, voice.missing) == ["Kettle", "alert"] and not unsayable(business, FakeMouth().missing)


# --- bridging a silence ---------------------------------------------------------------------------------------------


class Slow(Script):
    """A model that needs a while for some of its steps."""

    def __init__(self, *steps):
        super().__init__(*[step for _, step in steps])
        self.delays, self.told = [delay for delay, _ in steps], []

    def reply(self, system, history, tools):
        self.told.append(json.dumps(history, default=str))
        time.sleep(self.delays.pop(0))
        return super().reply(system, history, tools)


@pytest.fixture
def impatient(monkeypatch):
    """The silence at the end of a turn already takes 0.2 s, so a bridge after a tool is due at once."""
    monkeypatch.setattr(voice_call, "AFTER_A_TOOL", 0.05)
    monkeypatch.setattr(voice_call, "AFTER_NOTHING", 0.9)


async def one_turn(call, client):
    await speak(call)
    await rest(call)


OFFER = "I have {S1}. Does that suit you?"


def test_a_slow_look_at_the_calendar_is_bridged_once(ring, impatient, tmp_path, conn):
    model = Slow((0, SLOTS), (0.5, OFFER))
    recording = Recording(tmp_path, "a" * 16)
    _, client = ring(one_turn, FakeEars("leak in Millrace"), model, recording=recording, ahead=True)
    assert client.types().count("hold") == 1 and [e["text"] for e in client.events("hold")] == [AT_THE_CALENDAR]
    assert not any(AT_THE_CALENDAR in seen for seen in model.told)
    stored = [(row["type"], json.loads(row["payload"])) for row in conn.execute("SELECT * FROM events ORDER BY seq")]
    order = [kind for kind, _ in stored if kind in ("caller", "tool", "hold", "agent")]
    assert order == ["agent", "caller", "tool", "hold", "agent"]
    # The clock of the record stands still in tests, so the answer starts where the bridge ends: it is said to its end.
    length = len(AT_THE_CALENDAR) * 50
    after = stored[[kind for kind, _ in stored].index("hold") :]
    assert next(payload["at"] for kind, payload in after if kind == "spoken") == length
    assert client.events("timing")[0]["total"] >= length


def test_after_an_interruption_the_record_does_not_wait_for_an_old_bridge(ring, impatient, tmp_path):
    async def scenario(call, client):
        await one_turn(call, client)
        await asyncio.sleep(len(AT_THE_CALENDAR) * 0.05)  # until the bridge has been said
        await one_turn(call, client)

    model = Slow((0, SLOTS), (0.5, OFFER), (0, "Which day suits you?"))
    recording = Recording(tmp_path, "a" * 16)
    ears = FakeEars("leak in Millrace", "no, another day")
    _, client = ring(scenario, ears, model, plays=False, recording=recording, ahead=True)
    assert client.types().count("hold") == 1 and client.events("spoken")[-1]["at"] == 0  # the clock stands still


def test_sound_always_follows_its_announcement(ring):
    """The client takes the next piece of sound for what was announced last."""

    async def scenario(call, client):
        order = []

        async def json(message):
            order.append(message["type"])
            await asyncio.sleep(0.02)

        async def audio(data):
            order.append("sound")

        call.send_json, call.send_audio = json, audio
        await asyncio.gather(*(call._say_meanwhile(words, call._answer) for words in HOLDING))
        assert order == ["hold", "sound", "hold", "sound"]

    ring(scenario, FakeEars(), ahead=True)


@pytest.mark.parametrize("seconds", [0, 0.4])
def test_no_word_is_wasted_on_a_quick_answer(ring, impatient, seconds):
    _, client = ring(one_turn, FakeEars("leak in Millrace"), Slow((seconds, "Which area is that?")), ahead=True)
    assert "hold" not in client.types()


def test_a_bridge_that_comes_too_late_is_not_said(ring):
    async def scenario(call, client):
        await call._say_meanwhile(ONE_MOMENT, call._answer - 1)  # meant for a turn the caller has already left behind
        assert "hold" not in client.types()

    ring(scenario, FakeEars(), ahead=True)


def test_a_slow_model_without_a_tool(ring, impatient):
    _, client = ring(one_turn, FakeEars("leak"), Slow((1.0, "Which area is that?")), ahead=True)
    assert client.types().count("hold") == 1 and [e["text"] for e in client.events("hold")] == [ONE_MOMENT]


def test_nothing_is_bridged_over_a_caller_who_talks_again(ring, impatient):
    async def scenario(call, client):
        await speak(call)
        await speak(call, 300, 0)  # and goes on
        await asyncio.sleep(0.4)
        assert "hold" not in client.types()
        await speak(call, 100)
        await rest(call)

    model = Slow((0, SLOTS), (0.3, OFFER), (0, "Which day?"))
    ring(scenario, FakeEars("leak in Millrace", "or wait"), model, ahead=True)


def test_an_emergency_stops_the_bridge(ring, impatient, business):
    async def scenario(call, client):
        await speak(call)
        while "hold" not in client.types():
            await asyncio.sleep(0.01)
        await speak(call, 300)
        await rest(call)

    model = Slow((0, SLOTS), (0.5, OFFER))
    _, client = ring(scenario, FakeEars("leak in Millrace", "I smell gas"), model, plays=False, ahead=True)
    after = client.types()[client.types().index("hold") :]
    assert after.index("stop") < after.index("speech")
    assert plain(client.events("agent")[-1]["segments"]) == business.emergencies["gas"].script


def test_the_client_hears_of_things_when_they_happen(ring):
    """With a slow model the caller's own words would otherwise appear only together with the answer."""

    async def scenario(call, client):
        await speak(call)
        await asyncio.sleep(0.3)  # the model is still thinking about its second step
        assert [e["type"] for e in client.events()][-2:] == ["caller", "tool"]
        await rest(call)

    _, client = ring(scenario, FakeEars("leak in Millrace"), Slow((0, SLOTS), (0.6, OFFER)))
    sent = [e["type"] for e in client.events()]
    assert [sent.count(kind) for kind in ("caller", "tool", "timing")] == [1, 1, 1] and sent.count("agent") == 2


# --- found in the third review ---------------------------------------------------------------------------------------


def test_stop_never_comes_between_a_sentence_and_its_sound(ring):
    """With a full send buffer the caller's interruption overtook the sound, and the page played it after the stop."""

    async def scenario(call, client):
        order, to_client = [], call.send_json

        async def json(message):
            order.append(message["type"])
            await to_client(message)
            if message["type"] == "speech":
                await asyncio.sleep(0.25)  # the buffer is full, and the caller cuts in right now

        async def audio(data):
            order.append("sound")

        call.send_json, call.send_audio = json, audio
        client.plays = False
        await speak(call)
        while "speech" not in order:
            await asyncio.sleep(0.005)
        await speak(call, ms=500, silence=300)
        await rest(call)
        wire = [kind for kind in order if kind in ("speech", "sound", "stop")]
        assert "stop" in wire and all(wire[at + 1] == "sound" for at, kind in enumerate(wire) if kind == "speech"), wire

    ring(scenario, FakeEars("a leak in Millrace", "no wait a moment please"))


def test_one_lost_report_does_not_cost_every_later_answer(ring):
    """What the caller heard could not be stored once. Every answer after that waited for it, failed, and was lost."""

    async def scenario(call, client):
        client.plays = False
        await speak(call)
        await rest(call)
        played, failed = call.conversation.played, []

        def locked(upto=None):
            if not failed:
                failed.append(True)
                raise sqlite3.OperationalError("database is locked")
            return played(upto)

        call.conversation.played = locked
        await speak(call, ms=500, silence=0)  # cuts in
        await speak(call, ms=100)
        await rest(call)
        for _ in range(2):
            before = len(client.speech)
            await speak(call)
            await rest(call)
            assert failed and len(client.speech) > before

    model = Script(SLOTS, "I have {S1} or {S2}.", "Which day then?", "Which day suits you?", "Fine.")
    ring(scenario, FakeEars("a leak in Millrace", "no another day", "thursday", "in the morning"), model)


def test_the_bridge_stops_when_the_caller_starts_to_talk(ring, impatient):
    """It went on to its end over the caller's words: nothing counted as an interruption while no answer was said."""

    async def scenario(call, client):
        await speak(call)
        while "hold" not in client.types():
            await asyncio.sleep(0.01)
        talking = sound(900)  # and they are not finished
        for i in range(0, len(talking), 1600):
            await call.audio((talking[i : i + 1600] * 32767).astype("<i2").tobytes())
        after = client.types()[client.types().index("hold") :]
        assert after.index("duck") < after.index("stop") and "speech" not in after
        await speak(call, 100)
        await rest(call)
        assert plain(client.events("agent")[-1]["segments"]) == "Which day?"

    assert len(AT_THE_CALENDAR) * 0.05 > 1.2  # the bridge is still being said when the caller's words are known
    model = Slow((0, SLOTS), (1.5, OFFER), (0, "Which day?"))
    ears = FakeEars("leak in Millrace", "actually can you do thursday instead")
    ring(scenario, ears, model, plays=False, ahead=True)


def test_the_next_answer_is_not_said_quietly(ring):
    """The caller begins while the desk says its last word. The sound was turned down for that, and stayed down."""

    async def scenario(call, client):
        client.plays = False
        await speak(call)
        await rest(call)
        while "duck" not in client.types():  # the caller begins...
            await call.audio((sound(40) * 32767).astype("<i2").tobytes())
        assert "stop" not in client.types()
        await call.message({"type": "done", "id": client.speech[-1]["id"]})  # ...and the desk has just finished
        await speak(call, ms=700)
        await rest(call)
        volume = [kind for kind in client.types() if kind in ("duck", "unduck", "stop", "speech")]
        assert volume[-3:] == ["duck", "unduck", "speech"], volume

    model = Script(SLOTS, "I have {S1} or {S2}.", "Fine, which day then?")
    ring(scenario, FakeEars("a leak in Millrace", "oh and the heating is off as well"), model)


def test_the_voice_is_turned_down_again_at_the_next_interruption(ring):
    async def scenario(call, client):
        for _ in range(2):
            await cut_in(call, client)
        volume = [kind for kind in client.types() if kind in ("duck", "unduck", "stop")]
        assert volume == ["duck", "stop"] * 3, volume  # each time the caller talks over an answer

    model = Script(SLOTS, "I have {S1} or {S2}.", "Which day then?", "Which day suits you, and at what time?", "Fine.")
    ring(scenario, FakeEars("a leak in Millrace", "no another day", "thursday", "no wait a moment"), model)


def test_the_last_words_of_a_call_are_not_said_quietly(ring):
    async def scenario(call, client):
        client.plays = False
        await speak(call)
        await rest(call)
        while "duck" not in client.types():
            await call.audio((sound(40) * 32767).astype("<i2").tobytes())
        call.conversation.session.state = "transferred"  # an answer that was still being worked out handed over
        await speak(call, ms=300)
        assert [kind for kind in client.types() if kind in ("duck", "unduck", "stop")] == ["duck", "unduck"]

    ring(scenario, FakeEars("a leak in Millrace", "oh well then"), Script(SLOTS, "I have {S1} or {S2}."))
