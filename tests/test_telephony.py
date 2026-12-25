"""Contract tests for the Twilio adapter, against the messages in Twilio's public documentation.

Nothing here talks to Twilio. The payloads follow the field names and examples of
https://www.twilio.com/docs/voice/conversationrelay/websocket-messages and
https://www.twilio.com/docs/voice/twiml/connect/conversationrelay (read in December 2026).
"""

from __future__ import annotations

import asyncio
import json
import xml.etree.ElementTree as ET
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from frontdesk import engine, seed
from frontdesk.engine import Conversation
from frontdesk.offline import OfflineModel
from frontdesk.server import create_app
from frontdesk.session import Session
from frontdesk.telephony import SPEAKING_MS, Line, RelayCall, heard_upto, signature, speakable
from tests.conftest import Script, dump, use

TOKEN, URL = "test-token-of-nobody", "https://desk.example"
SETUP = {
    "type": "setup",
    "sessionId": "VX00000000000000000000000000000000",
    "accountSid": "AC00000000000000000000000000000000",
    "parentCallSid": None,
    "callSid": "CA00000000000000000000000000000000",
    "from": seed.NEW_CALLER,
    "to": "+12025550100",
    "forwardedFrom": "+12025550100",
    "callType": "PSTN",
    "callerName": "",
    "direction": "inbound",
    "callStatus": "RINGING",
    "customParameters": {},
}


def prompt(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "lang": "en-US", "last": last}


def interrupt(text):
    return {"type": "interrupt", "utteranceUntilInterrupt": text, "durationUntilInterruptMs": 460}


@pytest.fixture
def line(business):
    return Line(business, TOKEN, URL)


@pytest.fixture
def client(db_path, business, line):
    with TestClient(create_app(db_path, business, OfflineModel(), line=line)) as client:
        yield client


def post(client, path, form, sign=None):
    sign = signature(TOKEN, URL + path, form) if sign is None else sign
    headers = {"x-twilio-signature": sign, "content-type": "application/x-www-form-urlencoded"}
    return client.post(path, content=urlencode(form), headers=headers)


# --- who is asking --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("form", [None, {}, {"CallSid": "CA1", "From": "+1 (202)", "Empty": "", "Name": "Zoë & Söhne"}])
def test_our_signature_is_the_one_twilios_library_computes(form):
    official = pytest.importorskip("twilio.request_validator").RequestValidator(TOKEN)
    for url in (f"{URL}/twilio/voice", "wss://desk.example/twilio/relay", f"{URL}/twilio/voice?a=1&b=2"):
        assert official.validate(url, form or {}, signature(TOKEN, url, form))


def test_unsigned_requests_are_turned_away(client, conn):
    form = {"CallSid": "CA1", "From": seed.MARIA["phone"]}
    good = signature(TOKEN, f"{URL}/twilio/voice", form)
    before = dump(conn, "calls")
    for path in ("/twilio/voice", "/twilio/after"):
        for sign in (
            "",
            "x",
            signature("wrong", URL + path, form),
            signature(TOKEN, "https://evil.example" + path, form),
        ):
            assert post(client, path, form, sign).status_code == 403
        assert client.post(path, content=urlencode(form)).status_code == 403
    assert (
        post(client, "/twilio/voice", {**form, "From": "+12025550100"}, good).status_code == 403
    )  # changed on the way
    assert post(client, "/twilio/after", form, good).status_code == 403  # signed for another address
    assert client.post("/twilio/voice", content=b"\xff" * 10).status_code == 403
    assert client.post("/twilio/voice", content=b"a=" + b"b" * 70_000).status_code == 413
    for headers in ({}, {"x-twilio-signature": good}):
        with pytest.raises(WebSocketDisconnect), client.websocket_connect("/twilio/relay", headers=headers):
            pass
    assert dump(conn, "calls") == before


def test_without_a_token_there_are_no_phone_routes(db_path, business):
    with TestClient(create_app(db_path, business, OfflineModel())) as client:
        assert client.post("/twilio/voice").status_code in (404, 405)


def test_the_address_must_be_encrypted(business):
    with pytest.raises(ValueError):
        Line(business, TOKEN, "http://desk.example")


# --- TwiML ----------------------------------------------------------------------------------------------------------


def test_an_incoming_call_is_connected(client):
    answer = post(client, "/twilio/voice", {"CallSid": "CA1", "From": seed.NEW_CALLER, "To": "+12025550100"})
    assert answer.status_code == 200 and answer.headers["content-type"].startswith("text/xml")
    connect = ET.fromstring(answer.text).find("Connect")
    relay = connect.find("ConversationRelay")
    assert connect.get("action") == "https://desk.example/twilio/after"
    assert relay.get("url") == "wss://desk.example/twilio/relay"
    known = {"url", "language", "interruptible", "ignoreBackchannel", "dtmfDetection", "hints"}
    assert set(relay.attrib) == known and "Kettle Lane" in relay.get("hints").split(",")


@pytest.mark.parametrize(
    ("form", "is_open", "expected"),
    [
        ({"SessionStatus": "ended", "HandoffData": '{"to": "office", "reason": "caller_asked"}'}, True, "+12025550100"),
        ({"SessionStatus": "ended", "HandoffData": '{"to": "on_call"}'}, False, "+12025550199"),
        ({"SessionStatus": "ended", "HandoffData": '{"to": null}'}, True, None),
        ({"SessionStatus": "completed"}, True, None),
        ({"SessionStatus": "failed", "ErrorCode": "39001"}, True, "+12025550100"),
        ({"SessionStatus": "ended", "HandoffData": '{"to": "+19005550123"}'}, True, None),
        ({"SessionStatus": "ended", "HandoffData": "[1, 2"}, True, None),
        ({"SessionStatus": "ended", "HandoffData": '["office"]'}, True, None),
        ({"SessionStatus": "ended", "HandoffData": '{"to": ["office"]}'}, True, None),
    ],
)
def test_after_the_conversation(line, form, is_open, expected):
    root = ET.fromstring(line.after(form, is_open))
    dial = root.find("Dial")
    assert (dial.text if dial is not None else None) == expected
    assert (root.find("Hangup") is None) == bool(expected)


def test_when_our_server_is_down_at_night_the_caller_is_told(line):
    root = ET.fromstring(line.after({"SessionStatus": "failed"}, False))
    assert "911" in root.find("Say").text and root.find("Hangup") is not None


# --- the conversation -----------------------------------------------------------------------------------------------


@pytest.fixture
def relay(business, conn, clock):
    """relay([(message, seconds), ...], model) plays messages that arrive at the given times. Returns what was sent."""

    def run(messages, model=None):
        sent, now = [], [0.0]

        async def send(message):
            json.dumps(message)
            sent.append(message)

        async def pause(seconds):
            sent.append(seconds)

        async def main():
            call = RelayCall(
                lambda number: Conversation(business, conn, Session("phone", clock, number), model or OfflineModel()),
                send,
                clock=lambda: now[0],
                pause=pause,
            )
            for message, at in messages:
                now[0] = max(now[0], at)
                if not await call.message(message, at):
                    break
            return call

        return asyncio.run(main()), sent

    return run


LINES = [
    "My tap is leaking and I'm in Millrace.",
    "The second one, please.",
    "Tom Bramley.",
    "14 Kettle Lane.",
    "Yes, that's right.",
]


def test_a_booking_over_the_phone(relay, conn):
    call, sent = relay([(SETUP, 0), *((prompt(line), 30 * n) for n, line in enumerate([*LINES, "No, thanks."], 1))])
    texts = [m for m in sent if isinstance(m, dict) and m["type"] == "text"]
    assert all(set(m) == {"type", "token", "last", "interruptible"} and m["last"] is True for m in texts)
    assert "automated assistant" in texts[0]["token"] and "booked for" in texts[5]["token"]
    row = conn.execute("SELECT * FROM appointments WHERE call_id = ?", (call.conversation.session.call_id,)).fetchone()
    assert row["address"] == "14 Kettle Lane"
    goodbye, wait, end = sent[-3:]
    assert wait >= len(goodbye["token"]) * SPEAKING_MS / 1000 and end == {"type": "end", "handoffData": '{"to": null}'}


def test_the_number_comes_from_the_line(relay):
    for given, kept in (
        (seed.MARIA["phone"], seed.MARIA["phone"]),
        ("anonymous", None),
        (None, None),
        (5, None),
        ("+44 20", None),
    ):
        call, _ = relay([({**SETUP, "from": given}, 0)])
        assert call.conversation.session.caller_number == kept


def test_a_gas_leak_goes_to_the_on_call_technician(relay, business):
    _, sent = relay([(SETUP, 0), (prompt("I smell gas in the kitchen"), 30), (prompt("hello?"), 31)])
    text, _, end = sent[-3:]
    assert text["token"] == business.emergencies["gas"].script and text["interruptible"] is False
    assert json.loads(end["handoffData"]) == {"to": "on_call", "reason": "emergency"}


def test_zero_means_a_person(relay):
    _, sent = relay([(SETUP, 0), ({"type": "dtmf", "digit": "5"}, 9), ({"type": "dtmf", "digit": "0"}, 10)])
    assert sent[-3]["token"] == engine.TRANSFER and json.loads(sent[-1]["handoffData"])["to"] == "office"


SLOTS = use("find_slots", service="leak_repair", area="Millrace")
BOOK = use("book_slot", slot="S2", name="Tom Bramley", problem="tap", street_address="14 Kettle Lane")
OFFER = "I have Tuesday, January 12th at 12:30 PM, or as another choice Tuesday, January 12th at 2:30 PM."


@pytest.mark.parametrize(
    ("messages", "status"),
    [
        # They heard everything and then answered.
        ([(prompt("yes the later one"), 40)], "confirm_address"),
        # They cut in after the first time.
        (
            [(interrupt("I have Tuesday, January 12th at 12:30 PM, or as"), 32), (prompt("the later one"), 33)],
            "not_offered_yet",
        ),
        # "yes" was already on its way when the offer was sent.
        ([(prompt("yes the later one"), 29.9)], "not_offered_yet"),
        ([(prompt("yes the later one"), 31)], "not_offered_yet"),
        # Twilio reports something we never said.
        ([(interrupt("Something else entirely"), 32), (prompt("the later one"), 33)], "not_offered_yet"),
        ([({"type": "interrupt"}, 32), (prompt("the later one"), 33)], "not_offered_yet"),
        # Half sentences do not count as an answer.
        ([(prompt("the", last=False), 38), (prompt("the later one"), 40)], "confirm_address"),
    ],
)
def test_only_what_was_heard_can_be_booked(relay, conn, messages, status):
    model = Script(SLOTS, "I have {S1}, or as another choice {S2}.", BOOK, "Pardon?")
    before = dump(conn, "appointments")
    call, sent = relay([(SETUP, 0), (prompt("Leak in Millrace"), 30), *messages], model)
    assert sent[1]["token"] == OFFER
    tools = [h for h in call.conversation.session.history if h["role"] == "tool"]
    assert tools[-1]["result"]["status"] == status and dump(conn, "appointments") == before


@pytest.mark.parametrize(
    ("spoken", "heard"),
    [
        ("", ""),
        ("I have", "I have"),
        ("I have Tuesday January twelfth", "I have Tuesday, January"),  # numbers read differently: up to there
        ("i have tuesday, jan", "I have Tuesday"),
        ("I have Tuesday, January twelfth at twelve thirty", "I have Tuesday, January"),
        ("You have", ""),
        (OFFER, OFFER[:-1]),
        (OFFER + " And more", OFFER[:-1]),
    ],
)
def test_how_much_was_heard(spoken, heard):
    assert OFFER[: heard_upto(OFFER, spoken)] == heard


def test_nothing_that_looks_like_a_tag_reaches_the_voice():
    assert "<" not in speakable('<break time="9s"/>') and speakable("Plumbing & Heating") == "Plumbing  and  Heating"


def test_rubbish_does_not_end_the_call(relay):
    rubbish = [{}, {"type": None}, {"type": "prompt"}, prompt(None), prompt(""), prompt(7), {"type": "dtmf"}, {"type": "info"},
               {"type": "error", "description": "x" * 5000}, SETUP]  # fmt: skip
    call, sent = relay([(prompt("before setup"), 0), (SETUP, 1), *((m, 2) for m in rubbish)])
    assert len(sent) == 1 and call.conversation.session.state == "active"


def test_over_a_real_socket(client, conn):
    headers = {"x-twilio-signature": signature(TOKEN, "wss://desk.example/twilio/relay")}
    with client.websocket_connect("/twilio/relay", headers=headers) as ws:
        ws.send_text("not json")
        ws.send_json(SETUP)
        assert "automated assistant" in ws.receive_json()["token"]
        ws.send_json(prompt("How much is the call-out fee?"))
        assert "$89" in ws.receive_json()["token"]
    row = conn.execute("SELECT * FROM calls").fetchone()
    assert (row["channel"], row["caller_number"]) == ("phone", seed.NEW_CALLER) and row["ended_at"]
