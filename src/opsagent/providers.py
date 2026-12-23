"""Model back ends behind one method: given the conversation, choose the next action.

Two ways of asking are supported for local models. `native` uses the model's own
tool-call format. `constrained` makes the server only accept text that matches a
JSON schema of the available actions, so an unparseable action cannot happen.
"""

import json
import os
from collections.abc import Sequence
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ValidationError

FINISH = "finish"


class ToolInfo(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]


class Action(BaseModel):
    """`tool` is `finish` when the agent is done; the answer is in `arguments`."""

    tool: str
    arguments: dict[str, Any] = {}


class Message(BaseModel):
    role: Literal["user", "assistant", "tool"]
    content: str = ""
    action: Action | None = None


class Reply(BaseModel):
    action: Action | None
    raw: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


class ProviderError(Exception):
    """The model back end failed or returned nothing usable."""


class BackendDownError(ProviderError):
    """The server is not there. This says nothing about the model's ability."""


class Provider(Protocol):
    name: str

    async def decide(
        self, system: str, messages: Sequence[Message], tools: Sequence[ToolInfo]
    ) -> Reply: ...


def action_schema(tools: Sequence[ToolInfo]) -> dict[str, Any]:
    finish = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }
    choices = [(t.name, t.parameters) for t in tools] + [(FINISH, finish)]
    return {
        "anyOf": [
            {
                "type": "object",
                "properties": {"tool": {"type": "string", "enum": [name]}, "arguments": schema},
                "required": ["tool", "arguments"],
                "additionalProperties": False,
            }
            for name, schema in choices
        ]
    }


def _catalogue(tools: Sequence[ToolInfo]) -> str:
    lines = []
    for t in tools:
        fields = ", ".join(
            f"{name}: {'|'.join(p['enum']) if 'enum' in p else p.get('type', 'string')}"
            for name, p in t.parameters["properties"].items()
        )
        lines.append(f"- {t.name}({fields}): {t.description}")
    lines.append(f"- {FINISH}(answer: string): End the task and tell the user the result.")
    return "\n".join(lines)


def as_json_dialogue(messages: Sequence[Message]) -> list[dict[str, str]]:
    """Actions as assistant JSON and results as user turns, for schema-guided models."""
    out = []
    for m in messages:
        if m.role == "assistant":
            text = m.action.model_dump_json() if m.action else m.content
            out.append({"role": "assistant", "content": text})
        else:
            text = f"Tool result: {m.content}" if m.role == "tool" else m.content
            out.append({"role": "user", "content": text})
    return out


def parse_action(text: str) -> Action | None:
    try:
        return Action.model_validate_json(text)
    except ValidationError:
        return None


JSON_RULE = '\n\nReply with one JSON object: {"tool": name, "arguments": {...}}. Available tools:\n'


class OllamaProvider:
    def __init__(
        self,
        model: str,
        *,
        mode: Literal["native", "constrained"] = "constrained",
        host: str | None = None,
        seed: int = 0,
        temperature: float = 0.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.model, self.mode = model, mode
        self.name = f"{model}/{mode}"
        self._options = {
            "seed": seed,
            "temperature": temperature,
            "num_ctx": 8192,
            "num_predict": 400,
        }
        url = host or os.environ.get("OLLAMA_URL", "http://localhost:11434")
        self._client = httpx.AsyncClient(base_url=url, timeout=180, transport=transport)

    async def decide(
        self, system: str, messages: Sequence[Message], tools: Sequence[ToolInfo]
    ) -> Reply:
        body: dict[str, Any] = {"model": self.model, "stream": False, "options": self._options}
        if self.mode == "constrained":
            prompt = system + JSON_RULE + _catalogue(tools)
            body["messages"] = [{"role": "system", "content": prompt}, *as_json_dialogue(messages)]
            body["format"] = action_schema(tools)
        else:
            body["messages"] = [{"role": "system", "content": system}, *self._native(messages)]
            body["tools"] = [{"type": "function", "function": t.model_dump()} for t in tools]
        try:
            response = await self._client.post("/api/chat", json=body)
        except httpx.HTTPError as error:
            raise BackendDownError(f"Ollama could not be reached: {error}") from error
        if response.is_error:
            raise BackendDownError(f"Ollama returned {response.status_code}: {response.text[:300]}")
        data = response.json()
        message = data["message"]
        content = message.get("content") or ""
        if self.mode == "constrained":
            action = parse_action(content)
        elif calls := message.get("tool_calls"):
            function = calls[0]["function"]
            action = Action(tool=function["name"], arguments=function["arguments"])
        else:
            action = Action(tool=FINISH, arguments={"answer": content})
        return Reply(
            action=action,
            raw=content or json.dumps(message.get("tool_calls")),
            input_tokens=data.get("prompt_eval_count", 0),
            output_tokens=data.get("eval_count", 0),
        )

    @staticmethod
    def _native(messages: Sequence[Message]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "assistant" and m.action:
                call = {"name": m.action.tool, "arguments": m.action.arguments}
                out.append({"role": "assistant", "content": "", "tool_calls": [{"function": call}]})
            else:
                out.append({"role": m.role, "content": m.content})
        return out


class ClaudeProvider:
    """Claude through structured outputs, so it shares the constrained action schema."""

    def __init__(self, model: str = "claude-opus-5-6", client: Any = None) -> None:
        if client is None:
            import anthropic

            client = anthropic.AsyncAnthropic()
        self.model, self.name, self._client = model, model, client

    async def decide(
        self, system: str, messages: Sequence[Message], tools: Sequence[ToolInfo]
    ) -> Reply:
        import anthropic

        try:
            response = await self._client.messages.create(
                model=self.model,
                max_tokens=16_000,
                system=system + JSON_RULE + _catalogue(tools),
                messages=as_json_dialogue(messages),
                output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": claude_schema(tools)},
                },
                cache_control={"type": "ephemeral"},
            )
        except anthropic.APIStatusError as error:
            raise BackendDownError(f"Claude returned {error.status_code}") from error
        except anthropic.APIConnectionError as error:
            raise BackendDownError("Claude could not be reached") from error
        if response.stop_reason != "end_turn":
            raise ProviderError(f"Claude stopped early: {response.stop_reason}")
        text = "".join(block.text for block in response.content if block.type == "text")
        return Reply(
            action=parse_action(text),
            raw=text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )


# Structured outputs take a subset of JSON Schema. The gateway still checks these limits.
_UNSUPPORTED = frozenset(
    {"minLength", "maxLength", "exclusiveMinimum", "minimum", "maximum", "pattern", "default"}
)


def claude_schema(tools: Sequence[ToolInfo]) -> dict[str, Any]:
    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            cleaned = {k: strip(v) for k, v in node.items() if k not in _UNSUPPORTED}
            if cleaned.get("type") == "object" and "properties" in cleaned:
                cleaned["required"] = list(cleaned["properties"])
                cleaned["additionalProperties"] = False
            return cleaned
        return [strip(v) for v in node] if isinstance(node, list) else node

    schema: dict[str, Any] = strip(action_schema(tools))
    return schema


class ScriptedProvider:
    """Replays fixed actions. Used by tests and the offline demo, never by the evaluation."""

    name = "scripted"

    def __init__(self, actions: Sequence[Action]) -> None:
        self._actions = list(actions)

    async def decide(
        self, system: str, messages: Sequence[Message], tools: Sequence[ToolInfo]
    ) -> Reply:
        taken = sum(m.role == "assistant" for m in messages)
        if taken >= len(self._actions):
            raise ProviderError("the script has no more actions")
        action = self._actions[taken]
        return Reply(action=action, raw=action.model_dump_json())
