"""How long a caller waits, measured from outside: their last sound to the desk's first, and cutting in to silence.

    python -m evals.latency --runs 3        # writes evals/results/latency.json

It starts its own server with a fresh database and the offline stand-in, then holds the demo calls over the voice
WebSocket in real time. A real language model comes on top, and so do the network and the sound card. The numbers depend
on the processor, which is recorded with them.

Other programs on the machine make the answers slower. A call during which they took more than a tenth of the processor
is thrown away, whatever its times were, and held again.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np

from frontdesk.scenes import SCENES

from .caller import ring

HERE = Path(__file__).parent
OTHERS = 0.10  # share of the processor that other programs may take during a call


def processor() -> str:
    try:
        lines = Path("/proc/cpuinfo").read_text().splitlines()
        return next(line.split(":", 1)[1].strip() for line in lines if line.startswith("model name"))
    except (OSError, StopIteration):
        return platform.processor() or platform.machine()


def spread(values: list[float]) -> dict[str, int]:
    if not values:
        return {"count": 0}
    p50, p95 = np.percentile(values, [50, 95])
    return {"count": len(values), "p50_ms": round(p50), "p95_ms": round(p95), "max_ms": round(max(values))}


class Machine:
    """Holds calls, and holds one again if the rest of the machine was busy meanwhile. Needs Linux to notice."""

    def __init__(self, server: int) -> None:
        self.server, self.shares, self.repeated = server, [], 0
        self.can_tell = Path("/proc/stat").exists()

    def _used(self) -> tuple[int, int]:
        """Clock ticks since the start: all there were, and those taken by programs that are not ours."""
        ticks = [int(n) for n in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
        ours = 0
        for pid in (self.server, os.getpid()):
            ours += sum(map(int, Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[11:13]))
        return sum(ticks), sum(ticks) - ticks[3] - ticks[4] - ours  # without idle and waiting for the disk

    async def _share(self, work) -> tuple[float, object]:
        total, others = self._used()
        done = await work
        total_after, others_after = self._used()
        return max(0.0, (others_after - others) / (total_after - total)), done

    async def ring(self, *call, **options):
        if not self.can_tell:
            return await ring(*call, **options)
        for _ in range(20):
            share, result = await self._share(ring(*call, **options))
            if share <= OTHERS:
                self.shares.append(share)
                return result
            self.repeated += 1
            print(f"  others took {share:.0%} of the processor, this call is held again", flush=True)
            for _ in range(60):
                if (await self._share(asyncio.sleep(10)))[0] <= OTHERS:
                    break
        sys.exit("the machine is too busy to measure anything")


async def measure(base: str, runs: int, machine: Machine) -> dict:
    delays, stops, parts = [], [], {}
    missed: list[str] = []
    for run in range(runs):
        for scene in SCENES.values():
            if scene.channel == "web_chat":
                continue
            cut_in = {scene.cuts_in} if scene.cuts_in is not None else set()
            result = await machine.ring(base, scene.id, list(scene.lines), cut_in=cut_in)
            for turn in result.turns:
                if turn.delay_ms is None:
                    missed.append(f"{scene.id}: {turn.said}")
                else:
                    delays.append(turn.delay_ms)
                for name, ms in turn.parts.items():
                    parts.setdefault(name, []).append(ms)
            stops += result.stops
            print(f"run {run + 1}/{runs} {scene.id}: {[round(t.delay_ms or -1) for t in result.turns]}", flush=True)
        for _ in range(3):  # a caller who never lets the desk finish
            result = await machine.ring(base, "price", list(SCENES["price"].lines), cut_in={0, 1, 2})
            stops += result.stops
        print(f"run {run + 1}/{runs} cutting in: {[round(ms) for ms in stops]}", flush=True)
    return {
        "processor": processor(),
        "threads": os.cpu_count(),
        "model": "offline stand-in (no language model)",
        "other_programs": {
            "most_they_took_during_a_call": round(max(machine.shares), 3) if machine.shares else None,
            "calls_held_again_because_of_them": machine.repeated if machine.can_tell else None,
        },
        "last_sound_to_first_answer": spread(delays),
        "inside_the_server": {name: spread(values) for name, values in parts.items()},
        "cutting_in_to_stop": spread(stops),
        "turns_without_an_answer": missed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--port", type=int, default=8243)
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    with tempfile.TemporaryDirectory() as folder:
        settings = {"PORT": str(args.port), "DATABASE_PATH": f"{folder}/desk.db", "LLM_PROVIDER": "offline"}
        server = subprocess.Popen([sys.executable, "-m", "frontdesk"], env={**os.environ, **settings})
        try:
            for _ in range(240):
                try:
                    desk = json.load(urllib.request.urlopen(f"{base}/api/desk"))
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                sys.exit("the server did not start")
            if not desk["voice"]:
                sys.exit("voice is off: install requirements-voice.txt and run scripts/download_models.py")
            results = asyncio.run(measure(base, args.runs, Machine(server.pid)))
        finally:
            server.terminate()
            server.wait(20)
    out = HERE / "results" / "latency.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=1) + "\n")
    print(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
