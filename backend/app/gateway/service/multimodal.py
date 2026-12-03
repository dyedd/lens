from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...models.protocols import ProtocolKind
from .streaming.types import iter_gemini_content_parts


def body_has_multimodal_content(
    body: Mapping[str, Any], protocol: ProtocolKind
) -> bool:
    if protocol == ProtocolKind.GEMINI:
        contents = body.get("contents")
        return isinstance(contents, list) and any(
            _gemini_content_has_media(content) for content in contents
        )

    markers = {
        ProtocolKind.ANTHROPIC: frozenset({"image", "document"}),
        ProtocolKind.OPENAI_CHAT: frozenset(
            {"image_url", "video_url", "input_audio", "file"}
        ),
        ProtocolKind.OPENAI_RESPONSES: frozenset({"input_image", "input_file"}),
    }.get(protocol)
    if not markers:
        return False
    return _contains_marker(body, markers)


def _gemini_content_has_media(content: object) -> bool:
    for part in iter_gemini_content_parts(content):
        if _is_gemini_media(part):
            return True
        for response_key in ("functionResponse", "function_response"):
            if any(
                _is_gemini_media(response_part)
                for response_part in iter_gemini_content_parts(part.get(response_key))
            ):
                return True
    return False


def _is_gemini_media(part: Mapping[str, object]) -> bool:
    return any(
        isinstance(part.get(key), Mapping)
        for key in ("inlineData", "inline_data", "fileData", "file_data")
    )


def _contains_marker(value: Any, markers: frozenset[str]) -> bool:
    if isinstance(value, Mapping):
        if any(key in markers for key in value):
            return True
        marker_type = value.get("type")
        if isinstance(marker_type, str) and marker_type in markers:
            return True
        return any(_contains_marker(item, markers) for item in value.values())
    if isinstance(value, list):
        return any(_contains_marker(item, markers) for item in value)
    return False


__all__ = ["body_has_multimodal_content"]
