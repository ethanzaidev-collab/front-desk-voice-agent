"""Turn a take into docs/demo.mp4, with the sound the page played.

    python tools/demo/build.py takes/take1 docs/demo.mp4

Everything runs at the speed it happened. The one edit: when the language model takes longer than SLOW seconds, the
middle of that silence is taken out, of the picture and of the sound alike.
"""

import json
import subprocess
import sys
import wave
from array import array
from pathlib import Path

import imageio_ffmpeg

SLOW, KEEP = 1.2, 0.8  # seconds

take, out = Path(sys.argv[1]), Path(sys.argv[2])
out.parent.mkdir(parents=True, exist_ok=True)
data = json.loads((take / "take.json").read_text())
frames, sound = data["frames"], data["sound"]
start, end = frames[0]["t"], frames[-1]["t"]
cuts = [(w["from"] + KEEP / 2, w["to"] - KEEP / 2) for w in data["waits"] if w["to"] - w["from"] > SLOW]
assert bool(cuts) == bool(data["shortened"]), "the end card says something else about the waits"


def film(t: float) -> float:
    """When this moment is seen in the film."""
    return t - start - sum(max(0.0, min(t, b) - a) for a, b in cuts)


# The sound is one unbroken strip. Its place on the clock comes from the block that arrived with the least delay. The
# audio clock is read once per 256 samples, so a block may claim to be that much early or late.
rate, size = sound[0]["rate"], 4096
off = [block["end"] - sound[0]["end"] - i * size for i, block in enumerate(sound)]
assert max(map(abs, off)) <= 256, f"sound was lost: {off}"
begins = min(block["at"] - i * size / rate for i, block in enumerate(sound)) - size / rate
late = max(block["at"] - (i + 1) * size / rate - begins for i, block in enumerate(sound))
pcm = array("h", (take / "sound.pcm").read_bytes())
assert len(pcm) == len(sound) * size
print(f"sound: {len(sound)} blocks without a gap, delivered at most {late * 1000:.0f} ms late")
before = round((begins - start) * rate)
track = array("h", bytes(2 * before)) + pcm
track.extend([0] * (round((end - start) * rate) - len(track)))
for a, b in reversed(cuts):
    a, b = round((a - start) * rate), round((b - start) * rate)
    assert max(map(abs, track[a:b])) < 400, "somebody speaks in a stretch that would be cut"
    del track[a:b]
del track[round(film(end) * rate) :]
with wave.open(str(take / "sound.wav"), "wb") as w:
    w.setparams((1, 2, rate, 0, "NONE", ""))
    w.writeframes(track.tobytes())

lines = ["ffconcat version 1.0"]
for this, following in zip(frames, frames[1:], strict=False):
    span = film(following["t"]) - film(this["t"])
    if span > 0:
        lines += [f"file '{(take / 'frames' / this['file']).resolve()}'", f"duration {span:.4f}"]
lines.append(f"file '{(take / 'frames' / frames[-1]['file']).resolve()}'")
(take / "list.txt").write_text("\n".join(lines) + "\n")
print(f"recorded {end - start:.1f} s, film {film(end):.1f} s, {len(cuts)} waits shortened")

command = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error"]
command += ["-f", "concat", "-safe", "0", "-i", str(take / "list.txt"), "-i", str(take / "sound.wav")]
command += ["-t", f"{film(end):.3f}"]
command += [
    "-vf",
    "fps=30,crop=1920:1080:0:0,scale=1920:1080:in_color_matrix=bt601:out_color_matrix=bt709:in_range=pc:out_range=tv,format=yuv420p",
]
command += ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
command += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-movflags", "+faststart"]
command += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000", "-c:a", "aac", "-b:a", "128k", str(out)]
subprocess.run(command, check=True)
print(out, f"{out.stat().st_size / 1e6:.1f} MB")
