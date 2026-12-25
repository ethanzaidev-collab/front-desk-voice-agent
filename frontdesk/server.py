"""The web server: one WebSocket per conversation, and a few read-only views for the office screen.

    python -m frontdesk            # http://127.0.0.1:8240

It listens on this machine only and has no sign-in. The office screen shows customer names, so put it behind your own
authentication before anybody else can reach it.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import time
import wave
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import date
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import records, seed
from .config import ROOT, WEEKDAYS, Business, ConfigError, load_business
from .db import connect
from .engine import CallRemoved, Conversation
from .llm import LLM, get_llm
from .scenes import SCENES, SlipOnce
from .session import Session
from .telephony import TICKET_SECONDS, Line, RelayCall
from .times import DemoClock, SystemClock, day_bounds, say_money, to_local, to_minutes
from .tools import hours_text

log = logging.getLogger(__name__)
WEB = ROOT / "web" / "dist"
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def same_origin(headers) -> bool:
    """True when a browser request comes from our own page. Requests without an Origin are not from a page."""
    origin = headers.get("origin")
    return origin is None or urlsplit(origin).netloc == headers.get("host")


def minute_of_day(minutes: int, business: Business) -> int:
    local = to_local(minutes, business.tz)
    return local.hour * 60 + local.minute


def board(conn, business: Business, day: date) -> dict[str, Any]:
    """One day as the dispatcher sees it."""
    start, end = day_bounds(day, business.tz)
    visits: dict[str, list[dict[str, Any]]] = {t: [] for t in business.technicians}
    for row in conn.execute(
        "SELECT a.*, c.name FROM appointments a JOIN customers c ON c.id = a.customer_id"
        " WHERE a.status != 'cancelled' AND a.start_min >= ? AND a.start_min < ? ORDER BY a.start_min",
        (start, end),
    ):
        first, *rest = row["name"].split()
        visits.setdefault(row["technician_id"], []).append(
            {
                "id": row["id"],
                "start": minute_of_day(row["start_min"], business),
                "minutes": row["end_min"] - row["start_min"],
                "service": business.services[row["service_id"]].name,
                "skill": business.services[row["service_id"]].skill,
                "area": business.areas[row["area_id"]].name,
                "customer": f"{first} {rest[-1][0]}." if rest else first,
                "call": row["call_id"],
            }
        )
    off = {
        row["technician_id"]: row["reason"]
        for row in conn.execute("SELECT * FROM time_off WHERE start_min < ? AND end_min > ?", (end, start))
    }
    weekday, office = WEEKDAYS[day.weekday()], business.office_hours(day)
    return {
        "date": day.isoformat(),
        "open": office is not None,
        "technicians": [
            {
                "id": t.id,
                "name": t.name,
                "skills": sorted(t.skills),
                "from": t.opens.hour * 60 + t.opens.minute,
                "to": t.closes.hour * 60 + t.closes.minute,
                "away": off.get(t.id) or (None if office and weekday in t.days else "Not working"),
                "visits": visits.get(t.id, []),
            }
            for t in business.technicians.values()
        ],
    }


def inbox(conn, business: Business) -> dict[str, Any]:
    """What the calls left for the people in the office, newest first."""
    tickets = conn.execute("SELECT * FROM tickets ORDER BY id DESC LIMIT 10").fetchall()
    messages = conn.execute("SELECT * FROM messages ORDER BY id DESC LIMIT 10").fetchall()
    return {
        "tickets": [
            {"id": t["id"], "label": t["label"], "details": t["details"], "phone": t["phone"], "call": t["call_id"]}
            for t in tickets
        ],
        "messages": [
            {"id": m["id"], "name": m["name"], "body": m["body"], "phone": m["phone"], "warning": m["warning"]}
            for m in messages
        ],
    }


def unsayable(business: Business, missing: Callable[[str], list[str]]) -> list[str]:
    """Words of the business file that code has to say. Better to stop at the start than in the middle of a gas leak."""
    texts = [business.spoken_name, hours_text(business), *(e.script for e in business.emergencies.values())]
    texts += [*business.streets, *(x.name for x in (*business.areas.values(), *business.services.values()))]
    return sorted({word for text in texts for word in missing(text)})


def load_voice(business: Business):
    """The local speech models, or None when they are not installed or VOICE=off."""
    libraries = ("numpy", "onnxruntime", "sherpa_onnx")  # looked for first: the text demo runs without them
    if os.environ.get("VOICE", "").lower() == "off" or not all(map(find_spec, libraries)):
        return None
    from .voice import local

    if not local.available():
        return None
    ears, mouth = local.LocalEars(), local.LocalMouth(business)
    if unknown := unsayable(business, mouth.missing):
        raise ConfigError(
            f"the voice cannot say {', '.join(unknown)}. Add them to [pronunciations] in the business file"
        )
    ears.warm_up()
    mouth.warm_up()
    return ears, mouth


def create_app(
    db_path: Path | str | None = None,
    business: Business | None = None,
    llm: LLM | None = None,
    voice: tuple[Any, Any] | None = None,
    recordings: Path | str | None = None,
    line: Line | None = None,
) -> FastAPI:
    business = business or load_business(os.environ.get("BUSINESS_CONFIG") or ROOT / "config" / "business.toml")
    path = Path(db_path or os.environ.get("DATABASE_PATH") or ROOT / "data" / "frontdesk.db")
    llm = llm or get_llm()
    recordings = Path(recordings or os.environ.get("RECORDINGS_PATH") or path.parent / "recordings")
    if not path.exists():
        seed.create(path, business).close()
    conn = connect(path)
    records.purge(conn, recordings, business, to_minutes(SystemClock().now()))
    conn.close()

    app = FastAPI(title="Front desk", docs_url=None, redoc_url=None, openapi_url=None)
    hosts = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[h.strip() for h in hosts if h.strip()])
    # The generation goes up on a reset, so that open conversations stop using old records.
    state = {"generation": 0}
    limits = business.limits
    seats = {"chat": limits.max_open_chats, "voice": limits.max_open_voice_calls, "phone": limits.max_open_phone_calls}
    taken: Counter[str] = Counter()

    def full(kind: str) -> bool:
        return taken[kind] >= seats[kind]

    @contextmanager
    def seat(kind: str) -> Iterator[bool]:
        """A place for one more conversation, if there is one. Everything runs on one event loop, so counting is safe."""
        free = not full(kind)
        taken[kind] += free
        try:
            yield free
        finally:
            taken[kind] -= free

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    def query(read) -> Any:
        conn = connect(path)
        try:
            return read(conn)
        finally:
            conn.close()

    @app.get("/api/desk")
    def desk() -> dict[str, Any]:
        def price(item) -> dict[str, Any]:
            return {
                "id": item.id,
                "name": item.name,
                "price": say_money(item.price_cents),
                "from": getattr(item, "starting_price", False),
            }

        return {
            "company": business.name,
            "model": llm.name,
            "voice": voice is not None,
            "today": business.demo_open_at.date().isoformat(),
            "now": business.demo_open_at.hour * 60 + business.demo_open_at.minute,
            "late": business.demo_closed_at.hour * 60 + business.demo_closed_at.minute,
            "from": min(opens.hour for opens, _ in business.hours.values()) * 60,
            "to": max(closes.hour + bool(closes.minute) for _, closes in business.hours.values()) * 60,
            "open_days": sorted(business.hours),
            "hours": hours_text(business),
            "closed": sorted(d.isoformat() for d in business.booking.closed_dates),
            "prices": [price(i) for i in (*business.services.values(), *business.fees.values())],
            "scenes": [
                {
                    "id": s.id,
                    "title": s.title,
                    "caller": s.caller,
                    "number": s.number,
                    "channel": s.channel,
                    "lines": s.lines,
                    "after_hours": s.after_hours,
                    "slips": s.slips,
                    "hard": s.hard,
                    "cuts_in": s.cuts_in,
                }
                for s in SCENES.values()
            ],
        }

    @app.get("/api/board")
    def get_board(day: date) -> dict[str, Any]:
        if abs((day - business.demo_open_at.date()).days) > 3 * 366:
            raise HTTPException(422, "that day is too far away")
        return query(lambda conn: board(conn, business, day))

    @app.get("/api/inbox")
    def get_inbox() -> dict[str, Any]:
        return query(lambda conn: inbox(conn, business))

    @app.get("/api/calls")
    def calls() -> list[dict[str, Any]]:
        return query(lambda conn: records.recent(conn, recordings))

    @app.get("/api/calls/{call_id}")
    def call_record(call_id: str) -> dict[str, Any]:
        found = query(lambda conn: records.one(conn, recordings, call_id)) if call_id.isalnum() else None
        if found is None:
            raise HTTPException(404)
        return found

    @app.get("/api/calls/{call_id}/sound.wav")
    def call_sound(call_id: str) -> FileResponse:
        sound = recordings / f"{call_id}.wav"
        if not call_id.isalnum() or not sound.is_file():
            raise HTTPException(404)
        return FileResponse(sound, media_type="audio/wav")

    @app.post("/api/demo/reset")
    def reset(request: Request) -> dict[str, str]:
        if not same_origin(request.headers):
            raise HTTPException(403, "wrong origin")
        state["generation"] += 1
        query(lambda conn: seed.rebuild(conn, business))
        for sound in recordings.glob("*.wav") if recordings.is_dir() else ():
            sound.unlink(missing_ok=True)
        return {"status": "reset"}

    def open_call(scene, sound: bool) -> Conversation:
        clock = DemoClock(business.demo_closed_at if scene.after_hours else business.demo_open_at)
        session = Session(scene.channel, clock, scene.number)
        model = SlipOnce(llm) if scene.slips else llm
        unsayable = voice[1].missing if sound else None
        return Conversation(business, connect(path), session, model, unsayable, recorded=sound and business.keep_audio)

    @app.websocket("/ws/conversation")
    async def conversation(socket: WebSocket) -> None:
        """A conversation in writing."""
        with seat("chat") as free:
            if not free or not same_origin(socket.headers):
                await socket.close(code=1013 if not free else 1008)
                return
            await written(socket)

    async def written(socket: WebSocket) -> None:
        await socket.accept()
        talk, generation = None, state["generation"]
        try:
            while True:
                message = _message(await asyncio.wait_for(socket.receive_text(), limits.max_minutes * 60))
                if message is None:
                    await socket.send_json({"type": "error", "text": "That message could not be read."})
                elif generation != state["generation"]:
                    await socket.send_json({"type": "error", "text": "The demo was reset. Start a new call."})
                    break
                elif message["type"] == "start" and talk is None:
                    scene = SCENES.get(str(message.get("scene")))
                    if scene is None:
                        await socket.send_json({"type": "error", "text": "There is no such call."})
                        continue
                    talk = open_call(scene, sound=False)
                    events = await asyncio.to_thread(talk.start)
                    await socket.send_json({"type": "started", "call": talk.session.call_id})
                    await socket.send_json({"type": "events", "events": events})
                elif message["type"] == "say" and talk is not None:
                    events = await asyncio.to_thread(talk.turn, str(message.get("text", "")))
                    await socket.send_json({"type": "events", "events": events})
                else:
                    await socket.send_json({"type": "error", "text": "Start a call first."})
        except CallRemoved:
            await socket.close(code=1000)
        except (WebSocketDisconnect, TimeoutError):
            pass
        finally:
            # Not in a thread: this also runs when the task is cancelled, and the connection must stay open for it.
            if talk is not None:
                with suppress(CallRemoved):
                    if generation == state["generation"]:
                        talk.hang_up()
                talk.conn.close()

    @app.websocket("/ws/voice")
    async def spoken(socket: WebSocket, scene: str = "") -> None:
        """A conversation out loud. See voice/call.py for the messages."""
        if voice is None or scene not in SCENES or not same_origin(socket.headers):
            await socket.close(code=1008)
            return
        with seat("voice") as free:
            if not free:
                await socket.close(code=1013)
                return
            await aloud(socket, scene)

    async def aloud(socket: WebSocket, scene: str) -> None:
        from .voice.call import TooFast, VoiceCall
        from .voice.recording import Recording

        await socket.accept()
        generation, talk = state["generation"], open_call(SCENES[scene], sound=True)
        keep = Recording(recordings, talk.session.call_id) if business.keep_audio else None
        call = VoiceCall(talk, *voice, socket.send_json, socket.send_bytes, keep, said_ahead())
        try:
            await socket.send_json({"type": "started", "call": talk.session.call_id})
            await call.start()
            while generation == state["generation"]:
                packet = await asyncio.wait_for(socket.receive(), 30)  # the page sends sound all the time
                if talk.elapsed_ms() > (limits.max_minutes + 1) * 60_000:
                    break
                if packet["type"] == "websocket.disconnect":
                    break
                if packet.get("bytes") is not None:
                    await call.audio(packet["bytes"])
                elif message := _message(packet.get("text") or ""):
                    if message["type"] == "say":
                        await call.typed(str(message.get("text", "")))
                    else:
                        await call.message(message)
        except (CallRemoved, TooFast):
            await socket.close(code=1008)
        except (WebSocketDisconnect, RuntimeError, TimeoutError):  # the browser went away while we were sending
            pass
        finally:
            await call.close(record=generation == state["generation"])
            talk.conn.close()

    if line:
        _phone_routes(app, line, business, lambda s: Conversation(business, connect(path), s, llm), seat, full)

    @lru_cache(maxsize=1)
    def said_ahead() -> dict[str, Any]:
        """The words that bridge a silence. They have to be there at once, so they are spoken in advance."""
        from .voice.call import HOLDING

        return {words: voice[1].say(words) for words in HOLDING}

    if voice:
        said_ahead()

    @lru_cache(maxsize=64)
    def caller_line(scene: str, number: int) -> bytes:
        audio = voice[1].say(SCENES[scene].lines[number], SCENES[scene].voice)
        out = io.BytesIO()
        with wave.open(out, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(24_000)
            file.writeframes((audio.clip(-1, 1) * 32767).astype("<i2").tobytes())
        return out.getvalue()

    @app.get("/api/voice/{scene}/{number}.wav")
    def spoken_line(scene: str, number: int) -> Response:
        """A line of a demo caller, spoken by a synthetic voice."""
        if voice is None or scene not in SCENES or not 0 <= number < len(SCENES[scene].lines):
            raise HTTPException(404)
        return Response(caller_line(scene, number), media_type="audio/wav")

    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    else:
        log.warning("web/dist is missing: run `npm ci && npm run build` in web/")
    return app


def _phone_routes(app: FastAPI, line: Line, business: Business, open_call, seat, full) -> None:
    """What Twilio calls. Everything without its signature is turned away."""

    def is_open() -> bool:
        return business.is_open(SystemClock().now())

    @app.post("/twilio/voice")
    async def answer(request: Request) -> Response:
        form = line.form(await _body(request), request.headers.get("x-twilio-signature"), "/twilio/voice")
        if form is None:
            raise HTTPException(403)
        # With every place taken, the caller gets what they get when we are down: the office, or a recorded sentence.
        answer = line.after({"SessionStatus": "failed"}, is_open()) if full("phone") else line.answer(form)
        return Response(answer, media_type="text/xml")

    @app.post("/twilio/after")
    async def after(request: Request) -> Response:
        form = line.form(await _body(request), request.headers.get("x-twilio-signature"), "/twilio/after")
        if form is None:
            raise HTTPException(403)
        return Response(line.after(form, is_open()), media_type="text/xml")

    @app.websocket("/twilio/relay")
    async def relay(socket: WebSocket) -> None:
        if not line.signed(socket.headers.get("x-twilio-signature"), f"{line.ws}/twilio/relay"):
            await socket.close(code=1008)
            return
        with seat("phone") as free:
            if not free:
                await socket.close(code=1013)
                return
            await talk(socket)

    async def talk(socket: WebSocket) -> None:
        await socket.accept()
        started = time.monotonic()
        ends = started + TICKET_SECONDS  # somebody who connects and says nothing does not keep a place
        inbox: asyncio.Queue[tuple[float, dict[str, Any]] | None] = asyncio.Queue(maxsize=200)

        async def read() -> None:
            """Messages are stamped as they arrive, also while an answer is being worked out."""
            try:
                while True:
                    if message := _message(await socket.receive_text()):
                        call.arrived(message)
                        await inbox.put((time.monotonic(), message))
            except (WebSocketDisconnect, RuntimeError):
                await inbox.put(None)

        def begin(setup: dict[str, Any]) -> Conversation:
            return open_call(Session("phone", SystemClock(), line.admit(setup)))

        call = RelayCall(begin, socket.send_json)
        reader = asyncio.create_task(read())
        try:
            while item := await asyncio.wait_for(inbox.get(), max(0.0, ends - time.monotonic())):
                arrived, message = item
                if not await call.message(message, arrived):
                    break
                if call.conversation is not None:
                    ends = started + (business.limits.max_minutes + 1) * 60
        except PermissionError:
            log.warning("a phone conversation without a valid ticket was refused")
            await socket.close(code=1008)
        except TimeoutError:
            with suppress(WebSocketDisconnect, RuntimeError):
                await socket.send_json({"type": "end"})
        except (CallRemoved, WebSocketDisconnect, RuntimeError):  # deleted, or hung up while we were sending
            pass
        finally:
            reader.cancel()
            if call.conversation is not None:
                with suppress(CallRemoved):
                    call.conversation.hang_up()
                call.conversation.conn.close()


async def _body(request: Request) -> bytes:
    """At most 64 KB; Twilio sends far less."""
    body = b""
    async for part in request.stream():
        body += part
        if len(body) > 65_536:
            raise HTTPException(413)
    return body


def _message(raw: str) -> dict[str, Any] | None:
    if len(raw) > 20_000:
        return None
    try:
        message = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return message if isinstance(message, dict) and isinstance(message.get("type"), str) else None
