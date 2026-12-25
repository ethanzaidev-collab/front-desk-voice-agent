"""A caller made of code. It holds a real conversation with a running server over /ws/voice.

It behaves like the web page: it sends sound all the time and in real time, plays what it gets in real time, and reports
what it has played. So the delays measured here are the ones a person would hear, minus the network and the sound card.
"""

from __future__ import annotations

import asyncio
import io
import json
import time
import urllib.request
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

RATE = 16_000
CHUNK = 640  # 40 ms


def fetch_line(base: str, scene: str, number: int) -> np.ndarray:
    """A line of the demo caller at 16 kHz, without the silence around it."""
    with (
        urllib.request.urlopen(f"{base}/api/voice/{scene}/{number}.wav") as answer,
        wave.open(io.BytesIO(answer.read())) as file,
    ):
        rate = file.getframerate()
        audio = np.frombuffer(file.readframes(file.getnframes()), "<i2").astype(np.float32) / 32768
    return trim(resample(audio, rate))


def resample(audio: np.ndarray, rate: int, to: int = RATE) -> np.ndarray:
    return np.interp(np.arange(0, len(audio), rate / to), np.arange(len(audio)), audio).astype(np.float32)


def trim(audio: np.ndarray, level: float = 0.01) -> np.ndarray:
    loud = np.flatnonzero(np.abs(audio) > level)
    return audio[loud[0] : loud[-1] + 1] if len(loud) else audio


@dataclass
class Turn:
    said: str
    heard: str | None = None  # what the recogniser made of it
    delay_ms: float | None = None  # from the caller's last sound to the desk's first
    parts: dict[str, int] = field(default_factory=dict)  # the server's own account of that time


@dataclass
class Result:
    call: str = ""
    turns: list[Turn] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    stops: list[float] = field(default_factory=list)  # ms from the caller cutting in to "stop"


async def ring(
    base: str,
    scene: str,
    lines: list[str],
    treat: Callable[[np.ndarray], np.ndarray] = lambda audio: audio,
    cut_in: set[int] = frozenset(),
    gap_ms: int = 350,
    timeout: float = 120,
) -> Result:
    """Say `lines`, one after each answer. Lines whose number is in `cut_in` are said 1.2 s into the answer instead."""
    sounds = [treat(fetch_line(base, scene, n)) for n in range(len(lines))]
    result = Result()
    async with connect(f"{base.replace('http', 'ws')}/ws/voice?scene={scene}", max_size=2**24) as socket:
        now = time.perf_counter
        playing: list[tuple[int, float]] = []  # sentence, when it will have been played
        ends = began = now()
        bridge = 0.0  # when the words that filled a silence will have been played
        waiting: Turn | None = None
        last_sound = started_talking = 0.0
        over = asyncio.Event()
        spoke = False

        async def listen() -> None:
            nonlocal ends, began, bridge, waiting, spoke
            try:
                async for message in socket:
                    if isinstance(message, bytes):
                        continue
                    data = json.loads(message)
                    match data["type"]:
                        case "started":
                            result.call = data["call"]
                        case "speech":
                            spoke = True
                            heard_at = max(ends, now())  # after what bridged the silence, if anything
                            if ends < now() or ends == bridge:
                                began = heard_at  # the first sentence of an answer
                            ends = heard_at + data["ms"] / 1000
                            playing.append((data["id"], ends))
                            if waiting and waiting.delay_ms is None:
                                waiting.delay_ms = (heard_at - last_sound) * 1000
                        case "hold":  # bridges a silence: it is played, but it is not the answer
                            ends = bridge = max(ends, now()) + data["ms"] / 1000
                            playing.append((data["id"], ends))
                        case "stop":
                            result.stops.append((now() - started_talking) * 1000)
                            current = next(((n, at) for n, at in playing if at > now()), None)
                            if current:
                                number, until = current
                                length = until - max([at for n, at in playing if n < number and at > began] or [began])
                                played = max(0.0, length - (until - now()))
                                await socket.send(json.dumps({"type": "stopped", "id": number, "ms": played * 1000}))
                            playing.clear()
                            ends = now()
                        case "events":
                            for event in data["events"]:
                                result.events.append(event)
                                if event["type"] == "caller" and waiting:
                                    waiting.heard = event["text"]
                                if event["type"] == "timing" and waiting:
                                    waiting.parts = {k: v for k, v in event.items() if k != "type"}
                                if event["type"] == "status" and event["state"] != "active":
                                    over.set()
            except ConnectionClosed:
                pass
            over.set()

        async def play() -> None:
            while True:
                while playing and playing[0][1] <= now():
                    await socket.send(json.dumps({"type": "done", "id": playing.pop(0)[0]}))
                await asyncio.sleep(0.01)

        async def talk() -> None:
            nonlocal waiting, last_sound, started_talking
            next_at = now()
            silence = np.zeros(CHUNK, np.float32)

            async def send(chunk: np.ndarray) -> None:
                nonlocal next_at
                await socket.send(
                    (np.clip(np.pad(chunk, (0, CHUNK - len(chunk))), -1, 1) * 32767).astype("<i2").tobytes()
                )
                next_at += CHUNK / RATE
                await asyncio.sleep(max(0.0, next_at - now()))

            for number, (line, sound) in enumerate(zip(lines, sounds, strict=True)):
                answered = waiting
                while not over.is_set():
                    await send(treat(silence))
                    has_answer = answered is None or answered.delay_ms is not None
                    if number in cut_in and has_answer and playing and now() - began > 1.2:
                        break
                    if has_answer and spoke and not playing and now() - ends > gap_ms / 1000:
                        break
                if over.is_set():
                    return
                waiting = Turn(line)
                result.turns.append(waiting)
                started_talking = now()
                for i in range(0, len(sound), CHUNK):
                    await send(sound[i : i + CHUNK])
                # The last chunk is padded; the sound itself ended a little before.
                last_sound = now() - (-len(sound) % CHUNK) / RATE
            quiet_since = now()
            while not over.is_set() and now() - quiet_since < 3:
                await send(treat(silence))
                if playing or (waiting and waiting.delay_ms is None and now() - last_sound < 20):
                    quiet_since = now()

        jobs = [asyncio.create_task(work()) for work in (listen, play, talk)]
        try:
            await asyncio.wait_for(jobs[2], timeout)
            until = now() + 15  # let the goodbye finish
            while now() < until and (playing or (waiting and waiting.delay_ms is None and now() < until - 10)):
                await asyncio.sleep(0.05)
        finally:
            for job in jobs:
                job.cancel()
    return result
