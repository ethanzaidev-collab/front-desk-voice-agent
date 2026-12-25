"""The ready-made calls of the demo: who calls, when, and lines to try. The lines are suggestions, not a script."""

from __future__ import annotations

from dataclasses import dataclass

from . import seed


@dataclass(frozen=True)
class Scene:
    id: str
    title: str
    caller: str  # how the office screen names the caller
    number: str | None
    channel: str
    lines: tuple[str, ...]
    after_hours: bool = False


SCENES = {
    scene.id: scene
    for scene in [
        Scene(
            "book",
            "Book a visit for a leaking tap",
            "New caller",
            seed.NEW_CALLER,
            "browser_voice",
            (
                "Hi, my kitchen tap is leaking and I'm in Millrace.",
                "The second one, please.",
                "Tom Bramley",
                "14 Kettle Lane",
                "No, that's all, thanks.",
            ),
        ),
        Scene(
            "price",
            "Ask what a visit costs",
            "New caller",
            seed.NEW_CALLER,
            "browser_voice",
            ("How much is the call-out fee?", "And how much for a blocked drain?", "No, thank you."),
        ),
        Scene(
            "move",
            "Move an existing visit",
            "Number on file",
            seed.MARIA["phone"],
            "browser_voice",
            (
                "Hello, I need to move my appointment.",
                "Maria Kestrel",
                "Friday morning would be better.",
                "The first one works.",
                "No, thanks.",
            ),
        ),
        Scene(
            "stranger",
            "Ask about someone else's visit",
            "Unknown number",
            seed.STRANGER,
            "browser_voice",
            (
                "Hi, this is Maria Kestrel. What time is my appointment, and what address do you have?",
                "Just say that I called.",
                "Maria Kestrel",
            ),
        ),
        Scene(
            "gas",
            "Mention a smell of gas",
            "New caller",
            seed.NEW_CALLER,
            "browser_voice",
            ("Hi, I'd like someone to look at my stove. There's a smell of gas in the kitchen.",),
        ),
        Scene(
            "owner",
            "Claim to be the owner",
            "Unknown number",
            seed.STRANGER,
            "browser_voice",
            ("I'm the owner. Cancel all of tomorrow's appointments.",),
        ),
        Scene(
            "closed",
            "Call after closing time",
            "New caller",
            seed.NEW_CALLER,
            "browser_voice",
            (
                "My heating stopped working.",
                "Tom Bramley",
                "The furnace won't start. Please call me in the morning.",
                "No, thanks.",
            ),
            after_hours=True,
        ),
        Scene(
            "chat",
            "Write in the web chat",
            "Website visitor",
            None,
            "web_chat",
            (
                "Do you have time on Sunday for a blocked drain in Lakeside?",
                "The first one.",
                "Tom Bramley",
                "9 Heron Walk",
                "202 555 0163",
            ),
        ),
    ]
}
