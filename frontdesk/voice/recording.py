"""The audio of a call as one stereo file: the caller on the left, the desk on the right, on the clock of the record."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from . import HEAR_RATE, SAY_RATE

RATE = 16_000


def path_of(folder: Path, call_id: str) -> Path:
    if not call_id.isalnum():
        raise ValueError("not a call id")
    return folder / f"{call_id}.wav"


class Recording:
    def __init__(self, folder: Path, call_id: str) -> None:
        self.path = path_of(folder, call_id)
        self._caller: list[tuple[int, np.ndarray]] = []
        self._desk: list[tuple[int, np.ndarray]] = []
        self._desk_until = self._caller_until = 0

    def caller(self, ms: int, audio: np.ndarray) -> None:
        """Audio that has just arrived. Pieces are joined end to end; arrival times only matter after a real gap."""
        start = ms * HEAR_RATE // 1000 - len(audio)
        if abs(start - self._caller_until) < HEAR_RATE // 4 and self._caller:
            start = self._caller_until
        self._caller.append((start, audio))
        self._caller_until = start + len(audio)

    def desk(self, ms: int, audio: np.ndarray, first: bool) -> int:
        """Sentences follow one another; the first one of an answer starts when it is sent. Returns its start in ms."""
        start = ms * RATE // 1000
        if first:
            self._desk_until = start
        start = max(start, self._desk_until)
        steps = np.arange(0, len(audio), SAY_RATE / RATE)
        self._desk.append((start, np.interp(steps, np.arange(len(audio)), audio).astype(np.float32)))
        self._desk_until = start + len(steps)
        return start * 1000 // RATE

    def cut(self, ms: int) -> None:
        """The caller interrupted: what was sent but not played is not part of the call."""
        end = ms * RATE // 1000
        self._desk = [(start, audio[: max(0, end - start)]) for start, audio in self._desk if start < end]

    def save(self) -> None:
        parts = [self._caller, self._desk]
        length = max((start + len(audio) for side in parts for start, audio in side), default=0)
        if length <= 0:
            return
        sound = np.zeros((length, 2), np.float32)
        for channel, side in enumerate(parts):
            for start, audio in side:
                skip = max(0, -start)
                sound[start + skip : start + len(audio), channel] = audio[skip:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(self.path), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
