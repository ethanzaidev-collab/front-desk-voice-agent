"""Turns a stream of audio into utterances: when somebody starts, what they say so far, and when they are done.

Silence alone is a bad sign that a turn is over: people pause in the middle of an address. So a short silence only asks
the turn model, and a long one ends the turn whatever the model thinks.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from . import FRAME, HEAR_RATE, Ears

FRAME_MS = FRAME * 1000 / HEAR_RATE
SPEECH = 0.5
STARTS_AFTER = 3  # frames of speech in a row, about 100 ms: a click is not a word
ASKS_AFTER = 7  # frames of silence, about 220 ms, before the turn model is asked
ASKS_AGAIN = 6  # and again every 190 ms
ENDS_AFTER = 44  # 1.4 s of silence ends any turn
SHORT = 32  # up to a second of speech, "No" or a first name: the turn model is unsure about these,
SHORT_ENDS_AFTER = 22  # so 700 ms of silence are enough. If they go on, the answer waits (see call.py)
PRE_ROLL = 10  # frames kept from before the start, so that the first sound is not cut off
MAX_SECONDS = 30


@dataclass(frozen=True)
class Heard:
    type: str  # start, words, end
    text: str = ""
    others: tuple[str, ...] = ()  # what a second recogniser heard
    speech_ms: int = 0  # how long they have been speaking
    silence_ms: int = 0  # between their last sound and this event
    recognised_ms: float = 0


class Listener:
    def __init__(self, ears: Ears) -> None:
        self.ears = ears
        self.detect = ears.speech()
        self._rest = np.zeros(0, np.float32)
        self._before: deque[np.ndarray] = deque(maxlen=PRE_ROLL)
        self._reset()

    def _reset(self) -> None:
        self.speaking = False
        self._loud = self._quiet = 0
        self._frames: list[np.ndarray] = []
        self._fresh: list[np.ndarray] = []
        self._transcript = None
        self._words = ""

    def feed(self, audio: np.ndarray) -> list[Heard]:
        audio = np.concatenate([self._rest, audio])
        whole = len(audio) // FRAME * FRAME
        self._rest = audio[whole:]
        events: list[Heard] = []
        for i in range(0, whole, FRAME):
            events += self._frame(audio[i : i + FRAME])
        if self.speaking and self._fresh:
            words = self._transcript.feed(np.concatenate(self._fresh))
            self._fresh = []
            if words != self._words:
                self._words = words
                events.append(Heard("words", words, speech_ms=self._speech_ms()))
        return events

    def _speech_ms(self) -> int:
        return int((len(self._frames) - self._quiet) * FRAME_MS)

    def _frame(self, frame: np.ndarray) -> list[Heard]:
        loud = self.detect(frame) >= SPEECH
        if not self.speaking:
            self._before.append(frame)
            self._loud = self._loud + 1 if loud else 0
            if self._loud < STARTS_AFTER:
                return []
            self.speaking = True
            self._frames = list(self._before)
            self._fresh = list(self._before)
            self._before.clear()
            self._transcript = self.ears.listen()
            return [Heard("start")]
        self._frames.append(frame)
        self._fresh.append(frame)
        self._quiet = 0 if loud else self._quiet + 1
        if len(self._frames) * FRAME >= MAX_SECONDS * HEAR_RATE or self._over():
            return [self._end()]
        return []

    def _over(self) -> bool:
        spoken = len(self._frames) - self._quiet - PRE_ROLL
        if self._quiet >= (SHORT_ENDS_AFTER if spoken <= SHORT else ENDS_AFTER):
            return True
        if self._quiet < ASKS_AFTER or (self._quiet - ASKS_AFTER) % ASKS_AGAIN:
            return False
        return self.ears.finished(np.concatenate(self._frames)) >= 0.5

    def _end(self) -> Heard:
        import time

        began = time.perf_counter()
        texts = [text for text in self._transcript.finish(np.concatenate(self._frames)) if text]
        heard = Heard(
            "end",
            texts[0] if texts else "",
            tuple(texts[1:]),
            speech_ms=self._speech_ms(),
            silence_ms=int(self._quiet * FRAME_MS),
            recognised_ms=(time.perf_counter() - began) * 1000,
        )
        self._reset()
        return heard
