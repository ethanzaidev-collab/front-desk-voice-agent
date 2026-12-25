"""python -m frontdesk: start the web demo on this machine."""

from __future__ import annotations

import logging
import os

import uvicorn

from .config import ROOT
from .env import load_env


def main() -> None:
    load_env(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("PORT", "8240"))
    print(f"Front desk demo: http://127.0.0.1:{port}")
    uvicorn.run(
        "frontdesk.server:create_app",
        factory=True,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=port,
        ws_max_size=64 * 1024,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
