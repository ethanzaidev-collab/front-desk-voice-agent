"""The business the front desk works for, read from one TOML file and checked on load."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, time
from functools import cached_property
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "business.toml"
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CELL_MINUTES = 15  # a technician's day is divided into cells of this length


class ConfigError(ValueError):
    """The business file is wrong. Better to stop at start-up than to misquote a price on a call."""


@dataclass(frozen=True)
class Area:
    id: str
    name: str
    zip: str
    also: tuple[str, ...] = ()  # what speech recognition makes of the name


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    description: str
    skill: str
    minutes: int
    price_cents: int
    starting_price: bool


@dataclass(frozen=True)
class Fee:
    id: str
    name: str
    description: str
    price_cents: int


@dataclass(frozen=True)
class Technician:
    id: str
    name: str
    skills: frozenset[str]
    days: frozenset[str]
    opens: time
    closes: time


@dataclass(frozen=True)
class Emergency:
    id: str
    label: str
    script: str  # for calls, which are then put through
    chat: str  # for the web chat, which cannot be


@dataclass(frozen=True)
class Booking:
    slot_step_minutes: int
    min_lead_minutes: int
    max_days_ahead: int
    offer_count: int
    offer_gap_minutes: int
    offer_ttl_minutes: int
    travel_same_area_minutes: int
    travel_other_area_minutes: int
    after_hours_booking: bool
    closed_dates: frozenset[date]


@dataclass(frozen=True)
class Limits:
    max_turns: int
    max_minutes: int
    max_message_chars: int
    max_failed_verifications: int
    max_unclear_addresses: int
    max_failed_checks_per_day: int
    max_visits_per_number: int
    max_messages: int
    max_open_chats: int
    max_open_voice_calls: int
    max_open_phone_calls: int
    max_model_steps: int
    retention_days: int


@dataclass(frozen=True)
class Business:
    name: str
    spoken_name: str
    timezone: str
    office_number: str
    on_call_number: str
    hours: dict[str, tuple[time, time]]
    booking: Booking
    limits: Limits
    areas: dict[str, Area]
    services: dict[str, Service]
    fees: dict[str, Fee]
    technicians: dict[str, Technician]
    emergencies: dict[str, Emergency]
    demo_open_at: datetime
    demo_closed_at: datetime
    streets: tuple[str, ...]
    pronunciations: dict[str, str]
    keep_audio: bool

    @cached_property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def office_hours(self, day: date) -> tuple[time, time] | None:
        """Opening and closing time on a date, or None when closed."""
        if day in self.booking.closed_dates:
            return None
        return self.hours.get(WEEKDAYS[day.weekday()])

    def is_open(self, at: datetime) -> bool:
        local = at.astimezone(self.tz)
        hours = self.office_hours(local.date())
        return hours is not None and hours[0] <= local.time() < hours[1]


def _hours(value: Any, where: str) -> tuple[time, time]:
    try:
        opens, closes = (time.fromisoformat(v) for v in value)
    except (TypeError, ValueError) as error:
        raise ConfigError(f"{where}: expected two times such as ['08:00', '17:00']") from error
    if opens >= closes:
        raise ConfigError(f"{where}: opening time must be before closing time")
    return opens, closes


def _index(items: list, where: str) -> dict:
    found = {item.id: item for item in items}
    if len(found) != len(items):
        raise ConfigError(f"{where}: ids must be unique")
    if not found:
        raise ConfigError(f"{where}: at least one is needed")
    return found


def load_business(path: Path | str = DEFAULT_CONFIG) -> Business:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    try:
        business = _build(raw)
    except (KeyError, TypeError) as error:
        raise ConfigError(f"{path}: missing or wrong setting: {error}") from error
    _check(business)
    return business


def _build(raw: dict[str, Any]) -> Business:
    company, booking = raw["company"], dict(raw["booking"])
    booking["closed_dates"] = frozenset(date.fromisoformat(d) for d in booking.get("closed_dates", []))
    tz = ZoneInfo(company["timezone"])
    technicians = []
    for t in raw["technicians"]:
        opens, closes = _hours(t["hours"], f"technician {t['id']}")
        technicians.append(Technician(t["id"], t["name"], frozenset(t["skills"]), frozenset(t["days"]), opens, closes))
    return Business(
        name=company["name"],
        spoken_name=company["spoken_name"],
        timezone=company["timezone"],
        office_number=company["office_number"],
        on_call_number=company["on_call_number"],
        hours={day: _hours(value, f"hours.{day}") for day, value in raw["hours"].items()},
        booking=Booking(**booking),
        limits=Limits(**raw["limits"]),
        areas=_index([Area(**{**a, "also": tuple(a.get("also", ()))}) for a in raw["areas"]], "areas"),
        services=_index(
            [
                Service(
                    s["id"], s["name"], s["description"], s["skill"], s["minutes"], s["price_cents"], bool(s["from"])
                )
                for s in raw["services"]
            ],
            "services",
        ),
        fees=_index([Fee(**f) for f in raw["fees"]], "fees"),
        technicians=_index(technicians, "technicians"),
        emergencies={k: Emergency(k, v["label"], v["script"], v["chat"]) for k, v in raw["emergency"].items()},
        demo_open_at=datetime.fromisoformat(raw["demo"]["open_at"]).replace(tzinfo=tz),
        demo_closed_at=datetime.fromisoformat(raw["demo"]["closed_at"]).replace(tzinfo=tz),
        streets=tuple(raw["address"]["streets"]),
        pronunciations=dict(raw.get("pronunciations", {})),
        keep_audio=bool(raw["records"]["keep_audio"]),
    )


def _check(business: Business) -> None:
    unknown = (set(business.hours) | {d for t in business.technicians.values() for d in t.days}) - set(WEEKDAYS)
    if unknown:
        raise ConfigError(f"unknown weekday: {sorted(unknown)}")
    if business.booking.slot_step_minutes % CELL_MINUTES:
        raise ConfigError(f"slot_step_minutes must be a multiple of {CELL_MINUTES}")
    skills = {skill for t in business.technicians.values() for skill in t.skills}
    for service in business.services.values():
        if service.minutes <= 0 or service.minutes % CELL_MINUTES:
            raise ConfigError(f"service {service.id}: minutes must be a multiple of {CELL_MINUTES}")
        if service.skill not in skills:
            raise ConfigError(f"service {service.id}: no technician has the skill {service.skill!r}")
    for priced in (*business.services.values(), *business.fees.values()):
        if not isinstance(priced.price_cents, int) or priced.price_cents <= 0:
            raise ConfigError(f"{priced.id}: price_cents must be a positive whole number")
    if set(business.services) & set(business.fees):
        raise ConfigError("a service and a fee share an id")
    missing = {"gas", "carbon_monoxide", "fire", "flood"} - set(business.emergencies)
    if missing:
        raise ConfigError(f"emergency scripts missing: {sorted(missing)}")
    for plan in business.emergencies.values():
        if business.on_call_number[-10:] not in re.sub(r"\D", "", plan.chat):
            raise ConfigError(f"emergency.{plan.id}: the chat text has to give the on-call number")
