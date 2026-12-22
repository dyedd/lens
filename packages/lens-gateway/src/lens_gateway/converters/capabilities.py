"""Adapt unsupported parts, enforce prompt-cache budgets, and reject emptied turns."""

from __future__ import annotations

import json
from dataclasses import dataclass

from lens_gateway.converters.unified import (
    ContentPart,
    FilePart,
    ImagePart,
    Message,
    TextPart,
    ToolCallPart,
    ToolDefinition,
    ToolResultPart,
    UnifiedRequest,
)

MAX_CACHE_BREAKPOINTS = 4

# Anthropic documents ttl as "5m" (the default) or "1h".
_VALID_TTLS = frozenset({"5m", "1h"})


def normalize_cache_control(value: object) -> dict[str, object] | None:
    """Return an ephemeral cache_control object as written, or None."""
    if not isinstance(value, dict):
        return None
    cache_type = value.get("type")
    if cache_type != "ephemeral":
        return None
    normalized: dict[str, object] = dict(value)
    ttl = normalized.get("ttl")
    if ttl is not None and (not isinstance(ttl, str) or ttl not in _VALID_TTLS):
        normalized.pop("ttl", None)
    return normalized


def apply_cache_budget(request: UnifiedRequest) -> None:
    """Keep at most four breakpoints: tools, system, then newest message parts."""
    cacheable = TextPart | ImagePart | FilePart | ToolCallPart | ToolResultPart
    tools = [tool for tool in request.tools if tool.cache_control is not None]
    system = [
        part
        for part in request.system
        if isinstance(part, cacheable) and part.cache_control is not None
    ]
    tail = [
        part
        for message in request.messages
        for part in message.parts
        if isinstance(part, cacheable) and part.cache_control is not None
    ]

    keep: list[ToolDefinition | ContentPart] = tools[:MAX_CACHE_BREAKPOINTS]
    keep.extend(system[: max(0, MAX_CACHE_BREAKPOINTS - len(keep))])
    room = MAX_CACHE_BREAKPOINTS - len(keep)
    if room > 0:
        keep.extend(tail[-room:])

    kept = {id(holder) for holder in keep}
    for tool in tools:
        if id(tool) not in kept:
            tool.cache_control = None
    for part in [*system, *tail]:
        if id(part) not in kept:
            part.cache_control = None


def sink_message_breakpoint(message: Message) -> None:
    """Move a message-level cache breakpoint onto the last text part."""
    if message.cache_control is None:
        return
    cache, message.cache_control = message.cache_control, None
    for part in reversed(message.parts):
        if isinstance(part, TextPart):
            if part.cache_control is None:
                part.cache_control = cache
            return


class UnsupportedContentError(ValueError):
    """A user turn carried nothing the target protocol could send."""


@dataclass(slots=True)
class ContentDrops:
    """Watch user turns and refuse only the ones a drop left empty."""

    _turn: str = ""
    _emptied: str = ""
    _sent: int = 0

    def drop(self, part_type: str) -> None:
        if not self._turn:
            self._turn = part_type

    def keep(self, count: int) -> None:
        self._sent += count

    def end_turn(self) -> None:
        if self._turn and not self._sent and not self._emptied:
            self._emptied = self._turn
        self._turn = ""
        self._sent = 0

    def raise_if_empty(self) -> None:
        if self._emptied:
            raise UnsupportedContentError(
                f"{self._emptied} content cannot be sent to this upstream protocol"
            )


def render_custom_tool(
    description: str, tool_format: dict[str, object] | None
) -> tuple[str, dict[str, object]]:
    """Render a free-form tool as a single-string function for the target protocol."""
    definition = (tool_format or {}).get("definition")
    if isinstance(definition, str) and definition.strip():
        description = (
            f"{description}\n\nInput must match this grammar:\n"
            f"```\n{definition.strip()}\n```"
        )
    schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "input": {
                "type": "string",
                "description": "The raw tool input, exactly as the tool expects it.",
            }
        },
        "required": ["input"],
        "additionalProperties": False,
    }
    return description, schema


def unwrap_custom_tool_input(arguments: str) -> str:
    """Recover the raw input from a single-string custom tool call wrapper."""
    text = (arguments or "").strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        return text
    if isinstance(parsed, dict) and set(parsed) == {"input"}:
        inner = parsed["input"]
        if isinstance(inner, str):
            return inner
    return text


def parse_base64_data_url(value: str) -> tuple[str, str] | None:
    """Return the media type and payload of a base64 data URL."""
    if not value.startswith("data:") or ";base64," not in value:
        return None
    header, _, payload = value.partition(",")
    return header[len("data:") :].split(";")[0], payload


def namespaced_name(namespace: str, name: str) -> str:
    """Flatten a namespaced tool name for protocols without namespaces."""
    return f"{namespace}__{name}" if namespace else name


def as_reminder(text: str) -> str:
    """Wrap a mid-conversation instruction so it reads as a directive."""
    return f"<system-reminder>\n{text}\n</system-reminder>"
