"""Finished calls: reading them back, and getting rid of them.

python -m frontdesk.records purge                      # calls older than records.retention_days
python -m frontdesk.records forget --phone 2025550142  # everything about one customer
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from .config import ROOT, Business, load_business
from .db import connect, write
from .identity import normalise_phone
from .times import SystemClock, to_minutes


def path_of(folder: Path, call_id: str) -> Path:
    """Where the sound of a call is kept, if it was a spoken one."""
    if not call_id.isalnum():
        raise ValueError("not a call id")
    return folder / f"{call_id}.wav"


def recent(conn: sqlite3.Connection, folder: Path, limit: int = 12) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT c.*, (SELECT MAX(ms) FROM events WHERE call_id = c.id) AS length FROM calls c"
        " WHERE ended_at IS NOT NULL AND EXISTS (SELECT 1 FROM events WHERE call_id = c.id AND type = 'caller')"
        " ORDER BY c.rowid DESC LIMIT ?",
        (limit,),
    )
    return [_head(row, folder) for row in rows]


def _head(row: sqlite3.Row, folder: Path) -> dict[str, Any]:
    return {
        "id": row["id"],
        "channel": row["channel"],
        "number": row["caller_number"],
        "started": row["started_at"],
        "summary": row["summary"],
        "ms": row["length"] or 0,
        "audio": path_of(folder, row["id"]).is_file(),
    }


def one(conn: sqlite3.Connection, folder: Path, call_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT c.*, (SELECT MAX(ms) FROM events WHERE call_id = c.id) AS length FROM calls c WHERE id = ?", (call_id,)
    ).fetchone()
    if row is None:
        return None
    events = conn.execute("SELECT ms, type, payload FROM events WHERE call_id = ? ORDER BY seq", (call_id,))
    return {
        **_head(row, folder),
        # `at` is when it happened, in ms since the call began. Speech brings its own: a sentence starts when the one
        # before it has ended, not when it was sent.
        "events": [{"at": e["ms"], "type": e["type"], **json.loads(e["payload"])} for e in events],
    }


# --- removal --------------------------------------------------------------------------------------------------------


def _drop_calls(conn: sqlite3.Connection, folder: Path, where: str, values: tuple) -> int:
    """Delete calls with everything that hangs on them: transcript, messages, tickets and the sound."""
    calls = [row["id"] for row in conn.execute(f"SELECT id FROM calls WHERE {where}", values)]  # noqa: S608
    for call in calls:
        path_of(folder, call).unlink(missing_ok=True)
        conn.execute("DELETE FROM calls WHERE id = ?", (call,))  # the rest follows through foreign keys
        conn.execute("UPDATE appointments SET call_id = NULL WHERE call_id = ?", (call,))
    return len(calls)


def _shred(conn: sqlite3.Connection) -> None:
    """Deleted rows stay readable in the file until it is rewritten."""
    conn.execute("VACUUM")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def purge(conn: sqlite3.Connection, folder: Path, business: Business, now: int) -> int:
    """Remove calls past their retention. Appointments stay; they are the company's calendar."""
    before = now - business.limits.retention_days * 24 * 60
    with write(conn):
        gone = _drop_calls(conn, folder, "started_at < ?", (before,))
        conn.execute("DELETE FROM failed_checks WHERE at < ?", (now - 24 * 60,))
    kept = {row["id"] for row in conn.execute("SELECT id FROM calls")}
    for sound in folder.glob("*.wav") if folder.is_dir() else ():
        if sound.stem not in kept:  # its call was deleted, or never properly ended
            sound.unlink(missing_ok=True)
    _shred(conn)
    return gone


def forget(conn: sqlite3.Connection, folder: Path, phone: str) -> dict[str, int]:
    """Remove a customer: their record, visits, calls, messages, tickets and recordings.

    Everything is found by phone number. That includes contacts the desk created during calls, and calls in which
    somebody else was speaking about them from this number.
    """
    number = normalise_phone(phone)
    if number is None:
        raise ValueError("that is not a phone number")
    with write(conn):
        people = [row["id"] for row in conn.execute("SELECT id FROM customers WHERE phone = ?", (number,))]
        marks = ",".join("?" * len(people)) or "NULL"
        calls = _drop_calls(
            conn,
            folder,
            f"caller_number = ? OR customer_id IN ({marks})"
            f" OR id IN (SELECT call_id FROM appointments WHERE customer_id IN ({marks}))"
            " OR id IN (SELECT call_id FROM messages WHERE phone = ?) OR id IN (SELECT call_id FROM tickets WHERE phone = ?)",
            (number, *people, *people, number, number),
        )
        visits = conn.execute(f"SELECT COUNT(*) FROM appointments WHERE customer_id IN ({marks})", people).fetchone()[0]
        conn.execute(f"DELETE FROM customers WHERE id IN ({marks})", people)
        conn.execute("DELETE FROM failed_checks WHERE line IN (?, ?)", (f"phone:{number}", f"chat:{number}"))
    _shred(conn)
    return {"customers": len(people), "visits": visits, "calls": calls}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("purge")
    commands.add_parser("forget").add_argument("--phone", required=True)
    args = parser.parse_args()
    path = Path(os.environ.get("DATABASE_PATH") or ROOT / "data" / "frontdesk.db")
    folder = Path(os.environ.get("RECORDINGS_PATH") or path.parent / "recordings")
    conn = connect(path)
    if args.command == "purge":
        gone = {"calls": purge(conn, folder, load_business(), to_minutes(SystemClock().now()))}
    else:
        gone = forget(conn, folder, args.phone)
    print("Removed:", ", ".join(f"{what} {count}" for what, count in gone.items()))


if __name__ == "__main__":
    main()
