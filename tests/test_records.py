"""Reading calls back, and making sure that deleted means gone."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from frontdesk import records, seed
from frontdesk.offline import OfflineModel
from frontdesk.server import create_app
from frontdesk.times import to_minutes
from frontdesk.voice.recording import path_of
from tests.conftest import dump


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "recordings").mkdir()
    return tmp_path / "recordings"


def everywhere(conn, db_path, folder) -> str:
    """All text the program still holds: every column of every table, and the raw bytes of the files."""
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    rows = repr([[tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in tables])
    files = [p.read_bytes().decode("latin-1") for p in db_path.parent.glob("desk.db*")]
    return rows + "".join(files) + repr(sorted(p.name for p in folder.iterdir()))


def test_forgetting_a_customer_leaves_no_trace(talk, conn, db_path, folder):
    from pathlib import Path

    db_path = Path(db_path)
    phone = seed.MARIA["phone"]
    reference = conn.execute(
        "SELECT reference FROM appointments WHERE customer_id = 1 AND status = 'booked'"
    ).fetchone()[0]
    calls = []
    # She moves a visit, leaves a message, reports gas, and a contact is created by a booking she makes unverified.
    for lines in (
        ["I need to move my appointment", "Maria Kestrel", "Friday morning", "the first one"],
        ["I'd like to leave a message", "Maria Kestrel", "The Lantern Hill gate code changed"],
        ["I smell gas at Lantern Hill"],
        ["My tap is leaking in Millrace", "the first one", "Maria Kestrel", "27 Lantern Hill", "Yes"],
    ):
        c = talk(number=phone)
        for line in lines:
            c.turn(line)
        c.hang_up()
        calls.append(c.session.call_id)
        path_of(folder, c.session.call_id).write_bytes(b"sound")
    # From the web chat she is known only by what she typed.
    chat = talk(number=None, channel="web_chat")
    for line in ("I want to cancel my booking", "Maria Kestrel", "202 555 0142", reference):
        chat.turn(line)
    chat.hang_up()
    calls.append(chat.session.call_id)
    # In another chat somebody only leaves her number for a callback, under another name.
    note = talk(number=None, channel="web_chat")
    for line in ("I'd like to leave a message", "Nadia Vance", "Please call back about the gate", "202 555 0142"):
        note.turn(line)
    note.hang_up()
    calls.append(note.session.call_id)
    # Somebody else's records must survive.
    other = talk(number=seed.NEW_CALLER)
    other.turn("How much is the call-out fee?")
    other.hang_up()
    path_of(folder, other.session.call_id).write_bytes(b"sound")
    others = conn.execute("SELECT * FROM appointments WHERE customer_id BETWEEN 2 AND 200 ORDER BY id").fetchall()

    before = everywhere(conn, db_path, folder)
    secrets = ["Maria Kestrel", "Lantern Hill gate", "about the gate", phone, "27 Lantern Hill", reference, *calls]
    assert all(s in before for s in secrets)
    gone = records.forget(conn, folder, "(202) 555-0142")
    assert gone["customers"] == 2 and gone["calls"] == 6
    after = everywhere(conn, db_path, folder)
    assert [s for s in secrets if s in after] == []
    assert (
        conn.execute("SELECT * FROM appointments WHERE customer_id BETWEEN 2 AND 200 ORDER BY id").fetchall() == others
    )
    assert path_of(folder, other.session.call_id).exists()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_forgetting_nobody_changes_nothing(conn, folder):
    before = dump(conn)
    assert records.forget(conn, folder, seed.STRANGER) == {"customers": 0, "visits": 0, "calls": 0}
    for bad in ("%", "", "0142"):
        with pytest.raises(ValueError):
            records.forget(conn, folder, bad)
    assert dump(conn) == before


def test_purge_by_age(talk, conn, folder, business, clock):
    old = talk()
    old.turn("How much is the call-out fee?")
    old.hang_up()
    path_of(folder, old.session.call_id).write_bytes(b"sound")
    limit = to_minutes(clock.now()) + business.limits.retention_days * 24 * 60
    visits = dump(conn, "appointments")
    assert records.purge(conn, folder, business, limit) == 0
    clock.advance(days=business.limits.retention_days)
    new = talk()
    new.turn("How much is the call-out fee?")
    new.hang_up()
    assert records.purge(conn, folder, business, limit + 1) == 1
    assert [r[0] for r in conn.execute("SELECT id FROM calls")] == [new.session.call_id]
    assert not list(folder.iterdir()) and dump(conn, "appointments") == visits


def test_old_calls_are_gone_after_a_start(talk, conn, db_path, business, folder):
    old = talk(at=business.demo_open_at.replace(year=2020))
    old.turn("How much is the call-out fee?")
    old.hang_up()
    path_of(folder, old.session.call_id).write_bytes(b"sound")
    with TestClient(create_app(db_path, business, OfflineModel(), recordings=folder)) as client:
        assert client.get("/api/calls").json() == [] and not list(folder.iterdir())


def test_the_command_line(talk, conn, db_path, folder, monkeypatch, capsys):
    c = talk(number=seed.MARIA["phone"])
    c.turn("How much is the call-out fee?")
    c.hang_up()
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setattr("sys.argv", ["records", "forget", "--phone", "202-555-0142"])
    records.main()
    assert capsys.readouterr().out == "Removed: customers 1, visits 2, calls 1\n"
    monkeypatch.setattr("sys.argv", ["records", "purge"])
    records.main()
    assert capsys.readouterr().out == "Removed: calls 0\n"


def test_calls_can_be_read_back(db_path, business, folder):
    with TestClient(create_app(db_path, business, OfflineModel(), recordings=folder)) as client:
        with client.websocket_connect("/ws/conversation") as ws:
            ws.send_json({"type": "start", "scene": "price"})
            call = ws.receive_json()["call"]
            live = ws.receive_json()["events"]
            ws.send_json({"type": "say", "text": "How much is the call-out fee?"})
            live += ws.receive_json()["events"]
        listed = client.get("/api/calls").json()
        assert [c["id"] for c in listed] == [call] and listed[0]["audio"] is False
        stored = client.get(f"/api/calls/{call}").json()["events"]
        assert [{k: v for k, v in e.items() if k != "at"} for e in stored[: len(live)]] == live
        assert sorted(e["at"] for e in stored) == [e["at"] for e in stored] and stored[-1]["at"] >= 0
        assert client.get("/api/calls/nope").status_code == 404
        assert client.get(f"/api/calls/{call}/sound.wav").status_code == 404
        path_of(folder, call).write_bytes(b"RIFF")
        assert client.get(f"/api/calls/{call}/sound.wav").content == b"RIFF"
        assert client.get("/api/calls/..%2Fdesk/sound.wav").status_code == 404
