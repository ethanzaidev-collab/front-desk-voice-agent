"""SQLite storage. The rule that matters most lives in the schema: one technician, one cell, one visit."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    area_id TEXT NOT NULL,
    address TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'office',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS customers_phone ON customers (phone);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY,
    reference TEXT NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL REFERENCES customers (id) ON DELETE CASCADE,
    technician_id TEXT NOT NULL,
    service_id TEXT NOT NULL,
    area_id TEXT NOT NULL,
    address TEXT NOT NULL,
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL CHECK (end_min > start_min),
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled', 'completed')),
    problem TEXT NOT NULL DEFAULT '',
    request_key TEXT UNIQUE,
    created_at INTEGER NOT NULL,
    call_id TEXT  -- the last conversation that booked or moved it
);
CREATE INDEX IF NOT EXISTS appointments_customer ON appointments (customer_id, start_min);
CREATE INDEX IF NOT EXISTS appointments_time ON appointments (start_min);

-- Every booked visit holds its quarter-hours here. The primary key makes a double booking impossible to store,
-- whatever the code above it does.
CREATE TABLE IF NOT EXISTS occupancy (
    technician_id TEXT NOT NULL,
    cell INTEGER NOT NULL,
    appointment_id INTEGER NOT NULL REFERENCES appointments (id) ON DELETE CASCADE,
    PRIMARY KEY (technician_id, cell)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS occupancy_appointment ON occupancy (appointment_id);

-- Failed identity checks of the last day, so that hanging up and calling again does not start the count at zero.
CREATE TABLE IF NOT EXISTS failed_checks (
    id INTEGER PRIMARY KEY,
    line TEXT NOT NULL,  -- phone:+1... or chat:+1...
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS failed_checks_line ON failed_checks (line, at);

CREATE TABLE IF NOT EXISTS time_off (
    id INTEGER PRIMARY KEY,
    technician_id TEXT NOT NULL,
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL,
    reason TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    caller_number TEXT,
    customer_id INTEGER REFERENCES customers (id) ON DELETE SET NULL,
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    outcome TEXT,
    summary TEXT
);

CREATE TABLE IF NOT EXISTS events (
    call_id TEXT NOT NULL REFERENCES calls (id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    ms INTEGER NOT NULL,  -- since the call began
    type TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (call_id, seq)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    call_id TEXT REFERENCES calls (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    body TEXT NOT NULL,
    warning TEXT,  -- what the office should know before trusting the name
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY,
    call_id TEXT REFERENCES calls (id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    details TEXT NOT NULL,
    phone TEXT,
    created_at INTEGER NOT NULL
);
"""


def connect(path: Path | str, create: bool = False) -> sqlite3.Connection:
    """A connection of one's own: transactions must not be shared between conversations."""
    if create and str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # Transactions are opened by hand in write(), so that the write lock is taken before anything is checked.
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA secure_delete = ON")
    if create:
        conn.executescript(SCHEMA)
    return conn


@contextmanager
def write(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """One write transaction. IMMEDIATE takes the lock first: what is checked inside cannot change before commit."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
