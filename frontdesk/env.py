"""Reads .env into the environment. What is already set there wins. Values are never printed or logged."""

from __future__ import annotations

import os
from pathlib import Path


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, found, value = line.partition("=")
        name = name.removeprefix("export ").strip()
        if not found or not name.isidentifier():
            continue
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].strip()
        if value:
            os.environ.setdefault(name, value)
