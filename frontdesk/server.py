"""The web server: one WebSocket per conversation, and a few read-only views for the office screen.

    python -m frontdesk            # http://127.0.0.1:8240

It listens on this machine only and has no sign-in. The office screen shows customer names, so put it behind your own
authentication before anybody else can reach it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles

from . import seed
from .config import ROOT, WEEKDAYS, Business, load_business
from .db import connect
from .engine import Conversation
from .llm import LLM, get_llm
from .scenes import SCENES, SlipOnce
from .session import Session
from .times import DemoClock, day_bounds, say_money, to_local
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


def create_app(db_path: Path | str | None = None, business: Business | None = None, llm: LLM | None = None) -> FastAPI:
    business = business or load_business(os.environ.get("BUSINESS_CONFIG") or ROOT / "config" / "business.toml")
    path = Path(db_path or os.environ.get("DATABASE_PATH") or ROOT / "data" / "frontdesk.db")
    llm = llm or get_llm()
    if not path.exists():
        seed.create(path, business).close()

    app = FastAPI(title="Front desk", docs_url=None, redoc_url=None, openapi_url=None)
    hosts = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[h.strip() for h in hosts if h.strip()])
    state = {"generation": 0}  # goes up on a reset, so that open conversations stop using old records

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
            "today": business.demo_open_at.date().isoformat(),
            "now": business.demo_open_at.hour * 60 + business.demo_open_at.minute,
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
                }
                for s in SCENES.values()
            ],
        }

    @app.get("/api/board")
    def get_board(day: date) -> dict[str, Any]:
        return query(lambda conn: board(conn, business, day))

    @app.get("/api/inbox")
    def get_inbox() -> dict[str, Any]:
        return query(lambda conn: inbox(conn, business))

    @app.post("/api/demo/reset")
    def reset(request: Request) -> dict[str, str]:
        if not same_origin(request.headers):
            raise HTTPException(403, "wrong origin")
        state["generation"] += 1
        query(lambda conn: seed.rebuild(conn, business))
        return {"status": "reset"}

    @app.websocket("/ws/conversation")
    async def conversation(socket: WebSocket) -> None:
        if not same_origin(socket.headers):
            await socket.close(code=1008)
            return
        await socket.accept()
        conn = talk = None
        generation = state["generation"]
        try:
            while True:
                message = _message(await socket.receive_text())
                if message is None:
                    await socket.send_json({"type": "error", "text": "That message could not be read."})
                    continue
                if generation != state["generation"]:
                    await socket.send_json({"type": "error", "text": "The demo was reset. Start a new call."})
                    break
                if message["type"] == "start" and talk is None:
                    scene = SCENES.get(str(message.get("scene")))
                    if scene is None:
                        await socket.send_json({"type": "error", "text": "There is no such call."})
                        continue
                    conn = connect(path)
                    clock = DemoClock(business.demo_closed_at if scene.after_hours else business.demo_open_at)
                    session = Session(scene.channel, clock, scene.number)
                    talk = Conversation(business, conn, session, SlipOnce(llm) if scene.slips else llm)
                    events = await asyncio.to_thread(talk.start)
                    await socket.send_json({"type": "started", "call": session.call_id})
                elif message["type"] == "say" and talk is not None:
                    events = await asyncio.to_thread(talk.turn, str(message.get("text", "")))
                else:
                    await socket.send_json({"type": "error", "text": "Start a call first."})
                    continue
                await socket.send_json({"type": "events", "events": events})
        except WebSocketDisconnect:
            pass
        finally:
            # Not in a thread: this also runs when the task is cancelled, and the connection must stay open for it.
            if talk is not None and generation == state["generation"]:
                talk.hang_up()
            if conn is not None:
                conn.close()

    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    else:
        log.warning("web/dist is missing: run `npm ci && npm run build` in web/")
    return app


def _message(raw: str) -> dict[str, Any] | None:
    if len(raw) > 20_000:
        return None
    try:
        message = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return message if isinstance(message, dict) and isinstance(message.get("type"), str) else None
