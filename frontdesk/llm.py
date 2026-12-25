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


class LLM(Protocol):
    name: str

    def reply(self, system: str, history: list[dict[str, Any]], tools: list) -> Reply: ...


def get_llm() -> LLM:
    """The provider named in LLM_PROVIDER. Without one: offline."""
    from .offline import OfflineModel

    provider = os.environ.get("LLM_PROVIDER", "").strip().lower() or "offline"
    if provider == "offline":
        return OfflineModel()
    raise RuntimeError(f"LLM_PROVIDER={provider} is not available yet. Leave it empty for the offline demo.")
