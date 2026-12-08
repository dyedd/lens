"""Protocol stream text fields for privacy restoration."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from app.models.protocols import ProtocolKind


@dataclass(slots=True, kw_only=True)
class PrivacyStreamField:
    owner: dict[str, Any]
    name: str
    identity: tuple[Any, ...]
    json_string: bool = False


def stream_text_fields(
    payload: dict[str, Any], protocol: ProtocolKind
) -> Iterator[PrivacyStreamField]:
    if protocol == ProtocolKind.OPENAI_CHAT:
        for choice in payload.get("choices") or []:
            identity = ("choice", choice.get("index", 0))
            delta = choice.get("delta") or {}
            for name in ("content", "reasoning_content", "reasoning", "refusal"):
                if isinstance(delta.get(name), str):
                    yield PrivacyStreamField(
                        owner=delta, name=name, identity=(*identity, name)
                    )
            for tool in delta.get("tool_calls") or []:
                function = tool.get("function") or {}
                if isinstance(function.get("arguments"), str):
                    yield PrivacyStreamField(
                        owner=function,
                        name="arguments",
                        identity=(
                            *identity,
                            "tool",
                            tool.get("index", tool.get("id", 0)),
                        ),
                        json_string=True,
                    )
            function = delta.get("function_call") or {}
            if isinstance(function.get("arguments"), str):
                yield PrivacyStreamField(
                    owner=function,
                    name="arguments",
                    identity=(*identity, "function"),
                    json_string=True,
                )
    elif protocol == ProtocolKind.ANTHROPIC:
        if payload.get("type") == "content_block_start":
            owner = payload.get("content_block") or {}
        else:
            owner = payload.get("delta") or {}
        for name in ("text", "thinking", "partial_json"):
            if isinstance(owner.get(name), str):
                yield PrivacyStreamField(
                    owner=owner,
                    name=name,
                    identity=("block", payload.get("index", 0), name),
                    json_string=name == "partial_json",
                )
    elif protocol == ProtocolKind.OPENAI_RESPONSES:
        event_type = payload.get("type", "")
        if event_type.endswith(".delta") and isinstance(payload.get("delta"), str):
            yield PrivacyStreamField(
                owner=payload,
                name="delta",
                identity=(
                    "item",
                    payload.get("item_id", payload.get("output_index", 0)),
                    payload.get("content_index", payload.get("summary_index", 0)),
                    event_type,
                ),
                json_string="arguments" in event_type,
            )
    elif protocol == ProtocolKind.GEMINI:
        for candidate_index, candidate in enumerate(payload.get("candidates") or []):
            for part_index, part in enumerate(
                (candidate.get("content") or {}).get("parts") or []
            ):
                if isinstance(part.get("text"), str):
                    yield PrivacyStreamField(
                        owner=part,
                        name="text",
                        identity=(
                            "candidate",
                            candidate.get("index", candidate_index),
                            part_index,
                            bool(part.get("thought")),
                        ),
                    )
