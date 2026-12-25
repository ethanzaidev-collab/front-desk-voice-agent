"""The web layer: who may connect, what it does with rubbish, and what the office screen gets."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from frontdesk.offline import OfflineModel
from frontdesk.server import create_app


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
        for line in ("My tap is leaking, I'm in Millrace.", "The second one", "Tom Bramley", "14 Kettle Lane"):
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
        for line in ("My tap is leaking, I'm in Millrace.", "The second one", "Tom Bramley", "14 Kettle Lane"):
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
