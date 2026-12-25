"""Download the local speech models into models/. Needed for voice only; the text demo runs without them.

    python scripts/download_models.py            # everything in models.lock.json (about 1.2 GB)
    python scripts/download_models.py --list     # show what would be fetched, and stop
    python scripts/download_models.py --check    # re-verify the files on disk

Every file is pinned to a repository revision and a SHA-256. A file that does not match is deleted, not used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "models.lock.json"
MODELS = ROOT / "models"
CHUNK = 1 << 20


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def target_of(model: str, name: str) -> Path:
    """Where a file goes. The lock file is trusted, but a path that leaves models/ is still refused."""
    path = (MODELS / model / name).resolve()
    if not path.is_relative_to(MODELS.resolve()):
        raise SystemExit(f"refusing to write outside models/: {name}")
    return path


def fetch(job: tuple[str, dict, dict]) -> str | None:
    """Fetch one file. Returns an error message, or None when the file is in place and verified."""
    model, spec, entry = job
    path = target_of(model, entry["path"])
    if path.exists() and path.stat().st_size == entry["size"] and sha256(path) == entry["sha256"]:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{urllib.parse.quote(entry['path'])}"
    partial = path.with_name(path.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:
            while block := response.read(CHUNK):
                out.write(block)
    except OSError as error:
        partial.unlink(missing_ok=True)
        return f"{model}/{entry['path']}: {error}"
    if sha256(partial) != entry["sha256"]:
        partial.unlink()
        return f"{model}/{entry['path']}: checksum mismatch, deleted"
    partial.replace(path)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    lock = json.loads(LOCK.read_text())

    for model, spec in lock.items():
        size = sum(f["size"] for f in spec["files"]) / 1e6
        print(f"{model:<12} {size:7.1f} MB  {spec['repo']}@{spec['revision'][:10]}  ({spec['license']})")
    if args.list:
        return 0

    jobs = [(model, spec, entry) for model, spec in lock.items() for entry in spec["files"]]
    if args.check:
        bad = [
            f"{m}/{e['path']}"
            for m, _, e in jobs
            if not target_of(m, e["path"]).exists() or sha256(target_of(m, e["path"])) != e["sha256"]
        ]
        print("\n".join(bad) if bad else f"{len(jobs)} files verified")
        return 1 if bad else 0

    with ThreadPoolExecutor(6) as pool:
        errors = [error for error in pool.map(fetch, jobs) if error]
    print("\n".join(errors) if errors else f"{len(jobs)} files in place and verified")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
