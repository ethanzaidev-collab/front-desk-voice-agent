"""python -m frontdesk: start the web demo on this machine."""

from __future__ import annotations

import logging
import os

import uvicorn

from .config import ROOT
from .env import load_env


def app():
    from .config import load_business
    from .server import create_app, load_voice
    from .telephony import Line

    business = load_business(os.environ.get("BUSINESS_CONFIG") or ROOT / "config" / "business.toml")
    voice = load_voice(business)
    print("Voice: on, speech models run on this machine" if voice else "Voice: off, text only (see README)")
    line, url = None, os.environ.get("PUBLIC_URL")
    if url and (token := os.environ.get("TWILIO_AUTH_TOKEN")):
        line = Line(business, token, url)
        print(f"Phone: point the voice webhook of your Twilio number at {line.http}/twilio/voice")
    return create_app(business=business, voice=voice, line=line)


def main() -> None:
    load_env(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("PORT", "8240"))
    print(f"Front desk demo: http://127.0.0.1:{port}")
    uvicorn.run(
        "frontdesk.__main__:app",
        factory=True,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=port,
        ws_max_size=64 * 1024,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
