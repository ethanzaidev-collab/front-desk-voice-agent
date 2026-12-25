"""Clocks, and every conversion between local time, stored time and spoken time.

Stored times are whole minutes since 1970 in UTC, so arithmetic never crosses a clock change. Local time is only
used to decide what is on offer and to say it out loud.
"""

from __future__ import annotations

import time as _time
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class FixedClock:
    """Stands still until told otherwise. For tests and replays."""

    def __init__(self, at: datetime) -> None:
        self.at = at

    def now(self) -> datetime:
        return self.at

    def advance(self, **delta: int) -> None:
        self.at += timedelta(**delta)


class DemoClock:
    """Starts at a chosen moment and runs at normal speed from there."""

    def __init__(self, start: datetime) -> None:
        self.start = start
        self.began = _time.monotonic()

    def now(self) -> datetime:
        return self.start + timedelta(seconds=_time.monotonic() - self.began)


def to_minutes(at: datetime) -> int:
    return int(at.timestamp()) // 60


def to_local(minutes: int, tz: ZoneInfo) -> datetime:
    return datetime.fromtimestamp(minutes * 60, tz)


def local_minutes(day: date, at: time, tz: ZoneInfo) -> int | None:
    """Stored minutes for a local wall-clock time.

    None when the clock skips that time in spring. When a time happens twice in autumn, the first one counts.
    """
    local = datetime.combine(day, at, tzinfo=tz)
    minutes = to_minutes(local)
    return minutes if to_local(minutes, tz).replace(tzinfo=None) == local.replace(tzinfo=None) else None


def day_bounds(day: date, tz: ZoneInfo) -> tuple[int, int]:
    """Start and end of a local day: 23, 24 or 25 hours apart."""
    start = datetime.combine(day, time(), tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=tz)
    return to_minutes(start), to_minutes(end)


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def say_day(day: date) -> str:
    return f"{day:%A}, {day:%B} {_ordinal(day.day)}"


def say_time(at: time) -> str:
    hour = at.hour % 12 or 12
    half = "AM" if at.hour < 12 else "PM"
    return f"{hour}:{at.minute:02d} {half}" if at.minute else f"{hour} {half}"


def say_money(cents: int) -> str:
    dollars, rest = divmod(cents, 100)
    return f"${dollars:,}.{rest:02d}" if rest else f"${dollars:,}"
