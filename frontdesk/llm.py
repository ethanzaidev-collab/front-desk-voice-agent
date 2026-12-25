"""Model providers behind one small interface: reply(system, history, tools) -> words or tool calls."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Protocol


class ModelError(Exception):
    """The provider failed or answered with something unusable. The engine hands the caller to a person."""


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    args: Any


@dataclass(frozen=True)
class Reply:
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    raw: Any = None  # the provider's own form of a tool request; sent back to it unchanged on the next step


class LLM(Protocol):
    name: str

    def reply(self, system: str, history: list[dict[str, Any]], tools: list) -> Reply: ...


PROVIDERS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}


def get_llm() -> LLM:
    """The provider in LLM_PROVIDER, or the first one there is a key for. Without a key: the offline stand-in."""
    from .offline import OfflineModel

    found = next((name for name, key in PROVIDERS.items() if os.environ.get(key)), "offline")
    provider = os.environ.get("LLM_PROVIDER", "").strip().lower() or found
    if provider == "offline":
        return OfflineModel()
    if provider not in PROVIDERS:
        raise RuntimeError(f"LLM_PROVIDER={provider} is unknown. Use anthropic, openai or offline.")
    if not os.environ.get(PROVIDERS[provider]):
        raise RuntimeError(f"LLM_PROVIDER={provider} needs {PROVIDERS[provider]} in .env.")
    try:
        from .providers import ClaudeModel, OpenAIModel

        chosen = {"anthropic": ClaudeModel, "openai": OpenAIModel}[provider]
        settings = {"model": os.environ.get("LLM_MODEL"), "effort": os.environ.get("LLM_EFFORT")}
        return chosen(**{name: value for name, value in settings.items() if value})
    except ImportError as error:
        raise RuntimeError(f"Run `pip install {provider}` to use LLM_PROVIDER={provider}.") from error
