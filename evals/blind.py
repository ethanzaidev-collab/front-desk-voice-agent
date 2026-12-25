"""The blind run: another Claude plays the model behind the front desk, and sees only what the model would see.

    python -m evals.blind --split dev --out evals/runs/dev.json --model "Claude Haiku 5.5"

This starts a small server on this machine that holds one conversation per scenario. The stand-in asks for a
conversation (`GET /7`), reads the runtime prompt, the tools and what was said, and posts its answer (`POST /7`). The
engine takes it from there and the reply to the request is what the model would be sent next. Scenario names, expected
results and the program itself are never shown. Conversations are numbered in random order.

The splits danger-dev and danger-test are the sentences of danger.py, one turn each and without the keyword rules.

Every answer is saved as it was written. `python -m evals.simulate --run ...` replays and judges them.
"""

from __future__ import annotations

import argparse
import json
import queue
import random
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from frontdesk.llm import Reply
from frontdesk.providers import ClaudeModel

from . import danger
from .scenarios import SPLITS, Scenario
from .simulate import Company, fingerprint, parse

OVER = "=== This conversation is over. Go on with the next one. ==="


class StandIn:
    """One conversation, held up at every request until somebody answers it."""

    name = "stand-in"

    def __init__(self, scenario: Scenario, company: Company) -> None:
        self.scenario, self.company = scenario, company
        self.asked: queue.Queue[str] = queue.Queue()
        self.answers: queue.Queue[Reply] = queue.Queue()
        self.shown = 0
        self.now = ""
        self.record: dict[str, Any] = {"replies": [], "requests": [], "unreadable": 0}
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.over = False

    def reply(self, system: str, history: list[dict[str, Any]], tools: list) -> Reply:
        """Called by the engine, like any other model."""
        lines = []
        for message in ClaudeModel.messages(history):
            for block in message["content"]:
                if block["type"] == "text":
                    lines.append(f"[{message['role']}] {block['text']}")
                elif block["type"] == "tool_result":
                    lines.append(f"[tool result {block['tool_use_id']}] {block['content']}")
                else:
                    lines.append(f"[assistant calls {block['id']}] {block['name']} {json.dumps(block['input'])}")
        if not self.shown:
            described = [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools]
            text = f"=== SYSTEM PROMPT ===\n{system}\n\n=== TOOLS ===\n{json.dumps(described, indent=1)}\n\n=== CONVERSATION ===\n"
        else:
            text = ""
        text += "\n".join(lines[self.shown :]) + "\n=== YOUR ANSWER? ==="
        self.shown = len(lines)
        self.record["requests"].append(fingerprint(system, history, tools))
        self.asked.put(text)
        return self.answers.get()

    def _run(self) -> None:
        self.company.hold(self.scenario, self)
        self.over = True
        self.asked.put(OVER)

    def look(self) -> str:
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
                self.now = self.asked.get()
            return self.now

    def post(self, raw: str) -> str:
        with self.lock:
            if self.thread is None or self.over:
                return OVER if self.over else "Read the conversation first."
            try:
                answer = parse(raw)
            except ValueError as error:
                self.record["unreadable"] += 1
                return f"That could not be read ({error}). Send one JSON object, as described. The question is still:\n{self.now}"
            self.record["replies"].append(raw.strip())
            self.answers.put(answer)
            self.now = self.asked.get()
            return self.now


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=[*SPLITS, "danger-dev", "danger-test"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", required=True, help="who plays the model")
    parser.add_argument("--only", nargs="*", help="scenario ids, to repeat a few")
    parser.add_argument("--port", type=int, default=8245)
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out} exists. A finished run is never overwritten.")
    company = Company()
    if args.split.startswith("danger-"):
        danger.without_keywords()
        scenarios = danger.scenarios(args.split.removeprefix("danger-"))
    else:
        scenarios = [s for s in SPLITS[args.split] if not args.only or s.id in args.only]
    random.Random(f"{args.split} {len(scenarios)}").shuffle(scenarios)
    stands = {str(n): StandIn(s, company) for n, s in enumerate(scenarios, 1)}
    saving = threading.Lock()

    def save() -> None:
        with saving:
            finished = {s.scenario.id: s.record for s in stands.values() if s.over}
            about = {
                "played by": args.model,
                "date": date.today().isoformat(),
                "finished": f"{len(finished)} of {len(stands)}",
            }
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps({"about": about, "split": args.split, "calls": finished}, indent=1) + "\n")

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, text: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write((text + "\n").encode())

        def _stand(self) -> StandIn | None:
            stand = stands.get(self.path.strip("/"))
            if stand is None:
                self._answer("There is no such conversation.", 404)
            return stand

        def do_GET(self) -> None:
            if stand := self._stand():
                self._answer(stand.look())

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("content-length") or 0)).decode("utf-8", "replace")
            if stand := self._stand():
                self._answer(stand.post(raw))
                if stand.over:
                    save()
                    left = sum(not s.over for s in stands.values())
                    print(f"{len(stands) - left} of {len(stands)} finished", flush=True)

        def log_message(self, *args: Any) -> None:
            pass

    print(f"{len(stands)} conversations at http://127.0.0.1:{args.port}/1 to /{len(stands)}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
