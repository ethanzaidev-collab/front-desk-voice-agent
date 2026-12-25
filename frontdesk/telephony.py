"""Real phone calls through Twilio ConversationRelay. Twilio does the hearing and speaking; we exchange text with it.

    a call comes in   POST /twilio/voice   we answer with TwiML that connects the call to our WebSocket
    the conversation  WS   /twilio/relay   setup, prompt, interrupt, dtmf in; text and end out
    afterwards        POST /twilio/after   hang up, or dial the office or the on-call technician

Written from Twilio's public documentation and tested against its documented messages. It has not been run against the
real service: a trial account cannot use ConversationRelay. The routes exist only when TWILIO_AUTH_TOKEN and
PUBLIC_URL are set, and every request must carry Twilio's signature.

The signature of the WebSocket covers only its address, so it is the same for every call: whoever sees it once could use
it again and claim any caller number. Each call therefore gets a ticket in the signed answer to its webhook. It works
once, for that call, and the caller's number is the one from the webhook.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qsl
from xml.sax.saxutils import quoteattr

from .config import Business
from .engine import Conversation, Event
from .facts import plain
from .identity import normalise_phone

log = logging.getLogger(__name__)
TICKET_SECONDS = 60  # from the webhook to the start of the conversation
SPEAKING_MS = 65  # per character, a slow estimate. Twilio does not document that "end" waits for the speech to finish
FASTEST_MS = 40  # per character: an answer cannot have been heard to the end sooner than this
UNAVAILABLE = (
    "Sorry, we cannot take your call right now. Please call again during office hours. If you are in danger, leave the "
    "building first, then call 911."
)


def signature(token: str, url: str, form: dict[str, str] | None = None) -> str:
    """Twilio's signature: the full address, followed by the sorted form fields, signed with the account's token."""
    text = url + "".join(name + value for name, value in sorted((form or {}).items()))
    return base64.b64encode(hmac.new(token.encode(), text.encode(), hashlib.sha1).digest()).decode()


class Line:
    """Checks who is asking, and writes the TwiML."""

    def __init__(self, business: Business, token: str, public_url: str) -> None:
        if not public_url.startswith("https://"):
            raise ValueError("PUBLIC_URL must start with https://")
        self.business, self.token = business, token
        self.http = public_url.rstrip("/")
        self.ws = "wss://" + self.http.removeprefix("https://")
        self.tickets: dict[str, tuple[str, str | None, float]] = {}  # ticket: call, caller number, valid until

    def signed(self, given: str | None, url: str, form: dict[str, str] | None = None) -> bool:
        return hmac.compare_digest(signature(self.token, url, form).encode(), (given or "").encode())

    def form(self, body: bytes, given: str | None, path: str) -> dict[str, str] | None:
        """The fields of a webhook request, or None if it does not come from Twilio."""
        try:
            fields = dict(parse_qsl(body.decode(), keep_blank_values=True, max_num_fields=100))
        except ValueError:
            return None
        return fields if self.signed(given, self.http + path, fields) else None

    def answer(self, form: dict[str, str]) -> str:
        """Connects the call. There is no welcomeGreeting: the greeting is the first thing the conversation says."""
        now = time.monotonic()
        self.tickets = {ticket: kept for ticket, kept in self.tickets.items() if kept[2] > now}
        ticket = secrets.token_urlsafe(24)
        self.tickets[ticket] = (form.get("CallSid", ""), normalise_phone(form.get("From")), now + TICKET_SECONDS)
        names = [a.name for a in self.business.areas.values()] + list(self.business.streets)
        relay = {
            "url": f"{self.ws}/twilio/relay",
            "language": "en-US",
            "interruptible": "speech",
            "ignoreBackchannel": "true",
            "dtmfDetection": "true",
            "hints": ",".join(names),
        }
        attributes = " ".join(f"{name}={quoteattr(value)}" for name, value in relay.items())
        action = quoteattr(f"{self.http}/twilio/after")
        parameter = f'<Parameter name="ticket" value={quoteattr(ticket)} />'
        return _twiml(
            f"<Connect action={action}><ConversationRelay {attributes}>{parameter}</ConversationRelay></Connect>"
        )

    def admit(self, setup: dict[str, Any]) -> str | None:
        """The caller's number, if the first message of a WebSocket belongs to a call we have just connected."""
        given = setup.get("customParameters")
        ticket = given.get("ticket") if isinstance(given, dict) else None
        kept = self.tickets.pop(ticket, None) if isinstance(ticket, str) else None
        if kept is None or kept[0] != setup.get("callSid") or time.monotonic() > kept[2]:
            raise PermissionError("no such call")
        return kept[1]

    def after(self, form: dict[str, str], is_open: bool) -> str:
        """What happens to the call once the conversation is over."""
        try:
            handoff = json.loads(form.get("HandoffData") or "{}")
            to = handoff.get("to") if isinstance(handoff, dict) else None
        except ValueError:
            to = None
        if form.get("SessionStatus") == "failed":  # our server could not be reached
            if not is_open:
                return _twiml(f"<Say>{UNAVAILABLE}</Say><Hangup />")
            to = "office"
        # Only these two numbers can ever be dialled. Neither comes from the request.
        number = {"office": self.business.office_number, "on_call": self.business.on_call_number}.get(str(to))
        return _twiml(f"<Dial>{number}</Dial>" if number else "<Hangup />")


def _twiml(inner: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{inner}</Response>'


def speakable(text: str) -> str:
    """Twilio reads tags in the text as instructions to the voice, so nothing that looks like one may pass."""
    return re.sub(r"[<>]", " ", text).replace("&", " and ")


def heard_upto(text: str, utterance: str) -> int:
    """How many characters of our answer are covered by what Twilio says was spoken.

    Its text can differ in spacing and punctuation, so words are compared, and only up to the first one that differs.
    """
    spoken = re.findall(r"[^\W_]+", utterance.lower())
    at = 0
    for index, match in enumerate(re.finditer(r"[^\W_]+", text)):
        if index >= len(spoken) or match[0].lower() != spoken[index]:
            break
        at = match.end()
    return at


class RelayCall:
    """One phone conversation. `open_call(setup)` gives the conversation, or refuses, once Twilio says which call it is."""

    def __init__(
        self,
        open_call: Callable[[dict[str, Any]], Conversation],
        send: Callable[[dict[str, Any]], Awaitable[None]],
        clock: Callable[[], float] = time.monotonic,
        pause: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.open_call, self.send, self.clock, self.pause = open_call, send, clock, pause
        self.conversation: Conversation | None = None
        self.said, self.said_at = "", 0.0
        self.interrupted: str | None = None

    def arrived(self, message: dict[str, Any]) -> None:
        """Called at once, also while an earlier message is still being answered: an emergency does not queue."""
        words = message.get("voicePrompt") if message.get("type") == "prompt" and message.get("last", True) else None
        if self.conversation and isinstance(words, str):
            self.conversation.overheard(words)

    async def message(self, message: dict[str, Any], arrived: float) -> bool:
        """Handle one message from Twilio, and when it arrived. False when the conversation is over."""
        kind = message.get("type")
        if kind == "setup" and self.conversation is None:
            self.conversation = self.open_call(message)
            self.conversation.session.confirms_playback = True
            return await self._run(self.conversation.start)
        if self.conversation is None:
            return True
        if kind == "interrupt":
            self.interrupted = str(message.get("utteranceUntilInterrupt") or "")
        elif kind == "prompt" and message.get("last", True):
            words = message.get("voicePrompt")
            if isinstance(words, str) and words.strip():
                return await self._turn(words, arrived)
        elif kind == "dtmf" and message.get("digit") == "0":
            return await self._turn("I want to speak to a real person.", arrived)
        elif kind == "error":
            log.warning("Twilio reported: %s", str(message.get("description"))[:300])
        return True

    async def _turn(self, words: str, arrived: float) -> bool:
        """What was cut off has to be known first: it was not offered."""
        since = (arrived - self.said_at) * 1000
        upto = None
        if self.interrupted is not None:
            upto = heard_upto(self.said, self.interrupted)
        elif since < len(self.said) * FASTEST_MS:
            # They answered before the end can have been spoken, perhaps while we were still thinking. Twilio reports
            # no interruption then, because nothing was playing yet.
            upto = int(max(0.0, since) / SPEAKING_MS)
        self.interrupted = None
        await asyncio.to_thread(self.conversation.played, upto)
        return await self._run(self.conversation.turn, words)

    async def _run(self, step: Callable[..., list[Event]], *args: Any) -> bool:
        events = await asyncio.to_thread(step, *args)
        handoff: dict[str, Any] | None = None
        for event in events:
            if event["type"] == "agent":
                self.said = plain(event["segments"])
                text = {"type": "text", "token": speakable(self.said), "last": True}
                await self.send({**text, "interruptible": event["interruptible"]})
                self.said_at = self.clock()
            elif event["type"] == "transfer":
                handoff = {"to": event["to"], "reason": event["reason"]}
        if self.conversation.session.state == "active":
            return True
        await self.pause(len(self.said) * SPEAKING_MS / 1000 + 1)
        await self.send({"type": "end", "handoffData": json.dumps(handoff or {"to": None})})
        return False
