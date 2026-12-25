"""Voice as a shell around the text engine. Every part sits behind an interface, so one can be swapped for a cloud API.

All audio inside the program is mono float32 between -1 and 1. Listening runs at 16 kHz, speaking at 24 kHz.
"""

from __future__ import annotations

from typing import Protocol

import numpy as np

HEAR_RATE = 16_000
SAY_RATE = 24_000
FRAME = 512  # samples the voice detector looks at: 32 ms


class Transcript(Protocol):
    """One utterance on its way in."""

    def feed(self, audio: np.ndarray) -> str:
        """More audio. Returns the words so far, for the live caption."""

    def finish(self, audio: np.ndarray) -> list[str]:
        """The utterance is over; `audio` is all of it. Returns the final words, and after them what a second
        recogniser made of it, if there is one. Emergencies are looked for in all of them."""


class Ears(Protocol):
    """Speech recognition and turn taking."""

    def speech(self) -> VoiceDetector: ...
    def listen(self) -> Transcript: ...
    def finished(self, audio: np.ndarray) -> float:
        """How likely it is that the speaker is done and not just pausing, from 0 to 1."""


class VoiceDetector(Protocol):
    def __call__(self, frame: np.ndarray) -> float:
        """How likely it is that somebody speaks in these 512 samples."""


class Mouth(Protocol):
    """Speech synthesis."""

    def missing(self, text: str) -> list[str]:
        """Words it cannot say. The desk does not speak a sentence that has any."""

    def say(self, text: str, voice: str = "desk") -> np.ndarray: ...
