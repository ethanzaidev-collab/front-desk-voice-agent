"""The conversation engine. Text comes in, events come out. Channels (chat, browser voice, phone) are shells around it.

One caller turn runs like this: the emergency rules look first, then the model may use tools a few times, and what it
finally wants to say is checked before anybody hears it. Transfers, emergencies and goodbyes are spoken by code.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from typing import Any

from . import emergency, facts
from .config import Business
from .db import write
from .llm import LLM, ModelError, Reply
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
CANNOT_ANSWER_CLOSED = (
    "I'm not able to answer that reliably. If you tell me your full name, your phone number and your question, I'll pass "
    "it on to the office."
)
WORDS_KEPT = "Thank you. I've passed that on to the office, word for word, and someone will call you back. Goodbye."
PARDON = "Sorry, I didn't catch that. Please say it again."
LIMIT_OPEN = "This has taken a while, so I'm connecting you with a colleague. Please stay on the line."
LIMIT_CLOSED = "I have to end this conversation here. Please contact us again during opening hours. Goodbye."


class CallRemoved(Exception):
    """Somebody had this customer's data deleted while the call was still going on. Nothing more may be stored."""


class Conversation:
    def __init__(
        self,
        business: Business,
        conn: sqlite3.Connection,
        session: Session,
        llm: LLM,
        unsayable: Callable[[str], list[str]] | None = None,
        recorded: bool = False,
    ) -> None:
        self.business = business
        self.conn = conn
        self.session = session
        self.llm = llm
        self.desk = Desk(business, conn, session)
        self.unsayable = unsayable  # words of a sentence the voice does not know
        self.recorded = recorded  # the audio is kept, so the greeting has to say so
        self.removed = False  # the customer had their data deleted during the call
        # A voice channel can fill the silence. It is asked again and again while the model is thinking, with the tool
        # that was used last, and says what it is telling the caller, if anything.
        self.holding: Callable[[str | None], str | None] = lambda tool: None
        self.tell: Callable[[Event], None] = lambda event: None  # hears of every event at once, not after the turn
        self._urgent = threading.Event()  # an emergency was heard while an earlier turn is still being worked out
        self._gone = False
        self._model = ThreadPoolExecutor(1)
        self._asked_for_words = False  # the model failed at night, and the caller was asked to say what it is about
        self._events: list[Event] = []
        self._playing: list[dict[str, Any]] | None = None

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
            f"{'recorded' if self.recorded else 'written down'}."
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

    def turn(self, text: str, also_heard: tuple[str, ...] = ()) -> list[Event]:
        """One thing the caller said, and everything that follows from it.

        `also_heard` is how else a recogniser understood it. Only the emergency keywords look at that.
        """
        s = self.session
        if s.state != "active":
            return [{"type": "status", "state": s.state}]
        everything = " ".join(emergency.normalise(text).split())
        said = everything[: self.business.limits.max_message_chars]
        if not said:
            return []
        missed = self.played(0)  # a channel that confirms playback has done so by now; the rest was not heard
        s.turn += 1
        self._emit("caller", text=said)
        s.history.append({"role": "caller", "text": said})

        heard = (everything, *also_heard)  # also what is too long for the model
        kinds = [emergency.detect(text) or (s.turn == 1 and emergency.shouted(text)) for text in heard]
        if kind := next(filter(None, kinds), None):  # before any limit: nobody runs out of turns with a gas leak
            self._emergency(kind, "keywords", said)
        elif self._over_limit():
            self._stop(LIMIT_OPEN, LIMIT_CLOSED)
        else:
            self._answer(said)
        return missed + self._flush()

    def overheard(self, *texts: str) -> None:
        """The channel calls this the moment words are known, from any thread, and then queues them as a turn.

        Turns come one after the other, and a model can take many seconds. An emergency does not wait for that: the
        answer that is being worked out is given up, and the next turn begins at once.
        """
        if any(map(emergency.detect, texts)):
            self._urgent.set()

    def give_up(self) -> None:
        """The caller is gone: nobody needs the answer that is being worked out, or the next one."""
        self._gone = True

    def pardon(self) -> list[Event]:
        """The caller cut in, but no words could be made out. Without this both sides would wait for the other."""
        if self.session.state != "active":
            return []
        missed = self.played(0)
        self._speak(PARDON, "system")
        return missed + self._flush()

    def played(self, upto: int | None = None) -> list[Event]:
        """The channel reports how much of the last answer the caller heard, in characters. None means all of it.

        A time that was cut off is not an offer: it cannot be booked until it has been said again. The model is told
        where it was interrupted, so that it does not rely on words nobody heard.
        """
        pieces, self._playing = self._playing, None
        if pieces is None:
            return []
        total = sum(len(piece["text"]) for piece in pieces)
        if upto is None or upto >= total:
            self._heard(pieces)
            return []
        at, said = 0, ""
        for piece in pieces:
            end = at + len(piece["text"])
            if end > upto:
                said += "" if "ref" in piece else piece["text"][: max(0, upto - at)]
                break
            self._heard([piece])
            at, said = end, said + piece["raw"]
        self.session.history[-1]["text"] = f"{said.rstrip()} [interrupted here; the caller did not hear the rest]"
        self._emit("interrupted", heard=upto, of=total)
        return self._flush()

    def _heard(self, pieces: list[dict[str, Any]]) -> None:
        for piece in pieces:
            if ref := piece.get("ref"):
                fact = self.session.facts.facts[ref]
                fact.spoken_turn = self.session.turn if fact.spoken_turn is None else fact.spoken_turn

    def note(self, type_: str, **payload: Any) -> list[Event]:
        """Something the channel wants in the record, such as how long an answer took."""
        self._emit(type_, **payload)
        return self._flush()

    def elapsed_ms(self) -> int:
        return int((self.session.clock.now() - self.session.started).total_seconds() * 1000)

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
        system, held_back, tool = system_prompt(self.business, self.session), 0, None
        for _ in range(self.business.limits.max_model_steps):
            reply = self._ask(system, tool)
            if self._urgent.is_set() or self._gone:
                return  # the turn that is waiting is an emergency, or nobody is there any more
            if reply is None:
                self._emit("model_error")
                break
            if reply.calls:
                if self._use_tools(reply.calls, said, reply.raw):
                    return
                tool = reply.calls[-1].name
                continue
            done = self.session.done - ({"book", "move"} if self.session.called_off else set())
            problems = (
                facts.check(reply.text, self.session.facts, done=done, verified=self.session.verified)
                if reply.text.strip()
                else [facts.Violation("malformed_placeholder", "(nothing)")]
            )
            if not problems and self.unsayable:
                words = facts.plain(facts.segments(reply.text, self.session.facts))
                problems = [facts.Violation("unspeakable", word) for word in self.unsayable(words)]
            if not problems:
                self._asked_for_words = False
                self._speak(reply.text.strip(), "model")
                return
            self._emit("blocked", text=reply.text, reasons=[{"code": p.code, "detail": p.detail} for p in problems])
            held_back += 1
            if held_back > 1:
                break
            self.session.history.append({"role": "agent", "text": reply.text, "calls": []})
            self.session.history.append({"role": "notice", "text": facts.explain(problems)})
        self._fallback(said)

    def _ask(self, system: str, tool: str | None = None) -> Reply | None:
        """The model's next step, or None if it failed or an emergency came in while it was thinking."""
        if self._urgent.is_set() or self._gone:
            return None
        asked = self._model.submit(self.llm.reply, system, list(self.session.history), self.desk.specs)
        while not wait([asked], timeout=0.05).done:
            if self._urgent.is_set() or self._gone:
                return None
            if words := self.holding(tool):
                self._emit("hold", text=words)
        try:
            return asked.result()
        except ModelError as error:
            log.warning("model failed: %s", error)
        except Exception:  # whatever it is, a caller is waiting for an answer
            log.exception("model failed in a way nobody expected")
        return None

    def _use_tools(self, calls: list, said: str, raw: Any = None) -> bool:
        """Run the calls. True when code has taken over and the model's turn is finished."""
        self.session.history.append(
            {
                "role": "agent",
                "text": "",
                "calls": [{"id": c.id, "name": c.name, "args": c.args} for c in calls],
                "raw": raw,
            }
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

    def _fallback(self, said: str) -> None:
        if self.business.is_open(self.session.clock.now()):
            self._transfer(CANNOT_ANSWER_OPEN, "cannot_help")
        elif self._asked_for_words and len(said.split()) > 2 and self.desk.leave_words(said):
            self._speak(WORDS_KEPT, "system")
            self._close("ended")
        else:
            self._asked_for_words = True
            self._speak(CANNOT_ANSWER_CLOSED, "system")

    def _stop(self, when_open: str, when_closed: str) -> None:
        if self.business.is_open(self.session.clock.now()):
            self._transfer(when_open, "limit")
        else:
            self._speak(when_closed, "system")
            self._close("ended")

    def _transfer(self, words: str, reason: str) -> None:
        self.session.done.add("transfer")
        if self.session.channel == "web_chat":
            words = words.replace("stay on the line", "keep this chat open")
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
        self._speak(plan.chat if s.channel == "web_chat" else plan.script, "system", interruptible=False)
        self._emit("transfer", reason="emergency", to="on_call")
        self._close("transferred")

    # --- output ------------------------------------------------------------------------------------------------

    def _speak(self, text: str, source: str, interruptible: bool = True) -> None:
        pieces = facts.segments(text, self.session.facts)
        if self.session.confirms_playback:
            self._playing = pieces
        else:
            self._heard(pieces)
        self.session.history.append({"role": "agent", "text": text, "calls": []})
        shown = [{k: v for k, v in piece.items() if k != "raw"} for piece in pieces]
        self._emit("agent", segments=shown, source=source, interruptible=interruptible)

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
        if s.done.isdisjoint({"book", "move", "cancel", "message"}) and lines["transfer"]:
            lines["transfer"] += " No changes were made."
        happened = [name for name in lines if name in s.done and lines[name]]
        words = [lines[name] for name in happened] or ["No changes were made."]
        if s.verified:
            words.insert(0, "Caller verified.")
        elif s.failed_verifications:
            times = {1: "once", 2: "twice"}.get(s.failed_verifications, f"{s.failed_verifications} times")
            words.insert(0, f"Identity check failed {times}.")
        return (happened[0] if happened else "information"), " ".join(words)

    def _emit(self, type_: str, **payload: Any) -> None:
        s = self.session
        s.events += 1
        try:
            with write(self.conn):
                self.conn.execute(
                    "INSERT INTO events (call_id, seq, ms, type, payload) VALUES (?, ?, ?, ?, ?)",
                    (s.call_id, s.events, self.elapsed_ms(), type_, json.dumps(payload, ensure_ascii=False)),
                )
        except sqlite3.IntegrityError:  # the row of the call is gone
            s.state, self.removed = "ended", True
            raise CallRemoved(s.call_id) from None
        self._events.append({"type": type_, **payload})
        self.tell(self._events[-1])

    def _flush(self) -> list[Event]:
        events, self._events = self._events, []
        return events
