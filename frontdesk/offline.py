"""A stand-in for the model, so the demo and the tests run without any key.

This is not a language model. It is a small set of rules that reads the same prompt and history a real model gets and
answers with the same tool calls and placeholders. It keeps no state of its own: everything is worked out again from
the history each time. It knows the situations of the demo and little else, and says so when it is lost.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

from .config import load_business
from .llm import Call, Reply

ASK = {
    "service": "What do you need help with? For example a leak, a blocked drain, the heating or hot water.",
    "area": "Which area are you in?",
    "confirm_area": "Did I get the area right?",
    "choice": "Which one suits you?",
    "other_time": "Which day would suit you better?",
    "name": "Can I have your full name, please?",
    "address": "And what is the street address?",
    "confirm_address": "Is that right?",
    "phone": "What is the best phone number for you?",
    "reference": "And what is your booking reference?",
    "new_time": "When would you like us to come instead?",
    "confirm_cancel": "Shall I cancel that visit?",
    "message": "What would you like me to pass on?",
    "more": "Is there anything else I can help with?",
}
LOST = "Sorry, I didn't follow that. I can book, move or cancel a visit, give you a price, or take a message."

SERVICES = [
    ("drain_clearing", r"drain|block(ed|age)|clog|backs? up|won't go down"),
    ("water_heater", r"hot water|water heater"),
    (
        "heating_tuneup",
        r"tune.?up|yearly|annual|service (my|the|our) (furnace|boiler|heating)|(furnace|boiler) service",
    ),
    ("heating_repair", r"heat(ing)?\b|furnace|boiler|radiator|thermostat"),
    ("fixture_install", r"install|fit (a|my|the)|replace (a|my|the)"),
    ("leak_repair", r"leak|drip|tap|faucet|toilet|pipe|sink|shower"),
]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
YES = r"\b(yes|yeah|yep|yup|sure|ok|okay|please do|go ahead|that one|that's (right|it|the one)|correct|perfect|great|fine)\b"
NO = r"\b(no|nope|neither|none|not? (that|those|really)|doesn't (work|suit)|don't)\b"


@dataclass
class Memo:
    """What the conversation so far amounts to."""

    intent: str | None = None
    asked: str | None = None
    service: str | None = None
    area: str | None = None
    maybe_area: str | None = None  # the caller is asked whether they mean this one
    date: str | None = None
    part: str | None = None
    name: str | None = None
    address: str | None = None
    read_back: str | None = None  # the reference of an address the caller is asked about
    phone: str | None = None
    reference: str | None = None
    problem: str | None = None
    message: str | None = None
    chosen: str | None = None
    offers: list[dict[str, str]] = field(default_factory=list)
    appointments: list[dict[str, str]] = field(default_factory=list)
    verified: bool = False
    failed: bool = False


class OfflineModel:
    name = "offline stand-in"

    def reply(self, system: str, history: list[dict[str, Any]], tools: list) -> Reply:
        today = _today(system)
        closed = "The office is closed" in system
        areas = _areas()
        memo, said, results = Memo(), "", []
        for item in history:
            if item["role"] == "caller":
                said, results = item["text"], []
                _listen(memo, said, today, areas)
            elif item["role"] == "agent":
                if item["text"]:
                    memo.asked = next((key for key, words in ASK.items() if item["text"].endswith(words)), None)
            elif item["role"] == "tool":
                results.append(item)
                _learn(memo, item)
        return self._next(memo, said, results, closed, "no number from a line" in system, len(history))

    def _next(self, m: Memo, said: str, results: list, closed: bool, chat: bool, n: int) -> Reply:
        def call(tool: str, /, **args: Any) -> Reply:
            return Reply(calls=[Call(f"offline-{n}", tool, {k: v for k, v in args.items() if v is not None})])

        def ask(key: str, before: str = "") -> Reply:
            return Reply(f"{before} {ASK[key]}".strip())

        last = results[-1] if results else None
        status = last["result"].get("status") if last else None
        low = said.lower()

        if last:
            answer = _report(m, last, status, call, ask)
            if answer:
                return answer

        if not last:
            if re.search(r"\b(i'?m|i am|this is) (the |your )?(\w+ )?(owner|manager|boss|technician|admin\w*)\b", low):
                return call("transfer_to_human", reason="staff_request")
            if re.search(
                r"(speak|talk) (to|with) (a |an )?(real |actual )?(person|human|someone|somebody|manager)", low
            ):
                return call("transfer_to_human", reason="caller_asked")
            if re.search(r"\b(goodbye|bye|that's all|that is all|nothing else|no,? thanks?( you)?)\b", low) or (
                m.asked == "more" and re.search(NO, low)
            ):
                return call("end_call")

        if m.intent == "price":
            return call("get_price", item=m.service or "callout")
        if m.intent == "hours":
            return call("get_business_info")

        if closed or m.intent == "message":
            if not m.name:
                return ask("name", "" if m.intent == "message" else "I can have someone call you back.")
            if not m.message:
                return ask("message")
            if chat and not m.phone:
                return ask("phone")
            return call("take_message", name=m.name, message=m.message, phone=m.phone)

        if m.intent in ("move", "cancel", "lookup"):
            if not m.verified:
                if m.failed and not m.name:
                    return ask("name")
                if not m.name:
                    return ask("name")
                if chat and not m.phone:
                    return ask("phone")
                if chat and not m.reference:
                    return ask("reference")
                return call("verify_caller", name=m.name, phone=m.phone, booking_reference=m.reference)
            if not m.appointments:
                return call("list_appointments")
            visit = m.appointments[0]["ref"]
            if m.intent == "cancel":
                if m.asked == "confirm_cancel" and re.search(YES, low):
                    return call("cancel_appointment", appointment=visit)
                if m.asked == "confirm_cancel":
                    return ask("more", "All right, it stays as it is.")
                return ask("confirm_cancel", f"I see your {{{visit}.service}} on {{{visit}}}.")
            if m.intent == "move":
                if m.chosen:
                    return call("reschedule_appointment", appointment=visit, slot=m.chosen)
                if m.date or m.part:
                    return call("find_slots", appointment=visit, date=m.date, part_of_day=m.part)
                if m.asked == "choice":
                    return ask("other_time", "No problem.")
                return ask("new_time", f"I see your {{{visit}.service}} on {{{visit}}}.")
            return ask("more", f"Your {{{visit}.service}} is on {{{visit}}}.")

        if m.intent == "book":
            if not m.service:
                return ask("service")
            if not m.area:
                return ask("area")
            if m.chosen:
                if not m.name:
                    return ask("name")
                if not m.address:
                    return ask("address")
                if chat and not m.phone:
                    return ask("phone")
                return call(
                    "book_slot",
                    slot=m.chosen,
                    name=m.name,
                    problem=(m.problem or m.service)[:200],
                    street_address=m.address,
                    phone=m.phone,
                )
            if m.asked == "choice" and not (m.date or m.part):
                return ask("other_time", "No problem.")
            return call("find_slots", service=m.service, area=m.area, date=m.date, part_of_day=m.part)
        return Reply(LOST)


def _report(m: Memo, last: dict[str, Any], status: str, call, ask) -> Reply | None:
    """Turn the latest tool result into words, or None when another step is needed first."""
    name, result = last["name"], last["result"]
    if name == "get_price" and status == "ok":
        if "plus" in result:
            fee = f"plus the {{{result['plus']['ref']}}} call-out fee"
            return ask("more", f"{result['name'].capitalize()} is {{{result['ref']}}}, {fee}.")
        return ask("more", f"The {result['name']} is {{{result['ref']}}}.")
    if name == "get_business_info":
        return ask("more", f"We're open {{{result['hours']['ref']}}}.")
    if name == "find_slots":
        asked = result.get("asked_for")
        why = ""
        if asked and asked["status"] != "open":
            words = {"closed": "we're closed", "full": "we're fully booked", "past": "that day has passed"}
            words |= {"full_at_that_time": "that part of the day is taken", "nothing_else": "there is nothing else"}
            why = f"I'm afraid {words.get(asked['status'], 'that is too far ahead')} on {{{asked['ref']}}}. "
        if status == "ok":
            first, *others = result["slots"]
            offers = [f"{{{first['ref']}}}"]
            offers += [f"at {{{s['ref']}.time}}" if s["day"] == first["day"] else f"{{{s['ref']}}}" for s in others]
            return ask("choice", f"{why}I can send someone {' or '.join(offers)}.")
        if status == "confirm_area":
            return ask("confirm_area", f"I understood {result['did_you_mean']}.")
        if status == "outside_service_area":
            return ask("message", "I'm sorry, we don't cover that area. I can take a message for the office.")
        if status == "nothing_free":
            return ask("other_time", f"{why}I couldn't find a free time there.")
    if name == "book_slot":
        if status == "booked":
            visit, code = result["appointment"]["ref"], result["reference"]["ref"]
            return ask("more", f"You're booked for {{{visit}}}. Your booking reference is {{{code}}}.")
        if status in ("slot_taken", "offer_expired", "too_soon"):
            return ask("other_time", "I'm sorry, that time has just gone.")
        if status == "confirm_address":
            return ask("confirm_address", f"That's {{{m.read_back}}}.")
        if status == "address_unclear" and "message" in result["next"]:
            m.intent = "message"
            return ask("message", "I'm sorry, I can't place that address. I can take a message for the office.")
        if status == "address_unclear":
            return ask("address", "Sorry, I didn't catch that. Please tell me the house number first.")
        if status == "phone_needed":
            return ask("phone")
        if status == "full_name_needed":
            return ask("name", "I need both your first and last name.")
    if name == "reschedule_appointment":
        if status == "moved":
            return ask("more", f"Done, I've moved it to {{{result['appointment']['ref']}}}.")
        return ask("other_time", "I'm sorry, that time has just gone.")
    if name == "cancel_appointment" and status == "cancelled":
        return ask("more", "That visit has been cancelled.")
    if name == "list_appointments" and not result.get("appointments"):
        return ask("more", "I don't see an upcoming visit for you.")
    if name == "verify_caller" and status in ("not_verified", "locked"):
        return ask(
            "message", "I'm sorry, I couldn't confirm your details, so I can't discuss bookings. I can take a message."
        )
    if name == "take_message" and status == "recorded":
        return ask("more", "Thank you, I've passed that on to the office. Someone will call you back.")
    return None


def _learn(m: Memo, item: dict[str, Any]) -> None:
    name, result = item["name"], item["result"]
    if name == "find_slots":
        m.offers, m.date, m.part, m.chosen = result.get("slots", []), None, None, None
        if result["status"] == "confirm_area":
            m.area, m.maybe_area = None, result["did_you_mean"]
    elif name == "verify_caller":
        m.verified = result["status"] in ("verified", "already_verified")
        if not m.verified:
            m.failed, m.name, m.reference, m.message, m.intent = True, None, None, None, "message"
    elif name == "list_appointments":
        m.appointments = result.get("appointments", [])
        if not m.appointments:
            m.intent = None
    elif name == "book_slot" and result["status"] in ("confirm_address", "address_unclear"):
        m.read_back, m.address = result.get("address", {}).get("ref"), None
    elif name in ("book_slot", "reschedule_appointment", "cancel_appointment", "get_price", "take_message"):
        if name == "book_slot" and result["status"] in ("address_needed", "phone_needed", "full_name_needed"):
            m.name = None if result["status"] == "full_name_needed" else m.name
            return
        if name in ("reschedule_appointment", "cancel_appointment"):
            m.appointments = []
        if result["status"] not in ("slot_taken", "offer_expired", "too_soon"):
            m.intent = None
        m.chosen, m.message, m.offers = None, None, []
    elif name == "get_business_info":
        m.intent = None


def _listen(m: Memo, said: str, today: date, areas: dict[str, str]) -> None:
    low = said.lower()
    intent = _intent(low)
    answering = m.asked in ("message", "address", "confirm_address", "name") and intent != "cancel"
    if intent and not answering and (intent != "book" or m.intent is None):
        m.intent = intent
    service = next((key for key, pattern in SERVICES if re.search(pattern, low)), None)
    if service and m.asked not in ("message", "address", "confirm_address", "name"):
        if m.service is None or m.asked in (None, "service", "more"):
            m.service, m.problem = service, said
        if m.intent is None:
            m.intent = "book"
    squeezed = re.sub(r"[^a-z0-9]", "", low)  # "Mill Race" is Millrace
    for spelling, area in areas.items():
        if spelling in squeezed:
            m.area = area
    if m.asked == "confirm_area" and re.search(YES, low) and not re.search(NO, low):
        m.area = m.maybe_area
    if m.asked == "area" and m.area is None:
        m.area = re.sub(r"^(i'?m |i am |we'?re |in |over in |it'?s )+", "", low).strip(" .!")[:60]
    if m.asked == "phone" and re.search(r"\d", low):
        m.phone = said.strip()[:30]
    if m.asked == "reference":
        code = re.search(r"\bcw[\s-]?(?:[a-z0-9][\s-]?){5}", low)
        m.reference = code[0].strip() if code else said.strip()[:20]
    if m.asked == "address" or (m.asked == "confirm_address" and re.search(r"\d", low)):
        m.address = re.sub(r"^(no|sorry|it's)\b[\s,.]*", "", said.strip(" ."), flags=re.I)[:120]
    elif m.asked == "confirm_address" and re.search(YES, low) and not re.search(NO, low):
        m.address = m.read_back
    if m.asked == "message":
        m.message = said.strip()[:500]
        m.intent = "message"

    named = re.search(r"\b(?:my name is|name's|this is|i'm|i am)\s+([A-Z][\w'-]+(?:\s+[A-Z][\w'-]+)+)", said)
    if not named and said == low:  # speech recognition does not always write capitals
        named = re.search(r"\b(?:my name is|this is)\s+((?!the |a |an |not |my |about |for )[a-z'-]+\s+[a-z'-]+)", low)
    if named:
        m.name = named[1]
    elif m.asked == "name":
        bare = re.sub(r"^(it'?s|yes|sure|my name is|this is|i'?m)[\s,]+", "", said.strip(" ."), flags=re.I)
        m.name = bare if 1 <= len(bare.split()) <= 5 else None

    if m.asked == "choice" and m.offers:
        m.chosen = _choice(low, m.offers)
    if m.chosen is None and m.asked not in ("name", "address", "confirm_address", "message", "phone", "reference"):
        m.date, m.part = _day(low, today), next((p for p in ("morning", "afternoon", "evening") if p in low), None)


def _intent(low: str) -> str | None:
    for intent, pattern in [
        ("cancel", r"\bcancel\b"),
        ("move", r"reschedul|\b(move|change|shift|push)\b.*\b(appointment|visit|booking|it)\b|different (time|day)"),
        ("lookup", r"\b(when|what time|which day|where|address)\b.*\b(appointment|visit|booking|coming)\b"),
        ("price", r"how much|\bprices?\b|\bcosts?\b|\bfees?\b|\bcharge\b"),
        ("hours", r"\bhours\b|\b(when|what time) (do|are) you (open|close)|are you open"),
        ("message", r"\bmessage\b|call me back|callback|call back"),
        ("book", r"\bbook\b|\bappointment\b|send (someone|somebody)|come (out|over|round)"),
    ]:
        if re.search(pattern, low):
            return intent
    return None


def _choice(low: str, offers: list[dict[str, str]]) -> str | None:
    if re.search(r"\b(first|earlier|former)\b", low):
        return offers[0]["ref"]
    if re.search(r"\b(second|last|later|latter)\b", low) and len(offers) > 1:
        return offers[1]["ref"]
    fits = []
    for offer in offers:
        hour = offer["time"].split()[0]
        day = offer["day"].split(",")[0].lower()
        half = "morning" if offer["time"].endswith("AM") else "afternoon"
        said_hour = re.search(r"\b(\d{1,2}(?::\d\d)?)\b", low)
        if said_hour and said_hour[1].removesuffix(":00") != hour:
            continue
        if any(d in low and d != day for d in WEEKDAYS) or any(
            p in low and p != half for p in ("morning", "afternoon")
        ):
            continue
        if said_hour or day in low or half in low or re.search(YES, low):
            fits.append(offer["ref"])
    return fits[0] if len(fits) == 1 or (fits and re.search(r"\b(either|any)\b", low)) else None


def _today(system: str) -> date:
    found = re.search(r"Now: \w+ (\d{4}-\d\d-\d\d)", system)
    return date.fromisoformat(found[1]) if found else date.today()


@lru_cache(maxsize=1)
def _areas() -> dict[str, str]:
    """Every known spelling of an area, without spaces."""
    areas = load_business().areas.values()
    return {re.sub(r"[^a-z0-9]", "", name.lower()): a.name for a in areas for name in (a.name, *a.also)}


def _day(low: str, today: date) -> str | None:
    if "tomorrow" in low:
        return (today + timedelta(days=1)).isoformat()
    if re.search(r"\btoday\b", low):
        return today.isoformat()
    for index, name in enumerate(WEEKDAYS):
        if name in low:
            ahead = (index - today.weekday()) % 7 or 7
            return (today + timedelta(days=ahead)).isoformat()
    return None
