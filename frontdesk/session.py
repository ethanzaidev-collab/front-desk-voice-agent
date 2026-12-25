"""The state of one conversation. Only code writes to it; the model sees what the prompt and tool results show."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .facts import FactBook
from .times import Clock

CHANNELS = ("web_chat", "browser_voice", "phone")


@dataclass
class Session:
    channel: str
    clock: Clock
    caller_number: str | None = None  # from the line, never from what somebody says
    call_id: str = field(default_factory=lambda: secrets.token_hex(8))
    state: str = "active"  # active, transferred, ended
    turn: int = 0
    facts: FactBook = field(default_factory=FactBook)
    done: set[str] = field(default_factory=set)  # book, move, cancel, message, transfer, emergency, verify
    called_off: bool = False  # the last thing done to a visit was to cancel it, so nothing may be called booked
    customer_ids: tuple[int, ...] = ()  # set only by a successful identity check; the oldest record comes first
    failed_verifications: int = 0
    unclear_addresses: int = 0
    emergency: str | None = None
    confirms_playback: bool = False  # the channel reports what was really played, so nothing counts as heard before
    history: list[dict[str, Any]] = field(default_factory=list)  # what the model is shown
    details: list[tuple[str, str]] = field(default_factory=list)  # what changed, for the office screen
    events: int = 0
    started: datetime = field(init=False)

    def __post_init__(self) -> None:
        if self.channel not in CHANNELS:
            raise ValueError(f"unknown channel: {self.channel}")
        self.started = self.clock.now()

    @property
    def verified(self) -> bool:
        return bool(self.customer_ids)

    @property
    def customer_id(self) -> int | None:
        return self.customer_ids[0] if self.customer_ids else None
