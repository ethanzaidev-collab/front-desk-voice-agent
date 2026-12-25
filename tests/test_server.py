"""The web layer: who may connect, what it does with rubbish, and what the office screen gets."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from frontdesk.config import ROOT
from frontdesk.offline import OfflineModel
from frontdesk.server import create_app
from frontdesk.voice import call as voice_call
from tests.conftest import spoken
from tests.test_voice import FakeEars, FakeMouth, Slow, sound


@pytest.fixture
def client(db_path, business):
    with TestClient(create_app(db_path, business, OfflineModel())) as c:
        yield c


def begin(ws, scene="book"):
    ws.send_json({"type": "start", "scene": scene})
    call = ws.receive_json()["call"]
    return call, ws.receive_json()["events"]


def say(ws, text):
    ws.send_json({"type": "say", "text": text})
    return ws.receive_json()["events"]


def test_a_booking_reaches_the_board(client):
    with client.websocket_connect("/ws/conversation") as ws:
        call, _ = begin(ws)
        for line in ("My tap is leaking, I'm in Millrace.", "The second one", "Tom Bramley", "14 Kettle Lane", "Yes"):
            events = say(ws, line)
        assert any(e["type"] == "tool" and e["result"]["status"] == "booked" for e in events)
        target = next(s["target"] for e in events if e["type"] == "agent" for s in e["segments"] if s.get("target"))
    board = client.get("/api/board", params={"day": target["date"]}).json()
    row = next(t for t in board["technicians"] if t["id"] == target["technician"])
    mine = [v for v in row["visits"] if v["call"] == call]
    assert [(v["start"], v["minutes"], v["customer"]) for v in mine] == [(target["start"], target["minutes"], "Tom B.")]


def test_rubbish_is_answered_and_survived(client):
    with client.websocket_connect("/ws/conversation") as ws:
        for raw in ("", "x", "[]", "null", "{}", '{"type": 5}', '{"type": "say", "text": "hi"}', '{"type": "start"}',
                    '{"type": "start", "scene": ["book"]}', "[" * 5000, '{"type":"say","text":"' + "a" * 30_000 + '"}'):  # fmt: skip
            ws.send_text(raw)
            assert ws.receive_json()["type"] == "error", raw[:40]
        begin(ws)
        assert say(ws, "How much is the call-out fee?")[-1]["type"] == "agent"


def test_other_websites_cannot_connect(client):
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/ws/conversation", headers={"origin": "https://evil.example"}),
    ):
        pass
    assert client.post("/api/demo/reset", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/desk", headers={"host": "evil.example"}).status_code == 400


def test_reset_brings_back_the_sample_and_ends_open_calls(client):
    day = {"day": "2027-01-12"}
    before = client.get("/api/board", params=day).json()
    with client.websocket_connect("/ws/conversation") as ws:
        begin(ws)
        for line in ("My tap is leaking, I'm in Millrace.", "The second one", "Tom Bramley", "14 Kettle Lane", "Yes"):
            say(ws, line)
        assert client.get("/api/board", params=day).json() != before
        assert client.post("/api/demo/reset").json() == {"status": "reset"}
        ws.send_json({"type": "say", "text": "hello"})
        assert "reset" in ws.receive_json()["text"]
    assert client.get("/api/board", params=day).json() == before
    assert client.get("/api/inbox").json() == {"tickets": [], "messages": []}


def test_leaving_closes_the_record(client, conn):
    with client.websocket_connect("/ws/conversation") as ws:
        call, _ = begin(ws, "gas")
        say(ws, "hello there")
    row = conn.execute("SELECT ended_at, outcome FROM calls WHERE id = ?", (call,)).fetchone()
    assert row["ended_at"] and row["outcome"]


def test_the_screen_shows_no_more_than_it_needs(client):
    text = client.get("/api/board", params={"day": "2027-01-14"}).text
    assert "Maria K." in text
    for secret in ("Kestrel", "Lantern Hill", "0142", "CW"):
        assert secret not in text


def test_wrong_input_and_headers(client):
    assert client.get("/api/board", params={"day": "yesterday"}).status_code == 422
    assert client.get("/api/board").status_code == 422
    response = client.get("/api/desk")
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert client.get("/docs").status_code == client.get("/openapi.json").status_code == 404


# --- the spoken channel ---------------------------------------------------------------------------------------------


def aloud(db_path, business, tmp_path, *lines, llm=None):
    voice = (FakeEars(*lines), FakeMouth())
    app = create_app(db_path, business, llm or OfflineModel(), voice=voice, recordings=tmp_path / "sound")
    return TestClient(app)


def until(ws, kind):
    """Play along like the page does, until an event of this kind arrives."""
    while True:
        packet = ws.receive()
        message = json.loads(packet["text"]) if packet.get("text") else {}
        if message.get("type") == "speech":
            ws.send_json({"type": "done", "id": message["id"]})
        if any(e["type"] == kind for e in message.get("events", [])):
            return message["events"]


def pcm(ms, level=0.0):
    return (sound(ms, level) * 32767).astype("<i2").tobytes()


def test_a_spoken_call_from_start_to_recording(db_path, business, tmp_path):
    with aloud(db_path, business, tmp_path, "How much is the call-out fee?") as client:
        assert client.get("/api/desk").json()["voice"] is True
        with client.websocket_connect("/ws/voice?scene=price") as ws:
            call = ws.receive_json()["call"]
            assert "recorded" in spoken(until(ws, "agent"))
            until(ws, "spoken")
            for junk in (
                "",
                "[]",
                '{"type": "done"}',
                '{"type": "stopped", "id": {}, "ms": []}',
                '{"type": "nonsense"}',
            ):
                ws.send_text(junk)
            ws.send_bytes(b"\x01")  # half a sample
            for _ in range(8):
                ws.send_bytes(pcm(100, 0.5))
            for _ in range(5):
                ws.send_bytes(pcm(100))
            assert until(ws, "caller")[0]["text"] == "How much is the call-out fee?"
            assert "$89" in spoken(until(ws, "agent"))
            until(ws, "timing")
        assert client.get("/api/calls").json()[0]["audio"] is True
        assert client.get(f"/api/calls/{call}/sound.wav").content[:4] == b"RIFF"
        assert client.post("/api/demo/reset").status_code == 200
        assert client.get(f"/api/calls/{call}/sound.wav").status_code == 404
        assert not list((tmp_path / "sound").iterdir())


def test_the_server_has_the_words_ready_that_bridge_a_silence(db_path, business, tmp_path, monkeypatch):
    monkeypatch.setattr(voice_call, "AFTER_NOTHING", 0.1)
    model = Slow((0.4, "Which area is that?"))
    client = aloud(db_path, business, tmp_path, "leak", llm=model)
    with client, client.websocket_connect("/ws/voice?scene=price") as ws:
        until(ws, "spoken")
        ws.send_bytes(pcm(600, 0.5) + pcm(500))
        assert until(ws, "hold")[0]["text"] == voice_call.ONE_MOMENT
        assert spoken(until(ws, "agent")) == "Which area is that?"


def test_without_recording_nothing_is_kept_and_nothing_else_is_said(db_path, business, tmp_path):
    with aloud(db_path, dataclasses.replace(business, keep_audio=False), tmp_path) as client:
        with client.websocket_connect("/ws/voice?scene=price") as ws:
            greeting = spoken(until(ws, "agent"))
            ws.send_bytes(pcm(500, 0.5))
        assert "recorded" not in greeting and "written down" in greeting
        assert not (tmp_path / "sound").exists()


def test_who_may_open_the_spoken_channel(client, db_path, business, tmp_path):
    with aloud(db_path, business, tmp_path) as speaking:
        attempts = [
            (speaking, "/ws/voice?scene=price", {"origin": "https://evil.example"}),
            (speaking, "/ws/voice?scene=nope", {}),
            (speaking, "/ws/voice", {}),
            (client, "/ws/voice?scene=price", {}),  # no speech models here
        ]
        for where, path, headers in attempts:
            with pytest.raises(WebSocketDisconnect), where.websocket_connect(path, headers=headers):
                pass
        assert speaking.get("/api/voice/book/0.wav").content[:4] == b"RIFF"
        for path in ("book/99", "book/-1", "nope/0", "book/x"):
            assert speaking.get(f"/api/voice/{path}.wav").status_code in (404, 422)
        assert client.get("/api/voice/book/0.wav").status_code == 404


def test_the_text_demo_runs_without_the_speech_libraries(tmp_path):
    """Most people start with requirements.txt alone. Here the libraries are hidden from a new interpreter."""
    program = """
import sys
from importlib import machinery

class Hidden(machinery.PathFinder):
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name.split(".")[0] in ("numpy", "onnxruntime", "sherpa_onnx"):
            return None
        return super().find_spec(name, path, target)

sys.meta_path = [Hidden if f is machinery.PathFinder else f for f in sys.meta_path]
from fastapi.testclient import TestClient
from frontdesk.__main__ import app

with TestClient(app(), base_url="http://127.0.0.1") as client:
    assert client.get("/api/desk").json()["voice"] is False
    with client.websocket_connect("ws://127.0.0.1/ws/conversation") as ws:
        ws.send_json({"type": "start", "scene": "price"})
        ws.receive_json(), ws.receive_json()
        ws.send_json({"type": "say", "text": "How much is the call-out fee?"})
        assert "$89" in str(ws.receive_json())
    assert len(client.get("/api/calls").json()) == 1
    assert client.post("/api/demo/reset").status_code == 200
assert "numpy" not in sys.modules
print("fine")
"""
    settings = {"PATH": "", "DATABASE_PATH": str(tmp_path / "desk.db"), "LLM_PROVIDER": "offline"}
    run = subprocess.run(
        [sys.executable, "-c", program], cwd=ROOT, env=settings, capture_output=True, text=True, timeout=60
    )
    assert run.stdout.endswith("fine\n"), run.stderr[-2000:]
