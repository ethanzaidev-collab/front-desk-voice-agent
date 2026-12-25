from __future__ import annotations

import shutil
import signal
from datetime import datetime

import pytest

from frontdesk import seed
from frontdesk.config import load_business
from frontdesk.db import connect
from frontdesk.engine import Conversation
from frontdesk.facts import plain
from frontdesk.llm import Call, Reply
from frontdesk.offline import OfflineModel
from frontdesk.session import Session
from frontdesk.times import FixedClock


@pytest.fixture(autouse=True)
def a_test_that_hangs_fails():
    """A broken socket test would otherwise wait forever. The alarm repeats, because closing down can hang as well."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def stop(*_):
        raise TimeoutError("this test took more than a minute")

    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, 60, 2)
    yield
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, before)


@pytest.fixture(scope="session")
def business():
    return load_business()


@pytest.fixture(scope="session")
def sample(tmp_path_factory, business):
    path = tmp_path_factory.mktemp("sample") / "sample.db"
    conn = seed.create(path, business)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    return path


@pytest.fixture
def db_path(sample, tmp_path):
    return shutil.copy(sample, tmp_path / "desk.db")


@pytest.fixture
def conn(db_path):
    connection = connect(db_path)
    yield connection
    connection.close()


@pytest.fixture
def clock(business):
    return FixedClock(business.demo_open_at)


class Script:
    """A model that says exactly what a test tells it to, one reply per request."""

    name = "script"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    def reply(self, system, history, tools):
        self.seen.append((system, [dict(h) for h in history]))
        if not self.replies:
            raise AssertionError("the script has run out of replies")
        nxt = self.replies.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return Reply(nxt) if isinstance(nxt, str) else nxt


def use(tool, /, **args):
    return Reply(calls=[Call(f"t-{tool}", tool, args)])


@pytest.fixture
def talk(business, conn, clock):
    """talk(model or None, number, channel) -> a started conversation."""

    def start(llm=None, number=seed.NEW_CALLER, channel="browser_voice", at: datetime | None = None):
        clock.at = at or clock.at
        conversation = Conversation(business, conn, Session(channel, clock, number), llm or OfflineModel())
        conversation.greeting = conversation.start()
        return conversation

    return start


def spoken(events) -> str:
    return " ".join(plain(e["segments"]) for e in events if e["type"] == "agent")


def kinds(events) -> list[str]:
    return [e["type"] for e in events]


def dump(conn, *tables) -> dict:
    """The stored rows, to compare the database before and after."""
    tables = tables or ("customers", "appointments", "occupancy", "messages", "tickets")
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in tables}
