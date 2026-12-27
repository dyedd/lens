"""Request body transforms and content analysis for upstream routing."""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import urlsplit

from lens_gateway.core.model_name_parser import clean_reasoning_effort
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.protocols import ProtocolKind

from lens_backend.service.streaming.capture import iter_gemini_content_parts

_CONTEXT_PROTOCOLS = frozenset(
    {
        ProtocolKind.OPENAI_CHAT,
        ProtocolKind.OPENAI_RESPONSES,
        ProtocolKind.ANTHROPIC,
        ProtocolKind.GEMINI,
    }
)
# Request settings, binary payloads and opaque replay blobs do not occupy the
# prompt the way text does.
_SKIPPED_KEYS = frozenset(
    {
        "model",
        "stream",
        "stream_options",
        "metadata",
        "user",
        "store",
        "service_tier",
        "previous_response_id",
        "prompt_cache_key",
        "safety_identifier",
        "signature",
        "encrypted_content",
        "thought_signature",
        "thoughtSignature",
        "data",
        "file_data",
        "fileData",
        "image_url",
        "file_id",
    }
)
_OUTPUT_LIMIT_KEYS = ("max_tokens", "max_completion_tokens", "max_output_tokens")
_ASCII_CHARS_PER_TOKEN = 4
# CJK-heavy text is about 0.6 tokens per character for most current
# tokenizers; underestimating is safer because failover still covers misses.
_NON_ASCII_TOKENS_PER_CHAR = 0.6


def apply_deepseek_thinking_compat(
    channel: ChannelConfig, body: dict[str, object]
) -> dict[str, object]:
    """Apply DeepSeek thinking-field requirements to an upstream body."""
    if not is_deepseek_thinking_target(channel, body.get("model")):
        return body
    if _is_thinking_disabled(body):
        return body
    if channel.protocol == ProtocolKind.ANTHROPIC:
        return _apply_deepseek_anthropic_thinking(body)
    if channel.protocol == ProtocolKind.OPENAI_CHAT:
        return _apply_deepseek_chat_reasoning(body)
    return body


def apply_glm_chat_reasoning_compat(
    channel: ChannelConfig,
    body: dict[str, object],
    source_body: Mapping[str, object],
) -> dict[str, object]:
    if channel.protocol != ProtocolKind.OPENAI_CHAT:
        return body
    model = body.get("model")
    if not isinstance(model, str) or model.casefold().rsplit("/", 1)[-1] != "glm-5.2":
        return body
    output_config = (
        body.pop("output_config")
        if "output_config" in body
        else source_body.get("output_config")
    )
    if isinstance(output_config, Mapping) and "reasoning_effort" not in body:
        effort = clean_reasoning_effort(output_config.get("effort"))
        if effort:
            body["reasoning_effort"] = effort
    thinking = (
        body.pop("thinking") if "thinking" in body else source_body.get("thinking")
    )
    if isinstance(thinking, Mapping):
        thinking_type = thinking.get("type")
        if thinking_type in {"enabled", "disabled"}:
            body["thinking"] = {"type": thinking_type}
    return body


def is_deepseek_thinking_target(channel: ChannelConfig, model_name: object) -> bool:
    host = (urlsplit(str(channel.base_url)).hostname or "").lower()
    if host == "api.deepseek.com":
        return True
    if not isinstance(model_name, str):
        return False
    lower_model_name = model_name.lower()
    return "deepseek-v4" in lower_model_name or "deepseek-reasoner" in lower_model_name


def _is_thinking_disabled(body: dict[str, object]) -> bool:
    thinking = body.get("thinking")
    if not isinstance(thinking, dict):
        return False
    return str(thinking.get("type") or "").lower() == "disabled"


def _apply_deepseek_anthropic_thinking(body: dict[str, object]) -> dict[str, object]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return body
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        has_tool_use = any(
            isinstance(block, dict) and block.get("type") == "tool_use"
            for block in content
        )
        has_thinking = any(
            isinstance(block, dict) and block.get("type") == "thinking"
            for block in content
        )
        if has_tool_use and not has_thinking:
            content.insert(0, {"type": "thinking", "thinking": ""})
    return body


def _apply_deepseek_chat_reasoning(body: dict[str, object]) -> dict[str, object]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return body
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        if message.get("tool_calls") and message.get("reasoning_content") is None:
            message["reasoning_content"] = ""
    return body


def estimate_request_context_tokens(
    body: Mapping[str, object], protocol: ProtocolKind
) -> int | None:
    """Estimate prompt tokens plus requested output tokens for a request.

    Returns None for protocols whose requests do not consume a chat context.
    """
    if protocol not in _CONTEXT_PROTOCOLS:
        return None
    ascii_chars, non_ascii_chars = _count_text_chars(body)
    prompt_tokens = ascii_chars / _ASCII_CHARS_PER_TOKEN
    prompt_tokens += non_ascii_chars * _NON_ASCII_TOKENS_PER_CHAR
    return int(prompt_tokens) + _requested_output_tokens(body, protocol)


def _count_text_chars(value: object) -> tuple[int, int]:
    ascii_chars = 0
    non_ascii_chars = 0
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, str):
            if current.startswith("data:"):
                continue
            text_ascii = len(current.encode("ascii", "ignore"))
            ascii_chars += text_ascii
            non_ascii_chars += len(current) - text_ascii
        elif isinstance(current, Mapping):
            for key, item in current.items():
                if key in _SKIPPED_KEYS:
                    continue
                ascii_chars += len(str(key))
                pending.append(item)
        elif isinstance(current, list):
            pending.extend(current)
    return ascii_chars, non_ascii_chars


def _requested_output_tokens(body: Mapping[str, object], protocol: ProtocolKind) -> int:
    if protocol == ProtocolKind.GEMINI:
        config = body.get("generationConfig")
        if not isinstance(config, Mapping):
            return 0
        return _positive_int(config.get("maxOutputTokens"))
    for key in _OUTPUT_LIMIT_KEYS:
        tokens = _positive_int(body.get(key))
        if tokens:
            return tokens
    return 0


def _positive_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(value, 0)


def body_has_multimodal_content(
    body: Mapping[str, object], protocol: ProtocolKind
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


def _contains_marker(value: object, markers: frozenset[str]) -> bool:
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


__all__ = [
    "apply_deepseek_thinking_compat",
    "apply_glm_chat_reasoning_compat",
    "body_has_multimodal_content",
    "estimate_request_context_tokens",
    "is_deepseek_thinking_target",
]
