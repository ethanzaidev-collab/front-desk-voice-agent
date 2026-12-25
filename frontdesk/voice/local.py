"""Speech on this machine: open models, CPU only, no key, and no audio leaves the computer.

    hearing   Nemotron Speech Streaming 0.6B, which writes along while the caller speaks, and Moonshine Base, which
              hears the finished utterance. Nemotron makes fewer mistakes in sentences but often misses a single
              word: "No", or a shout of "Fire!". So Moonshine decides short answers, and both are searched for
              emergencies.
    speaking  Kokoro 82M
    turns     Silero VAD for "is somebody speaking", Smart Turn v3 for "are they done"

The models come from scripts/download_models.py. This module imports its libraries only when voice is used, so the
text demo needs neither.
"""

from __future__ import annotations

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import cached_property, lru_cache
from pathlib import Path

import numpy as np

from ..config import ROOT, Business
from . import HEAR_RATE, SAY_RATE
from .speakable import Pronouncer, in_words, load_dictionary

MODELS = Path(os.environ.get("MODELS_PATH") or ROOT / "models")
NEEDED = [
    "nemotron/encoder.int8.onnx",
    "moonshine/encoder_model.ort",
    "kokoro/model.onnx",
    "silero-vad/onnx/model.onnx",
    "smart-turn/smart-turn-v3.2-cpu.onnx",
]
# Voices of the Kokoro model by number. The desk uses the one its author grades highest. Voices named after
# the voices of OpenAI's or Google's products (alloy, sky, kore, fenrir and so on) are left out on purpose.
VOICES = {"desk": 3, "tom": 16, "maria": 21, "stranger": 9, "owner": 26, "visitor": 2}


def available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return all((MODELS / name).is_file() for name in NEEDED)


def _session(path: Path):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


# --- turn taking ----------------------------------------------------------------------------------------------------


class SileroDetector:
    """Voice activity, one 32 ms frame at a time. Holds the state of one listener."""

    CONTEXT = 64

    def __init__(self, session) -> None:
        self.session = session
        self.state = np.zeros((2, 1, 128), np.float32)
        self.context = np.zeros(self.CONTEXT, np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        audio = np.concatenate([self.context, frame])[None]
        out, self.state = self.session.run(
            None, {"input": audio, "state": self.state, "sr": np.array(HEAR_RATE, np.int64)}
        )
        self.context = frame[-self.CONTEXT :]
        return float(out[0, 0])


@lru_cache(maxsize=1)
def _mel_filters() -> np.ndarray:
    """80 triangular filters on the Slaney mel scale, as Whisper uses them."""

    def to_mel(hz: np.ndarray) -> np.ndarray:
        high = 15 + np.log(np.maximum(hz, 1e-9) / 1000) * 27 / np.log(6.4)
        return np.where(hz >= 1000, high, hz * 3 / 200)

    def to_hz(mel: np.ndarray) -> np.ndarray:
        return np.where(mel >= 15, 1000 * np.exp(np.log(6.4) / 27 * (mel - 15)), mel * 200 / 3)

    edges = to_hz(np.linspace(to_mel(np.array(0.0)), to_mel(np.array(8000.0)), 82))
    bins = np.linspace(0, HEAR_RATE / 2, 201)
    rising = (bins[None] - edges[:-2, None]) / (edges[1:-1] - edges[:-2])[:, None]
    falling = (edges[2:, None] - bins[None]) / (edges[2:] - edges[1:-1])[:, None]
    return np.maximum(0, np.minimum(rising, falling)) * (2 / (edges[2:] - edges[:-2]))[:, None]


def whisper_features(audio: np.ndarray) -> np.ndarray:
    """The last eight seconds as the log-mel picture Smart Turn was trained on: 80 bands, 800 steps."""
    length = 8 * HEAR_RATE
    audio = audio[-length:].astype(np.float64)
    audio = np.pad(audio, (length - len(audio), 0))
    audio = (audio - audio.mean()) / np.sqrt(audio.var() + 1e-7)
    padded = np.pad(audio, 200, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, 400)[::160][:800]
    window = np.hanning(401)[:-1]
    power = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
    mel = np.log10(np.maximum(_mel_filters() @ power.T, 1e-10))
    return ((np.maximum(mel, mel.max() - 8) + 4) / 4).astype(np.float32)


class LocalEars:
    def __init__(self, threads: int = 4) -> None:
        self.threads = threads
        self.second = ThreadPoolExecutor(1)  # Moonshine listens while Nemotron finishes

    @cached_property
    def _vad(self):
        return _session(MODELS / "silero-vad/onnx/model.onnx")

    @cached_property
    def _turn(self):
        return _session(MODELS / "smart-turn/smart-turn-v3.2-cpu.onnx")

    @cached_property
    def _streaming(self):
        import sherpa_onnx

        folder = MODELS / "nemotron"
        return sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(folder / "tokens.txt"),
            encoder=str(folder / "encoder.int8.onnx"),
            decoder=str(folder / "decoder.int8.onnx"),
            joiner=str(folder / "joiner.int8.onnx"),
            num_threads=self.threads,
        )

    @cached_property
    def _moonshine(self):
        import sherpa_onnx

        folder = MODELS / "moonshine"
        return sherpa_onnx.OfflineRecognizer.from_moonshine_v2(
            encoder=str(folder / "encoder_model.ort"),
            decoder=str(folder / "decoder_model_merged.ort"),
            tokens=str(folder / "tokens.txt"),
            num_threads=self.threads,
        )

    def warm_up(self) -> None:
        silence = np.zeros(HEAR_RATE, np.float32)
        self.speech()(silence[:512])
        self.finished(silence)
        self.listen().finish(silence)

    def speech(self) -> SileroDetector:
        return SileroDetector(self._vad)

    def finished(self, audio: np.ndarray) -> float:
        return float(self._turn.run(None, {"input_features": whisper_features(audio)[None]})[0][0, 0])

    def listen(self) -> LocalTranscript:
        return LocalTranscript(self)

    def recognise(self, audio: np.ndarray) -> str:
        stream = self._moonshine.create_stream()
        stream.accept_waveform(HEAR_RATE, audio)
        self._moonshine.decode_stream(stream)
        return stream.result.text.strip()


class LocalTranscript:
    FLUSH = HEAR_RATE * 32 // 100  # 320 ms of silence pushes the last words out, mostly
    SHORT = HEAR_RATE * 16 // 10  # up to a second of speech, with the silence around it

    def __init__(self, ears: LocalEars) -> None:
        self.ears = ears
        self.recogniser = ears._streaming
        self.stream = self.recogniser.create_stream()

    def feed(self, audio: np.ndarray) -> str:
        self.stream.accept_waveform(HEAR_RATE, audio)
        while self.recogniser.is_ready(self.stream):
            self.recogniser.decode_stream(self.stream)
        return self.recogniser.get_result(self.stream).strip()

    def finish(self, audio: np.ndarray) -> list[str]:
        waiting = self.ears.second.submit(self.ears.recognise, audio)
        silence = np.zeros(self.FLUSH, np.float32)
        streamed, whole = self.feed(silence), waiting.result()
        short = len(audio) <= self.SHORT
        if not whole if short else looks_cut(streamed, whole):  # about one utterance in ten
            streamed = self.feed(silence)
        self.heard = {"nemotron": streamed, "moonshine": whole}
        return [whole, streamed] if short and not adds_an_s(streamed, whole) else [streamed, whole]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z]+", in_words(text).lower().replace("'", ""))


def looks_cut(streamed: str, whole: str) -> bool:
    """Nemotron can swallow the end of the last word, or all of it: "Do you come out to Millra". Moonshine tells."""
    a, b = _words(streamed), _words(whole)
    if not a or len(b) > len(a):
        return bool(b)
    return bool(b) and b[-1] != a[-1] and b[-1].startswith(a[-1]) and b[-1] != a[-1] + "s"


def adds_an_s(streamed: str, whole: str) -> bool:
    """Moonshine likes to end on one: "Quarry Hills", "That one's"."""
    return bool(streamed) and "".join(_words(whole)) == "".join(_words(streamed)) + "s"


# --- speaking -------------------------------------------------------------------------------------------------------


class LocalMouth:
    def __init__(self, business: Business, threads: int = 8) -> None:
        self.threads = threads
        self.words = Pronouncer(load_dictionary(MODELS / "kokoro/lexicon-us-en.txt"), business.pronunciations)
        self._lock = threading.Lock()

    @cached_property
    def _tts(self):
        import sherpa_onnx

        folder = MODELS / "kokoro"
        kokoro = sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=str(folder / "model.onnx"),
            voices=str(folder / "voices.bin"),
            tokens=str(folder / "tokens.txt"),
            lexicon=str(folder / "lexicon-us-en.txt"),
        )
        model = sherpa_onnx.OfflineTtsModelConfig(kokoro=kokoro, num_threads=self.threads)
        return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model))

    def warm_up(self) -> None:
        self.say("Hello.")

    def missing(self, text: str) -> list[str]:
        return self.words.missing(text)

    def say(self, text: str, voice: str | int = "desk") -> np.ndarray:
        """`voice` is a name from VOICES, or the number of any other voice of the model."""
        import sherpa_onnx

        config = sherpa_onnx.GenerationConfig()
        config.sid = VOICES[voice] if isinstance(voice, str) else voice
        config.phoneme_codepoints = [[ord(c) for c in self.words.sounds(text)]]
        with self._lock:
            audio = self._tts.generate("", config)
        assert audio.sample_rate == SAY_RATE
        return np.asarray(audio.samples, np.float32)
