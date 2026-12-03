"""Adapt unsupported parts and reject user turns emptied by conversion."""

from __future__ import annotations

import json
from dataclasses import dataclass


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
    """Render a free-form tool as a single-string function.

    The call comes back as ``{"input": "..."}``, which
    :func:`unwrap_custom_tool_input` reverses.
    """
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
    """Recover the raw input from the ``{"input": ...}`` wrapper."""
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


def namespaced_name(namespace: str, name: str) -> str:
    """Flatten a namespaced tool name for protocols without namespaces."""
    return f"{namespace}__{name}" if namespace else name


def as_reminder(text: str) -> str:
    """Wrap a mid-conversation instruction so it reads as a directive."""
    return f"<system-reminder>\n{text}\n</system-reminder>"
