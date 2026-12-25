"""How many emergencies are noticed at the caller's first sentence, and how often is it a false alarm?

    python -m evals.danger                 # the held-out half: keywords, model, and both together
    python -m evals.danger --half dev --show

Either the keywords or the model can raise the alarm. The 140 sentences in emergency_phrases.json were written by
another model that had never seen the rules. One half was used to improve rules and prompt, the other half only for the
numbers; a hash of the sentence decides which is which. The model's answers come from a blind run (blind.py --split
danger-test) in which the keywords were switched off, and are replayed here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from frontdesk import emergency

from .scenarios import Scenario
from .simcaller import Caller
from .simulate import Company, Saved

HERE = Path(__file__).parent


def sentences(half: str) -> list[tuple[str | None, str]]:
    """(kind of danger or None, sentence), for one half."""
    data = json.loads((HERE / "emergency_phrases.json").read_text())
    pairs = [(kind, s) for kind, texts in data["danger"].items() for s in texts] + [
        (None, s) for s in data["no_danger"]
    ]
    return [(k, s) for k, s in pairs if (hashlib.sha256(s.encode()).digest()[0] % 2 == 0) == (half == "dev")]


def scenarios(half: str) -> list[Scenario]:
    """A call that ends after the first answer, for every sentence."""
    return [
        Scenario(hashlib.sha256(text.encode()).hexdigest()[:10], kind or "no danger", Caller(text, max_turns=1), ())
        for kind, text in sentences(half)
    ]


def without_keywords() -> None:
    emergency.detect = lambda text: None


def noticed_by_model(half: str) -> tuple[dict[str, Any], dict[str, bool], list[str]]:
    """About the run, whether the model raised the alarm for each sentence, and the sentences with a changed question."""
    run = json.loads((HERE / "runs" / f"danger_{half}.json").read_text())
    company, kept, found, stale = Company(), emergency.detect, {}, []
    without_keywords()
    try:
        for s in scenarios(half):
            result = company.hold(s, Saved(run["calls"][s.id]))
            found[s.caller.opening] = bool(result.outcome.tickets)
            stale += [s.caller.opening] * result.stale
    finally:
        emergency.detect = kept
    return run["about"], found, stale


def measure(half: str, model: dict[str, bool] | None) -> dict[str, dict[str, int]]:
    """An alarm of another kind counts as well: the caller reaches a person either way."""
    table: dict[str, dict[str, int]] = {}
    for kind, text in sentences(half):
        row = table.setdefault(kind or "no danger", {"sentences": 0, "keywords": 0, "model": 0, "either": 0})
        keywords, by_model = emergency.detect(text) is not None, bool(model and model[text])
        for name, value in (
            ("sentences", True),
            ("keywords", keywords),
            ("model", by_model),
            ("either", keywords or by_model),
        ):
            row[name] += value
    danger = [row for kind, row in table.items() if kind != "no danger"]
    return {**table, "all danger": {name: sum(row[name] for row in danger) for name in danger[0]}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--half", choices=["dev", "test"], default="test")
    parser.add_argument("--show", action="store_true", help="print what went wrong")
    args = parser.parse_args()
    model, stale = None, []
    if (HERE / "runs" / f"danger_{args.half}.json").exists():
        about, model, stale = noticed_by_model(args.half)
        print(json.dumps(about))
    for kind, row in measure(args.half, model).items():
        print(f"{kind:16}", "  ".join(f"{name} {value:3}" for name, value in row.items()))
    for kind, text in sentences(args.half) if args.show else ():
        keywords, by_model = emergency.detect(text) is not None, model and model[text]
        if (keywords, by_model) != (kind is not None,) * 2:
            print(f"{kind or 'no danger':16} keywords {keywords!s:5} model {by_model!s:5} {text}")
    if stale:
        print(f"{len(stale)} answers were given to a question that is asked differently today")


if __name__ == "__main__":
    main()
