"""One picture per caption, on one sheet, to look at before the film is built.

python tools/demo/sheet.py takes/take1
"""

import json
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

take = Path(sys.argv[1])
data = json.loads((take / "take.json").read_text())
frames, captions = data["frames"], data["captions"]
ends = [c["at"] for c in captions[1:]] + [frames[-1]["t"]]


def frame_at(t: float) -> Path:
    return take / "frames" / max((f for f in frames if f["t"] <= t), key=lambda f: f["t"])["file"]


picks = [frame_at(end - 0.15) for end in ends]  # by the end of a caption, what it is about is on the screen
(take / "sheet.txt").write_text(
    "ffconcat version 1.0\n" + "".join(f"file '{p.resolve()}'\nduration 1\n" for p in picks)
)
command = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0"]
command += ["-i", str(take / "sheet.txt"), "-vf", f"crop=1920:1080:0:0,scale=960:540,tile=3x{-(-len(picks) // 3)}"]
subprocess.run([*command, "-frames:v", "1", "-q:v", "3", str(take / "sheet.jpg")], check=True)
print(take / "sheet.jpg", [p.name for p in picks])
