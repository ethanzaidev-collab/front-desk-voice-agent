"""Writes the measured numbers into README.md, from the files in evals/results. A test checks that they still match.

python -m evals.report
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evals" / "results"
README = ROOT / "README.md"
START, END = "<!-- measured: start -->", "<!-- measured: end -->"


def seconds(ms: float) -> str:
    return f"{ms / 1000:.2f} s"


def section() -> str:
    delay = json.loads((RESULTS / "latency.json").read_text())
    speech = json.loads((RESULTS / "speech_test.json").read_text())
    answer, stop, parts = delay["last_sound_to_first_answer"], delay["cutting_in_to_stop"], delay["inside_the_server"]
    lines = [
        "**How long a caller waits**, measured from outside in real time, on an "
        f"{delay['processor']} without a graphics card (`python -m evals.latency`):",
        "",
        "| | median | 95% are faster than | measured |",
        "|---|---|---|---|",
        f"| Caller's last sound to the desk's first | {seconds(answer['p50_ms'])} | {seconds(answer['p95_ms'])} |"
        f" {answer['count']} answers |",
        f"| Caller cuts in to the desk is silent | {seconds(stop['p50_ms'])} | {seconds(stop['p95_ms'])} |"
        f" {stop['count']} interruptions |",
        "",
        f"Of the median answer, about {parts['waiting']['p50_ms']} ms go into making sure the caller has finished,"
        f" {parts['hearing']['p50_ms']} ms into the last words and {parts['speaking']['p50_ms']} ms into speaking the"
        " first sentence. **This is without a language model.** Its time comes on top and has not been measured yet, and"
        " so do the network and the sound card.",
        "",
        "**How well it hears**, on lines that were written after the settings were fixed, each spoken by five synthetic"
        " voices (`python -m evals.speech`):",
        "",
        "| | clean | over background talk | phone quality |",
        "|---|---|---|---|",
    ]
    rows = [next(iter(speech[c].values())) for c in ("clean", "background talk", "phone line")]

    def share(right: str, total: str) -> str:
        return " | ".join(f"{row.get(right, 0)} of {row[total]}" for row in rows)

    rates = " | ".join(f"{row['sentence word error rate']:.1%}" for row in rows)
    lines += [
        f"| Wrong words in sentences | {rates} |",
        f"| Answers of one or two words, right | {share('shorts right', 'shorts')} |",
        f"| Addresses, right as heard | {share('addresses heard word for word', 'addresses')} |",
        f"| Addresses, right after matching the streets | {share('addresses right after the street list', 'addresses')} |",
        f"| Addresses matched to a wrong street | {share('addresses on a wrong street', 'addresses')} |",
        "",
        "Every address is read back before it is used. The full lists, with everything that was misheard, are in"
        " `evals/results`.",
    ]
    return "\n".join(lines)


def main() -> None:
    text = README.read_text()
    before, rest = text.split(START)
    README.write_text(f"{before}{START}\n{section()}\n{END}{rest.split(END)[1]}")


if __name__ == "__main__":
    main()
