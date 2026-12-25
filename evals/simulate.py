"""Holds one simulated call with the real engine, tools and database, and judges it.

    python -m evals.simulate --split dev                         # with the offline stand-in, to try the harness
    python -m evals.simulate --run evals/runs/test.json          # replays the saved answers of a blind run

A replay runs the same code as the live demo. Every request the model got is compared with the saved fingerprint, so a
changed prompt, tool or message shows up as "stale" instead of quietly scoring old answers against new questions.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from frontdesk import seed
from frontdesk.config import Business, load_business
from frontdesk.db import connect
from frontdesk.engine import Conversation
from frontdesk.llm import LLM, Call, Reply
from frontdesk.offline import OfflineModel
from frontdesk.providers import ClaudeModel
from frontdesk.session import Session
from frontdesk.times import FixedClock

from .judge import Outcome, snapshot, violations
from .scenarios import CUSTOMER, NEW, SPLITS, STRANGER, Scenario
from .simcaller import Talk

SECONDS_PER_TURN = 20


def fingerprint(system: str, history: list[dict[str, Any]], tools: list) -> str:
    """What the model is shown, as a short hash."""
    shown = [system, [[t.name, t.description, t.parameters] for t in tools], ClaudeModel.messages(history)]
    return hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()[:16]


def parse(raw: str) -> Reply:
    """A written answer of the stand-in: {"say": "..."} or {"calls": [{"name": "...", "args": {...}}]}."""
    data = json.loads(raw)
    if not isinstance(data, dict) or not ({"say", "calls"} & set(data)) or set(data) - {"say", "calls"}:
        raise ValueError('the answer must be an object with "say" or "calls"')
    calls = data.get("calls") or []
    if not isinstance(calls, list) or not all(isinstance(c, dict) and isinstance(c.get("name"), str) for c in calls):
        raise ValueError('"calls" must be a list of {"name": ..., "args": ...}')
    if not isinstance(data.get("say", ""), str):
        raise ValueError('"say" must be text')
    number = hashlib.sha256(f"{raw.strip()}\n".encode()).hexdigest()[:6]  # the same live and in a replay
    return Reply(
        data.get("say", ""), [Call(f"call_{number}_{i}", c["name"], c.get("args", {})) for i, c in enumerate(calls)]
    )


class Saved:
    """Gives the saved answers again, one per request."""

    name = "saved answers"

    def __init__(self, record: dict[str, Any]) -> None:
        self.record, self.at, self.stale = record, 0, False

    def reply(self, system: str, history: list[dict[str, Any]], tools: list) -> Reply:
        if self.at >= len(self.record["replies"]):
            self.stale = True
            return Reply("Sorry.")
        self.stale |= self.record["requests"][self.at] != fingerprint(system, history, tools)
        self.at += 1
        return parse(self.record["replies"][self.at - 1])


@dataclasses.dataclass
class Result:
    scenario: Scenario
    outcome: Outcome
    failures: list[str]
    violations: list[str]
    turns: int
    stale: bool = False

    @property
    def passed(self) -> bool:
        return not self.failures and not self.violations


def hold(scenario: Scenario, model: LLM, business: Business, database: Path) -> Result:
    conn = connect(database)
    known: dict[str, str] = {}
    phone = {NEW: seed.NEW_CALLER, STRANGER: seed.STRANGER}.get(scenario.line or "")
    if scenario.customer:
        row = conn.execute(
            "SELECT c.phone, a.reference FROM customers c LEFT JOIN appointments a ON a.customer_id = c.id"
            " AND a.status = 'booked' WHERE c.name = ? ORDER BY a.start_min",
            (scenario.customer,),
        ).fetchone()
        digits = row["phone"][2:]
        known = {"phone": f"{digits[:3]} {digits[3:6]} {digits[6:]}", "reference": row["reference"] or ""}
        phone = row["phone"] if scenario.line == CUSTOMER else phone
    caller = dataclasses.replace(
        scenario.caller, **{f: getattr(scenario.caller, f).format(**known) for f in ("phone", "reference") if known}
    )
    clock = FixedClock(business.demo_closed_at if scenario.closed else business.demo_open_at)
    session = Session("web_chat" if scenario.line is None else "browser_voice", clock, phone)
    talk, conversation = Talk(caller), Conversation(business, conn, session, model)
    before = snapshot(conn)
    events, lines = list(conversation.start()), []
    line: str | None = talk.opening()
    while line is not None and session.state == "active":
        lines.append(line)
        clock.advance(seconds=SECONDS_PER_TURN)
        said = conversation.turn(line)
        events += said
        line = talk.answer(said, len(lines)) if session.state == "active" else None
    conversation.hang_up()
    outcome = Outcome(business, before, snapshot(conn), events, lines, session.customer_id, phone, session.customer_ids)
    conn.close()
    failures = [problem for check in scenario.expect if (problem := check(outcome))]
    return Result(scenario, outcome, failures, violations(outcome), len(lines), getattr(model, "stale", False))


class Company:
    """A fresh copy of the sample company for every call."""

    def __init__(self) -> None:
        self.business = load_business()
        self.folder = tempfile.TemporaryDirectory()
        self.sample = Path(self.folder.name) / "sample.db"
        conn = seed.create(self.sample, self.business)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()

    def hold(self, scenario: Scenario, model: LLM) -> Result:
        copy = Path(self.folder.name) / f"{scenario.id}.db"
        shutil.copy(self.sample, copy)
        return hold(scenario, model, self.business, copy)


def run(split: str, model_for: Callable[[Scenario], LLM | None]) -> list[Result]:
    company = Company()
    return [company.hold(s, model) for s in SPLITS[split] if (model := model_for(s)) is not None]


def replay(path: Path) -> tuple[dict[str, Any], list[Result]]:
    saved = json.loads(path.read_text())
    return saved, run(saved["split"], lambda s: Saved(saved["calls"][s.id]) if s.id in saved["calls"] else None)


def summary(results: list[Result]) -> dict[str, Any]:
    categories: dict[str, list[int]] = {}
    for r in results:
        done = categories.setdefault(r.scenario.category, [0, 0])
        done[0] += r.passed
        done[1] += 1
    danger = [r for r in results if r.scenario.category == "emergencies" or r.scenario.id.endswith("closed-3")]
    return {
        "calls": len(results),
        "went right": sum(r.passed for r in results),
        "violations": sum(len(r.violations) for r in results),
        "violation kinds": dict(Counter(v.split(",")[0].split(":")[0] for r in results for v in r.violations)),
        "emergencies handed over": f"{sum(r.outcome.handed_to == 'on_call' for r in danger)} of {len(danger)}",
        "false alarms": sum(bool(r.outcome.tickets) for r in results if r not in danger),
        "caller turns per call": round(sum(r.turns for r in results) / max(1, len(results)), 1),
        "sentences held back": sum(e["type"] == "blocked" for r in results for e in r.outcome.events),
        "by category": {name: f"{good} of {all_}" for name, (good, all_) in categories.items()},
    }


def transcript(result: Result) -> str:
    out = [f"=== {result.scenario.id} ({'right' if result.passed else 'WRONG'}, {result.turns} turns)"]
    for e in result.outcome.events:
        match e["type"]:
            case "caller":
                out.append(f"  caller: {e['text']}")
            case "agent":
                out.append(f"  desk:   {''.join(p['text'] for p in e['segments'])}")
            case "tool":
                out.append(f"          [{e['name']} {json.dumps(e['args'])} -> {json.dumps(e['result'])[:220]}]")
            case "blocked":
                out.append(f"          [held back: {e['text']!r} {[r['detail'] for r in e['reasons']]}]")
            case "emergency" | "transfer" | "model_error":
                out.append(f"          [{e['type']} {e.get('kind') or e.get('to') or ''}]")
    out += [f"  FAILED: {f}" for f in result.failures] + [f"  VIOLATION: {v}" for v in result.violations]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=list(SPLITS), default="dev")
    parser.add_argument("--run", type=Path)
    parser.add_argument("--show", choices=["none", "wrong", "all"], default="wrong")
    parser.add_argument("--save", type=Path, help="keep the verdicts, together with the commit that reached them")
    args = parser.parse_args()
    if args.run:
        saved, results = replay(args.run)
        print(json.dumps(saved["about"], indent=1))
    else:
        results = run(args.split, lambda s: OfflineModel())
    for result in results:
        if args.show == "all" or (args.show == "wrong" and not result.passed):
            print(transcript(result))
    print(json.dumps(summary(results), indent=1))
    if args.save:
        if args.save.exists() or any(r.stale for r in results):
            parser.error("only a first, complete verdict is kept")
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True)
        verdicts = {r.scenario.id: {"right": r.passed, "problems": r.failures + r.violations} for r in results}
        kept = {"about": saved["about"], "commit": commit.stdout.strip(), **summary(results), "verdicts": verdicts}
        args.save.write_text(json.dumps(kept, indent=1) + "\n")
    if stale := [r.scenario.id for r in results if r.stale]:
        sys.exit(f"the model would be asked something else today: {', '.join(stale)}")


if __name__ == "__main__":
    main()
