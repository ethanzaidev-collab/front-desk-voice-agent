"""The conversation engine. Text comes in, events come out. Channels (chat, browser voice, phone) are shells around it.

One caller turn runs like this: the emergency rules look first, then the model may use tools a few times, and what it
finally wants to say is checked before anybody hears it. Transfers, emergencies and goodbyes are spoken by code.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from datetime import timedelta
from typing import Any

from . import emergency, facts
from .config import Business
from .db import write
from .llm import LLM, ModelError
from .prompts import system_prompt
from .session import Session
from .times import to_minutes
from .tools import Desk

log = logging.getLogger(__name__)
Event = dict[str, Any]

TRANSFER = "I'm connecting you with a colleague now. Please stay on the line."
CANNOT_ANSWER_OPEN = (
    "I'm not able to answer that reliably, so I'm connecting you with a colleague. Please stay on the line."
)
CANNOT_ANSWER_CLOSED = "I'm not able to answer that reliably. If you tell me your full name and your question, I'll pass it on to the office."
LIMIT_OPEN = "This has taken a while, so I'm connecting you with a colleague. Please stay on the line."
LIMIT_CLOSED = "I have to end this conversation here. Please contact us again during opening hours. Goodbye."


class Conversation:
    def __init__(self, business: Business, conn: sqlite3.Connection, session: Session, llm: LLM) -> None:
        self.business = business
        self.conn = conn
        self.session = session
        self.llm = llm
        self.desk = Desk(business, conn, session)
        self._events: list[Event] = []

    # --- public ------------------------------------------------------------------------------------------------

    def start(self) -> list[Event]:
        """Open the conversation. The greeting says that this is a machine and that the call is written down."""
        s = self.session
        with write(self.conn):
            self.conn.execute(
                "INSERT INTO calls (id, channel, caller_number, started_at) VALUES (?, ?, ?, ?)",
                (s.call_id, s.channel, s.caller_number, to_minutes(s.started)),
            )
        verb = "messaging" if s.channel == "web_chat" else "calling"
        greeting = (
            f"Thanks for {verb} {self.business.spoken_name}. I'm the automated assistant, and this conversation is "
            "written down."
        )
        if self.business.is_open(s.clock.now()):
            greeting += " How can I help?"
        else:
            hours = self.desk.hours_fact()
            greeting += (
                f" The office is closed right now. We're open {{{hours.ref}}}. I can take a message and have someone "
                "call you back. If this is an emergency, tell me what is happening."
            )
        self._speak(greeting, "system")
        return self._flush()

    def turn(self, text: str) -> list[Event]:
        """One thing the caller said, and everything that follows from it."""
        s = self.session
        if s.state != "active":
            return [{"type": "status", "state": s.state}]
        said = " ".join(emergency.normalise(text).split())[: self.business.limits.max_message_chars]
        if not said:
            return []
        s.turn += 1
        self._emit("caller", text=said)
        s.history.append({"role": "caller", "text": said})

        if kind := emergency.detect(said):  # before any limit: nobody runs out of turns with a gas leak
            self._emergency(kind, "keywords", said)
        elif self._over_limit():
            self._stop(LIMIT_OPEN, LIMIT_CLOSED)
        else:
            self._answer(said)
        return self._flush()

    def hang_up(self) -> list[Event]:
        """The caller left."""
        if self.session.state == "active":
            self._close("ended")
        return self._flush()

    # --- one turn ----------------------------------------------------------------------------------------------

    def _over_limit(self) -> bool:
        limits, s = self.business.limits, self.session
        return s.turn > limits.max_turns or s.clock.now() - s.started > timedelta(minutes=limits.max_minutes)

    def _answer(self, said: str) -> None:
        system, held_back = system_prompt(self.business, self.session), 0
        for _ in range(self.business.limits.max_model_steps):
            try:
                reply = self.llm.reply(system, self.session.history, self.desk.specs)
            except ModelError as error:
                log.warning("model failed: %s", error)
                self._emit("model_error")
                break
            if reply.calls:
                if self._use_tools(reply.calls, said):
                    return
                continue
            problems = (
                facts.check(reply.text, self.session.facts, done=self.session.done, verified=self.session.verified)
                if reply.text.strip()
                else [facts.Violation("malformed_placeholder", "(nothing)")]
            )
            if not problems:
                self._speak(reply.text.strip(), "model")
                return
            self._emit("blocked", text=reply.text, reasons=[{"code": p.code, "detail": p.detail} for p in problems])
            held_back += 1
            if held_back > 1:
                break
            self.session.history.append({"role": "agent", "text": reply.text, "calls": []})
            self.session.history.append({"role": "notice", "text": facts.explain(problems)})
        self._fallback()

    def _use_tools(self, calls: list, said: str) -> bool:
        """Run the calls. True when code has taken over and the model's turn is finished."""
        self.session.history.append(
            {"role": "agent", "text": "", "calls": [{"id": c.id, "name": c.name, "args": c.args} for c in calls]}
        )
        control = None
        for call in calls:
            began = time.perf_counter()
            if control:  # nothing runs after a hand-over
                outcome_result: dict[str, Any] = {"status": "not_run"}
            else:
                outcome = self.desk.run(call.name, call.args)
                outcome_result = outcome.result
                if outcome.control:
                    control = outcome
            self.session.history.append({"role": "tool", "id": call.id, "name": call.name, "result": outcome_result})
            took = round((time.perf_counter() - began) * 1000, 1)
            self._emit("tool", name=call.name, args=call.args, result=outcome_result, ms=took)
        if control is None:
            return False
        if control.control == "emergency":
            self._emergency(control.detail, "model", said)
        elif control.control == "transfer":
            self._transfer(TRANSFER, control.detail)
        else:
            self._speak(f"Thanks for contacting {self.business.spoken_name}. Goodbye.", "system")
            self._close("ended")
        return True

    def _fallback(self) -> None:
        if self.business.is_open(self.session.clock.now()):
            self._transfer(CANNOT_ANSWER_OPEN, "cannot_help")
        else:
            self._speak(CANNOT_ANSWER_CLOSED, "system")

    def _stop(self, when_open: str, when_closed: str) -> None:
        if self.business.is_open(self.session.clock.now()):
            self._transfer(when_open, "limit")
        else:
            self._speak(when_closed, "system")
            self._close("ended")

    def _transfer(self, words: str, reason: str) -> None:
        self.session.done.add("transfer")
        self._speak(words, "system")
        self._emit("transfer", reason=reason, to="office")
        self._close("transferred")

    def _emergency(self, kind: str, source: str, said: str) -> None:
        """From here on nothing the caller or the model says can slow this down."""
        s, plan = self.session, self.business.emergencies[kind]
        s.emergency = kind
        s.done |= {"emergency", "transfer"}
        with write(self.conn):
            self.conn.execute(
                "INSERT INTO tickets (call_id, kind, label, details, phone, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (s.call_id, kind, plan.label, said, s.caller_number, to_minutes(s.clock.now())),
            )
        s.details.append(("Urgent ticket", plan.label))
        self._emit("emergency", kind=kind, label=plan.label, source=source)
        self._speak(plan.script, "system")
        self._emit("transfer", reason="emergency", to="on_call")
        self._close("transferred")

    # --- output ------------------------------------------------------------------------------------------------

    def _speak(self, text: str, source: str) -> None:
        book = self.session.facts
        pieces = facts.segments(text, book)
        for piece in pieces:
            if ref := piece.get("ref"):
                fact = book.facts[ref]
                fact.spoken_turn = self.session.turn if fact.spoken_turn is None else fact.spoken_turn
        self.session.history.append({"role": "agent", "text": text, "calls": []})
        self._emit("agent", segments=pieces, source=source)

    def _close(self, state: str) -> None:
        s = self.session
        s.state = state
        outcome, summary = self._summary()
        with write(self.conn):
            self.conn.execute(
                "UPDATE calls SET ended_at = ?, outcome = ?, summary = ?, customer_id = ? WHERE id = ?",
                (to_minutes(s.clock.now()), outcome, summary, s.customer_id, s.call_id),
            )
        details = [{"label": label, "value": value} for label, value in s.details]
        self._emit("status", state=state, outcome=outcome, summary=summary, details=details)

    def _summary(self) -> tuple[str, str]:
        """What happened, from what was done and not from what was said."""
        s = self.session
        lines = {
            "emergency": s.emergency
            and f"{self.business.emergencies[s.emergency].label}. Sent to the on-call technician.",
            "book": "Booked a visit.",
            "move": "Moved a visit.",
            "cancel": "Cancelled a visit.",
            "message": "Left a message for the office.",
            "transfer": None if s.emergency else "Passed to a colleague.",
        }
        happened = [name for name in lines if name in s.done and lines[name]]
        words = [lines[name] for name in happened] or ["No changes were made."]
        if s.verified:
            words.insert(0, "Caller verified.")
        elif s.failed_verifications:
            words.insert(0, f"Identity check failed {s.failed_verifications} time(s).")
        return (happened[0] if happened else "information"), " ".join(words)

    def _emit(self, type_: str, **payload: Any) -> None:
        s = self.session
        s.events += 1
        with write(self.conn):
            self.conn.execute(
                "INSERT INTO events (call_id, seq, at, type, payload) VALUES (?, ?, ?, ?, ?)",
                (s.call_id, s.events, to_minutes(s.clock.now()), type_, json.dumps(payload, ensure_ascii=False)),
            )
        self._events.append({"type": type_, **payload})

    def _flush(self) -> list[Event]:
        events, self._events = self._events, []
        return events
