"""One spoken conversation: listening, answering, and stopping when the caller cuts in.

The text engine does not know it is on a voice line. This class feeds it finished utterances, says its answers sentence
by sentence, and reports back how much of each answer the caller really heard.

Messages to the client (JSON, each "speech" is followed by one binary message with 16-bit audio at 24 kHz):
    events, caption, speech {id, from, to, ms, last}, duck, unduck, stop
    hold {id, ms}        words to bridge a silence, also followed by their audio. They are no part of the answer
Messages from the client: binary 16-bit audio at 16 kHz, and JSON
    done {id}            everything up to sentence id was played
    stopped {id, ms}     playback stopped ms into sentence id
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import numpy as np
from starlette.websockets import WebSocketDisconnect

from ..engine import CallRemoved, Conversation, Event
from ..facts import plain
from . import HEAR_RATE, SAY_RATE, Ears, Mouth
from .listener import Heard, Listener
from .recording import Recording
from .speakable import sentences

log = logging.getLogger(__name__)

# Sounds people make to show they are listening. They do not take the turn.
_NODDING = {
    "uh",
    "huh",
    "uhhuh",
    "mhm",
    "mm",
    "mmhmm",
    "hmm",
    "hm",
    "ah",
    "oh",
    "okay",
    "ok",
    "yeah",
    "yep",
    "right",
    "sure",
}
CUTS_IN_AFTER_MS = 800  # speech this long is an interruption even before the first word is recognised
EAGER_MS = 1500  # "yeah" this close to the end of a question is the answer to it, not a sign of listening
AHEAD_SECONDS = 20  # a microphone cannot send sound faster than time passes; more than this is not one
MARGIN_MS = 150  # a word counts as heard only if this much was played after it

# Said once per answer when the model is slow, so that nobody talks to a silent line. A look at the calendar needs the
# model twice, and people expect to wait for it; anything else has to be slower before it is worth a word.
AT_THE_CALENDAR, ONE_MOMENT = "Let me look at the calendar.", "One moment, please."
HOLDING = (AT_THE_CALENDAR, ONE_MOMENT)
AFTER_A_TOOL, AFTER_NOTHING = 1.2, 2.5  # seconds since the caller's last sound


def only_nodding(text: str, unfinished: bool = False) -> bool:
    """Nothing but sounds of listening. In a live caption the last word may still be growing into one."""
    words = re.findall(r"[a-z]+", text.lower().replace("-", ""))
    if len(words) > 3 or not all(word in _NODDING for word in words[:-1]):
        return False
    return not words or words[-1] in _NODDING or (unfinished and any(n.startswith(words[-1]) for n in _NODDING))


@dataclass
class Sentence:
    id: int
    start: int  # characters of the answer
    end: int
    ms: float


class TooFast(Exception):
    """The client sends more sound than time has passed."""


class VoiceCall:
    def __init__(
        self,
        conversation: Conversation,
        ears: Ears,
        mouth: Mouth,
        send_json: Callable[[dict[str, Any]], Awaitable[None]],
        send_audio: Callable[[bytes], Awaitable[None]],
        recording: Recording | None = None,
        holding: dict[str, np.ndarray] | None = None,
    ) -> None:
        conversation.session.confirms_playback = True
        conversation.holding = self._hold
        self.conversation = conversation
        self.listener = Listener(ears)
        self.mouth = mouth
        self.send_json, self.send_audio = send_json, send_audio
        self.recording = recording
        # One thread each. Audio has to stay in order, and everything that touches the conversation (and through it the
        # database) has to happen one after the other.
        self._ear, self._mind, self._throat = (ThreadPoolExecutor(1) for _ in range(3))
        self._ids = 0
        self._sent: list[Sentence] = []
        self._all_sent = False
        self._done = 0
        self._speaking = False
        self._answering = False  # an answer is being worked out or said
        self._interruptible = True
        self._cut_off = False  # the caller stopped the desk with the words they are saying now
        self._answer = 0  # which answer is current; an older one stops talking when this moves on
        self._stopped: asyncio.Future[tuple[int, float]] | None = None
        self._tasks: set[asyncio.Task] = set()
        self._settling: asyncio.Task | None = None
        self._silence_began = 0.0
        self._began, self._received = time.perf_counter(), 0
        self._nod: tuple[float, Heard] | None = None
        self._holding = holding or {}  # the words of HOLDING, spoken in advance
        self._may_hold = False  # an answer is being worked out, and nothing was said to bridge the silence yet
        self._hold_until = 0.0
        self._ducked = False  # the client has turned the desk's voice down, because the caller began to speak
        self._pair = asyncio.Lock()  # audio follows its announcement at once, and nothing comes between the two
        self._loop: asyncio.AbstractEventLoop | None = None
        self._floor = asyncio.Event()  # set while the caller is not talking
        self._floor.set()

    # --- in ----------------------------------------------------------------------------------------------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._spawn(self._respond(self.conversation.start))

    async def audio(self, data: bytes) -> None:
        """A piece of the caller's audio, as it arrives."""
        samples = np.frombuffer(data[: len(data) // 2 * 2], "<i2").astype(np.float32) / 32768
        self._received += len(samples)
        if self.conversation.removed:
            raise CallRemoved
        if self._received / HEAR_RATE > time.perf_counter() - self._began + AHEAD_SECONDS:
            raise TooFast
        if self.recording:
            self.recording.caller(self.conversation.elapsed_ms(), samples)
        for heard in await asyncio.get_running_loop().run_in_executor(self._ear, self.listener.feed, samples):
            await self._on(heard)

    async def typed(self, text: str) -> None:
        """The caller wrote instead of speaking."""
        if text.strip() and self.conversation.session.state == "active":
            self._silence_began = time.perf_counter()
            await self._cut()
            self._spawn(self._respond(self.conversation.turn, Heard("end", text)))

    async def message(self, message: dict[str, Any]) -> None:
        """What the client says about playback. It is not trusted with more than what was really sent."""
        kind, number = message.get("type"), message.get("id")
        if not isinstance(number, int):
            return
        if kind == "done":
            self._done = number
            await self._finished_speaking()
        elif kind == "stopped" and self._stopped and not self._stopped.done():
            ms = message.get("ms")
            self._stopped.set_result((number, min(ms, 1e9) if isinstance(ms, int | float) else 0))

    async def close(self, record: bool = True) -> None:
        self.conversation.give_up()
        for task in list(self._tasks):
            task.cancel()
        self._ear.shutdown(wait=False, cancel_futures=True)
        self._throat.shutdown(wait=False, cancel_futures=True)
        # A tool that has started finishes; then the record is closed. This holds up every other call, so it has to be
        # short: an answer of the model is not waited for (see give_up).
        self._mind.shutdown(wait=True)
        if record:
            with suppress(CallRemoved):
                self.conversation.hang_up()
            if self.recording and not self.conversation.removed:
                self.recording.save()

    # --- turn taking -------------------------------------------------------------------------------------------

    def _spawn(self, work) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _think(self, step: Callable[..., list[Event]], *args: Any, **more: Any) -> list[Event]:
        """Run a step of the conversation. The client hears of everything the moment it happens: a model can take
        seconds, and what the caller said or what was looked up should not wait for the answer. It is reported even if
        nobody waits for the answer any more.
        """
        loop, news = asyncio.get_running_loop(), asyncio.Queue()

        def run() -> list[Event]:
            self.conversation.tell = lambda event: loop.call_soon_threadsafe(news.put_nowait, event)
            return step(*args, **more)

        running = loop.run_in_executor(self._mind, run)
        running.add_done_callback(lambda _: news.put_nowait(None))  # comes after everything the step has told
        while (event := await news.get()) is not None:
            await self.send_json({"type": "events", "events": [event]})
        try:
            return await running
        except CallRemoved:
            return []

    async def _finished_speaking(self) -> None:
        if self._speaking and self._all_sent and self._sent and self._done == self._sent[-1].id:
            self._speaking = self._answering = False
            await self._think(self.conversation.played, None)
            nod, self._nod = self._nod, None
            if nod and time.perf_counter() - nod[0] < EAGER_MS / 1000 and self.conversation.session.state == "active":
                self._spawn(self._respond(self.conversation.turn, nod[1]))

    async def _on(self, heard: Heard) -> None:
        if heard.type == "start":
            self._floor.clear()
            self._cut_off = False
        if heard.type == "end":
            self._floor.set()
            self._silence_began = time.perf_counter() - (heard.silence_ms + heard.recognised_ms) / 1000
        if self.conversation.session.state != "active" or (self._speaking and not self._interruptible):
            if heard.type == "end":
                await self._duck(False)  # the last words of a call are not said quietly either
            return  # a safety text is said to the end
        if heard.type == "start":
            if self._speaking or self._bridging():
                await self._duck(True)
        elif heard.type == "words":
            await self.send_json({"type": "caption", "text": heard.text})
            if only_nodding(heard.text, unfinished=True) and heard.speech_ms <= CUTS_IN_AFTER_MS:
                pass
            elif self._speaking:
                await self._cut()
                self._cut_off = True
            elif self._bridging():
                await self._stop_playing()  # the answer that is being worked out waits until they have finished
        elif heard.text and not (self._answering and only_nodding(heard.text)):
            self.conversation.overheard(heard.text, *heard.others)
            await self._cut()
            await self._duck(False)
            await self.send_json({"type": "caption", "text": ""})
            self._spawn(self._respond(self.conversation.turn, heard))
        elif self._cut_off and not heard.text:
            await self.send_json({"type": "caption", "text": ""})
            self._spawn(self._respond(self.conversation.pardon))
        else:
            if heard.text and self._speaking:
                self._nod = (time.perf_counter(), heard)
            await self.send_json({"type": "caption", "text": ""})
            await self._duck(False)

    def _bridging(self) -> bool:
        """The words that fill a silence are being played."""
        return time.perf_counter() < self._hold_until

    async def _duck(self, down: bool) -> None:
        """Turn the desk's voice down while the caller may be starting to speak, and up again afterwards.

        It has to come up again whatever happens next. The desk may have finished its sentence in the meantime, and
        then nothing is stopped: without this, the next answer would be played at a quarter of the volume.
        """
        if down != self._ducked:
            self._ducked = down
            await self.send_json({"type": "duck" if down else "unduck"})

    async def _cut(self) -> None:
        """Stop talking, and find out how much was heard."""
        self._answer += 1
        if not self._speaking:
            if self._bridging():
                await self._stop_playing()
            return
        self._speaking = self._answering = False  # from here on "okay" is an answer again
        self._stopped = asyncio.get_running_loop().create_future()
        await self._stop_playing()
        self._settling = self._spawn(self._settle(self._stopped, list(self._sent)))

    async def _stop_playing(self) -> None:
        self._hold_until = 0.0
        async with self._pair:  # a sentence that is being sent arrives whole first, and is stopped with the rest
            self._ducked = False  # the client turns the sound up again when it stops
            await self.send_json({"type": "stop"})
        if self.recording:
            self.recording.cut(self.conversation.elapsed_ms())

    async def _settle(self, stopped: asyncio.Future[tuple[int, float]], sent: list[Sentence]) -> None:
        try:
            number, ms = await asyncio.wait_for(stopped, 1.0)
        except TimeoutError:
            number, ms = 0, 0.0  # no answer: assume that nothing was heard
        try:
            await self._think(self.conversation.played, characters_heard(sent, number, ms))
        except Exception:  # the next turn then takes it that nothing was heard. Later answers do not depend on this
            log.exception("what the caller heard could not be noted")

    # --- out ---------------------------------------------------------------------------------------------------

    def _hold(self, tool: str | None) -> str | None:
        """The model is still thinking. Asked by the conversation, on its thread: what is the caller told meanwhile?"""
        words = AT_THE_CALENDAR if tool == "find_slots" else ONE_MOMENT
        waited = time.perf_counter() - self._silence_began
        if waited < (AFTER_A_TOOL if tool else AFTER_NOTHING) or words not in self._holding:
            return None
        if not self._may_hold or not self._floor.is_set():
            return None
        self._may_hold = False
        self._loop.call_soon_threadsafe(self._spawn, self._say_meanwhile(words, self._answer))
        return words

    async def _say_meanwhile(self, words: str, mine: int) -> None:
        async with self._pair:
            if mine != self._answer or self._speaking:
                return  # the caller has gone on talking, or the answer is there after all
            audio = self._holding[words]
            self._ids += 1
            ms = len(audio) / SAY_RATE * 1000
            self._hold_until = time.perf_counter() + ms / 1000
            if self.recording:
                self.recording.desk(self.conversation.elapsed_ms(), audio, first=True)
            with suppress(WebSocketDisconnect, RuntimeError):  # the caller hung up
                await self.send_json({"type": "hold", "id": self._ids, "ms": round(ms)})
                await self._send_sound(audio)

    async def _send_sound(self, audio: np.ndarray) -> None:
        await self.send_audio((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())

    async def _respond(self, step: Callable[..., list[Event]], heard: Heard | None = None) -> None:
        try:
            await self._answer_with(step, heard)
        except Exception as error:
            gone = isinstance(error, (WebSocketDisconnect, RuntimeError))  # the caller hung up while we were sending
            log.warning("an answer was lost: %r", error, exc_info=not gone)
            self._speaking = self._answering = False  # what the caller says next starts a new one

    async def _answer_with(self, step: Callable[..., list[Event]], heard: Heard | None) -> None:
        self._answer += 1
        mine = self._answer
        self._answering = True
        if self._settling:
            await self._settling  # what was heard has to be known before the caller's next words count
        began = time.perf_counter()
        if heard and heard.speech_ms:
            ago = heard.speech_ms + heard.silence_ms + heard.recognised_ms
            at = max(0, self.conversation.elapsed_ms() - round(ago))
            await self._think(self.conversation.note, "spoke", at=at, ms=heard.speech_ms)
        self._may_hold, self._hold_until = True, 0.0
        events = await self._think(step, *([heard.text, heard.others] if heard else []))
        self._may_hold, decided = False, time.perf_counter()
        answer = next((e for e in events if e["type"] == "agent"), None)
        if mine != self._answer and not (answer and not answer["interruptible"]):
            return  # the caller has gone on talking; only a safety text is said anyway
        if answer is None:
            self._answering = False
            return
        mine = self._answer
        self._interruptible = answer["interruptible"]
        self._nod = None
        text = plain(answer["segments"])
        self._sent, self._all_sent, spans = [], False, sentences(text)
        for index, (start, end) in enumerate(spans):
            try:
                audio = await asyncio.get_running_loop().run_in_executor(self._throat, self.mouth.say, text[start:end])
            except Exception:  # better a sentence short than no word of a safety text at all
                log.exception("a sentence could not be spoken")
                audio = np.zeros(SAY_RATE // 10, np.float32)
            if index == 0 and self._interruptible:
                await self._floor.wait()  # never start over somebody who is talking
            if mine != self._answer and self._interruptible:
                return
            async with self._pair:
                self._ids += 1
                sentence = Sentence(self._ids, start, end, len(audio) / SAY_RATE * 1000)
                self._sent.append(sentence)
                self._speaking = True
                self._all_sent = index == len(spans) - 1
                at = self.conversation.elapsed_ms()
                if self.recording:  # what bridged the silence is said to its end first
                    at = self.recording.desk(at, audio, first=index == 0 and not self._hold_until)
                speech = {"id": sentence.id, "from": start, "to": end, "ms": round(sentence.ms), "last": self._all_sent}
                await self.send_json({"type": "speech", **speech})
                await self._send_sound(audio)
            await self._think(self.conversation.note, "spoken", at=at, **speech)
            if index == 0 and heard:
                now = max(time.perf_counter(), self._hold_until)
                timing = {
                    "total": now - self._silence_began,  # from their last sound to our first
                    "waiting": heard.silence_ms / 1000,
                    "hearing": heard.recognised_ms / 1000,
                    "thinking": decided - began,
                    "speaking": now - decided,
                }
                await self._think(self.conversation.note, "timing", **{k: round(v * 1000) for k, v in timing.items()})
        await self._finished_speaking()


def characters_heard(sent: list[Sentence], number: int, ms: float) -> int:
    """How far into the answer the caller got. Within a sentence, sounds are taken to be spread evenly."""
    for sentence in sent:
        if sentence.id == number:
            share = min(1.0, max(0.0, ms - MARGIN_MS) / max(1.0, sentence.ms))  # NaN becomes 0
            return sentence.start + int(share * (sentence.end - sentence.start))
    return 0
