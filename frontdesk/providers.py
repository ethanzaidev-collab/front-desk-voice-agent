"""Claude and OpenAI behind the interface of llm.py. Each turns our history into the provider's form and back.

What is sent: the system prompt (company, services, opening hours, today's date), the tool descriptions, what was said
in this conversation, and the results of the tools. Tool results never contain an address or phone number on file.
Audio is never sent; speech is recognised on this machine or by the phone platform.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .llm import Call, ModelError, Reply

MAX_TOKENS = 1024  # answers are one or two sentences; the rest is room for the model to think
TIMEOUT = 20.0  # seconds. A caller does not wait longer, a colleague takes over
OPENING = "(The call has been connected.)"
# GPT-6.2 Sol otherwise opens with "Sorry, I gave you the wrong information". Claude Haiku 5.5 never did in its test calls.
NOBODY_HEARD = "\nThe caller heard none of that sentence. Do not apologise for it or mention it."
_MARK = re.compile("system_note", re.I)


class ClaudeModel:
    def __init__(self, model: str = "claude-haiku-5-5", effort: str = "low", client: Any = None) -> None:
        import anthropic

        self.name, self.effort = model, effort
        self.failures = anthropic.APIError
        self.client = client or anthropic.Anthropic(timeout=TIMEOUT, max_retries=1)

    def reply(self, system: str, history: list[dict[str, Any]], tools: list) -> Reply:
        try:
            answer = self.client.messages.create(
                model=self.name,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=self.messages(history),
                tools=[{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools],
                output_config={"effort": self.effort},
            )
        except self.failures as error:
            raise ModelError(type(error).__name__) from error
        if answer.stop_reason not in ("end_turn", "tool_use", "stop_sequence"):
            raise ModelError(f"stopped: {answer.stop_reason}")
        calls = [Call(block.id, block.name, block.input) for block in answer.content if block.type == "tool_use"]
        text = "".join(block.text for block in answer.content if block.type == "text")
        return Reply(text, calls, raw=answer.content if calls else None)

    @staticmethod
    def messages(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Roles have to take turns and start with the user, and tool results come first in the message after the call."""
        out: list[dict[str, Any]] = []

        def add(role: str, blocks: list[Any]) -> None:
            if out and out[-1]["role"] == role:
                out[-1]["content"] += blocks
            else:
                out.append({"role": role, "content": list(blocks)})

        if not history or history[0]["role"] == "agent":
            add("user", [{"type": "text", "text": OPENING}])
        for item in history:
            match item["role"]:
                case "agent" if item.get("calls"):
                    add(
                        "assistant",
                        item.get("raw")
                        or [
                            {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]}
                            for c in item["calls"]
                        ],
                    )
                case "agent":
                    if item["text"].strip():  # empty text is refused by the API
                        add("assistant", [{"type": "text", "text": item["text"].strip()}])
                case "tool":
                    result = json.dumps(item["result"], ensure_ascii=False)
                    add("user", [{"type": "tool_result", "tool_use_id": item["id"], "content": result}])
                case _:
                    add("user", [{"type": "text", "text": _words(item)}])
        return out


class OpenAIModel:
    def __init__(self, model: str = "gpt-5.4-mini", effort: str = "low", client: Any = None) -> None:
        import openai

        self.name, self.effort = model, effort
        self.failures = openai.OpenAIError
        self.client = client or openai.OpenAI(timeout=TIMEOUT, max_retries=1)

    def reply(self, system: str, history: list[dict[str, Any]], tools: list) -> Reply:
        try:
            answer = self.client.responses.create(
                model=self.name,
                instructions=system,
                input=self.items(history),
                tools=[
                    {
                        "type": "function",
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                        "strict": False,
                    }
                    for t in tools
                ],
                max_output_tokens=MAX_TOKENS,
                reasoning={"effort": self.effort},
                include=["reasoning.encrypted_content"],  # nothing is stored there, so we carry the reasoning ourselves
                store=False,
            )
        except self.failures as error:
            raise ModelError(type(error).__name__) from error
        if answer.status != "completed":
            raise ModelError(f"stopped: {answer.status}")
        calls = []
        for item in answer.output:
            if item.type == "function_call":
                try:
                    calls.append(Call(item.call_id, item.name, json.loads(item.arguments)))
                except ValueError as error:
                    raise ModelError("unreadable tool arguments") from error
        return Reply(answer.output_text, calls, raw=answer.output if calls else None)

    @staticmethod
    def items(history: list[dict[str, Any]]) -> list[Any]:
        out: list[Any] = []
        for item in history:
            match item["role"]:
                case "agent" if item.get("calls"):
                    out += item.get("raw") or [
                        {
                            "type": "function_call",
                            "call_id": c["id"],
                            "name": c["name"],
                            "arguments": json.dumps(c["args"]),
                        }
                        for c in item["calls"]
                    ]
                case "agent":
                    if item["text"].strip():
                        out.append({"role": "assistant", "content": item["text"].strip()})
                case "tool":
                    result = json.dumps(item["result"], ensure_ascii=False)
                    out.append({"type": "function_call_output", "call_id": item["id"], "output": result})
                case "notice":
                    out.append({"role": "user", "content": _words(item | {"text": item["text"] + NOBODY_HEARD})})
                case _:
                    out.append({"role": "user", "content": _words(item)})
        return out


def _words(item: dict[str, Any]) -> str:
    """A caller cannot pass for the system: only the program's own notes are marked as such."""
    text = item["text"].strip() or "(silence)"
    if item["role"] == "notice":
        return f"<system_note>{text}</system_note>"
    while _MARK.search(text):  # taking one out can leave another: system_system_notenote
        text = _MARK.sub("", text)
    return text
