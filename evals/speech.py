"""How well is a caller understood? Word error rate, short answers and addresses, on synthetic voices.

    python -m evals.speech            # the held-out lines; writes evals/results/speech_test.json
    python -m evals.speech --lines dev

Every line is spoken by five synthetic voices and heard in three ways: clean, over background talk 15 dB below the
voice, and as a phone call (300 to 3400 Hz, 8 kHz, mu-law). The rules in voice/local.py were chosen with lines_dev.txt
and the voices of the demo. lines_test.txt was written afterwards and is spoken by five other voices. Synthetic voices
are clearer than people, so real callers will do worse.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import numpy as np

from frontdesk import emergency
from frontdesk.address import resolve
from frontdesk.config import load_business
from frontdesk.voice import HEAR_RATE, SAY_RATE
from frontdesk.voice.local import VOICES, LocalEars, LocalMouth
from frontdesk.voice.speakable import in_words

from .caller import resample, trim

HERE = Path(__file__).parent
CALLERS: dict[str, list[str | int]] = {
    "dev": [voice for voice in VOICES if voice != "desk"],
    "test": [22, 15, 27, 4, 13],  # isabella, liam, lewis, jessica and eric in the list of the Kokoro model
}
ENGINES = ("both, as in the app", "nemotron", "moonshine")


def bare(text: str) -> list[str]:
    """Words only, numbers written out, so that "14" and "fourteen" are the same."""
    text = re.sub(r"(?<=\d)[-,](?=\d)|-", " ", in_words(text).lower().replace("'", ""))
    return ["okay" if word == "ok" else word for word in re.findall(r"[a-z]+", text)]


def errors(said: list[str], heard: list[str]) -> int:
    row = list(range(len(heard) + 1))
    for i, word in enumerate(said, 1):
        previous, row[0] = row[0], i
        for j, other in enumerate(heard, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (word != other))
    return row[-1]


def phone(audio: np.ndarray) -> np.ndarray:
    """What is left of a voice after an ordinary phone line."""
    spectrum = np.fft.rfft(audio)
    pitch = np.fft.rfftfreq(len(audio), 1 / HEAR_RATE)
    spectrum[(pitch < 300) | (pitch > 3400)] = 0
    narrow = np.clip(np.fft.irfft(spectrum, len(audio))[::2], -1, 1)
    coded = np.round(np.sign(narrow) * np.log1p(255 * np.abs(narrow)) / np.log(256) * 127) / 127
    decoded = np.sign(coded) * (256 ** np.abs(coded) - 1) / 255
    return resample(decoded.astype(np.float32), 8000)


def babble(voices: list[np.ndarray], rng: random.Random) -> Callable[[np.ndarray], np.ndarray]:
    """Four other people talking in the background, 15 dB below the caller."""

    def add(audio: np.ndarray) -> np.ndarray:
        room = np.zeros(len(audio), np.float32)
        for other in rng.sample(voices, 4):
            start = rng.randrange(max(1, len(other)))
            room += np.resize(np.roll(other, -start), len(audio))
        loud, quiet = np.sqrt(np.mean(audio**2)), np.sqrt(np.mean(room**2))
        return audio + room * loud / quiet * 10 ** (-15 / 20)

    return add


def listen(ears: LocalEars, voice: np.ndarray) -> dict[str, str]:
    """What each recogniser writes, with the silence around the words that a call has."""
    audio = np.concatenate(
        [np.zeros(HEAR_RATE * 32 // 100, np.float32), voice, np.zeros(HEAR_RATE * 22 // 100, np.float32)]
    )
    transcript = ears.listen()
    for i in range(0, len(audio), 1600):
        transcript.feed(audio[i : i + 1600])
    first, second = transcript.finish(audio)
    return dict(zip(ENGINES, (first or second, *transcript.heard.values()), strict=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lines", choices=["dev", "test"], default="test")
    args = parser.parse_args()
    business = load_business()
    ears, mouth = LocalEars(), LocalMouth(business)
    rng = random.Random({"dev": 7, "test": 11}[args.lines])
    lines = (HERE / f"lines_{args.lines}.txt").read_text().split("\n")[:-1]
    addresses = [f"{rng.randint(1, 199)} {street}" for street in business.streets for _ in range(2)]

    def record(texts: list[str]) -> list[tuple[str, np.ndarray]]:
        assert not (unknown := [word for text in texts for word in mouth.missing(text)]), unknown
        return [
            (text, trim(resample(mouth.say(text, voice), SAY_RATE))) for text in texts for voice in CALLERS[args.lines]
        ]

    spoken, given = record(lines), record(addresses)
    conditions = {
        "clean": lambda audio: audio,
        "background talk": babble([audio for _, audio in spoken], rng),
        "phone line": phone,
    }
    results: dict[str, dict] = {}
    for condition, treat in conditions.items():
        counts = {engine: Counter() for engine in ENGINES}
        misheard = []
        for text, voice in spoken:
            said, heard = bare(text), listen(ears, treat(voice))
            kind = "short" if len(said) <= 2 else "sentence"
            for engine, words in heard.items():
                wrong = errors(said, bare(words))
                same = "".join(said) == "".join(bare(words))  # "Mill Race" is Millrace
                counts[engine].update(
                    {
                        f"{kind}s": 1,
                        f"{kind}s right": same,
                        f"{kind} words": len(said),
                        f"{kind} errors": wrong,
                    }
                )
            if emergency.detect(text) or emergency.shouted(text):
                noticed = any(emergency.detect(words) or emergency.shouted(words) for words in heard.values())
                counts[ENGINES[0]].update({f"{kind} dangers": 1, f"{kind} dangers noticed": noticed})
            if "".join(said) != "".join(bare(heard[ENGINES[0]])):
                misheard.append([text, *heard.values()])
        for text, voice in given:
            for engine, words in listen(ears, treat(voice)).items():
                found = resolve(words, business.streets).text
                wrong_street = bool(found) and found.split(" ", 1)[1] != text.split(" ", 1)[1]
                counts[engine].update(
                    {
                        "addresses": 1,
                        "addresses heard word for word": bare(words) == bare(text),
                        "addresses right after the street list": found == text,
                        "addresses on a wrong street": wrong_street,
                    }
                )
        results[condition] = {
            engine: {**dict(c), "sentence word error rate": round(c["sentence errors"] / c["sentence words"], 4)}
            for engine, c in counts.items()
        }
        for engine, row in results[condition].items():
            print(f"{condition} | {engine}: {row}", flush=True)
        results[condition]["misheard"] = misheard
    out = HERE / "results" / f"speech_{args.lines}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
