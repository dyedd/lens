"""Pure SSE/NDJSON payload parsing and stream output detection."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from lens_gateway.models.protocols import ProtocolKind

_STREAM_ERROR_SAMPLE_LIMIT = 20
OPENAI_RESPONSES_TERMINAL_EVENTS = ("response.completed", "response.incomplete")


def _append_error_sample(errors: list[str] | None, message: str) -> None:
    if errors is None or not message:
        return
    if message in errors or len(errors) >= _STREAM_ERROR_SAMPLE_LIMIT:
        return
    errors.append(message)


def _stringify_text_content(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    if isinstance(value, dict):
        text = value.get("text")
        if isinstance(text, str):
            return text
    return str(value)


def iter_gemini_candidates(
    payload: Mapping[str, object],
) -> Iterator[Mapping[str, object]]:
    candidates = payload.get("candidates")
    if not isinstance(candidates, list):
        return
    for candidate in candidates:
        if isinstance(candidate, Mapping):
            yield candidate


def iter_gemini_content_parts(content: object) -> Iterator[Mapping[str, object]]:
    if not isinstance(content, Mapping):
        return
    parts = content.get("parts")
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, Mapping):
                yield part


@dataclass(slots=True, kw_only=True)
class ChatStreamDelta:
    content: str | None = None
    refusal: str | None = None
    reasoning_content: str | None = None
    reasoning: str | None = None
    function_call: dict[str, object] | None = None
    tool_calls: list[dict[str, object]] | None = None


@dataclass(slots=True, kw_only=True)
class ChatStreamChoice:
    index: int
    delta: ChatStreamDelta
    finish_reason: str | None = None


@dataclass(slots=True, kw_only=True)
class AnthropicStreamBlock:
    type: str
    delta: dict[str, object] | None = None
    content_block: dict[str, object] | None = None


def parse_chat_stream_payload(payload: dict[str, object]) -> list[ChatStreamChoice]:
    choices_raw = payload.get("choices")
    if not isinstance(choices_raw, list):
        return []

    result: list[ChatStreamChoice] = []
    for choice_raw in choices_raw:
        if not isinstance(choice_raw, dict):
            continue

        delta_raw = choice_raw.get("delta")
        if not isinstance(delta_raw, dict):
            continue

        delta = ChatStreamDelta(
            content=_extract_text(delta_raw.get("content")),
            refusal=_extract_text(delta_raw.get("refusal")),
            reasoning_content=_extract_text(delta_raw.get("reasoning_content")),
            reasoning=_extract_text(delta_raw.get("reasoning")),
            function_call=(
                delta_raw.get("function_call")
                if isinstance(delta_raw.get("function_call"), dict)
                else None
            ),
            tool_calls=(
                delta_raw.get("tool_calls")
                if isinstance(delta_raw.get("tool_calls"), list)
                else None
            ),
        )

        result.append(
            ChatStreamChoice(
                index=choice_raw.get("index", 0),
                delta=delta,
                finish_reason=choice_raw.get("finish_reason"),
            )
        )

    return result


def parse_anthropic_stream_payload(
    payload: dict[str, object],
) -> AnthropicStreamBlock | None:
    payload_type = payload.get("type")
    if not isinstance(payload_type, str):
        return None

    return AnthropicStreamBlock(
        type=payload_type,
        delta=payload.get("delta") if isinstance(payload.get("delta"), dict) else None,
        content_block=(
            payload.get("content_block")
            if isinstance(payload.get("content_block"), dict)
            else None
        ),
    )


def _extract_text(value: object) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts) if parts else None
    return None


def parse_sse_payloads(
    raw_content: str, *, errors: list[str] | None = None
) -> list[dict[str, object]]:
    lf_content = to_lf_line_endings(raw_content)
    payloads: list[dict[str, object]] = []
    for block in lf_content.split("\n\n"):
        data_lines = [
            line[5:].strip() for line in block.splitlines() if line.startswith("data:")
        ]
        if not data_lines:
            continue
        joined = "\n".join(line for line in data_lines if line and line != "[DONE]")
        if not joined:
            continue
        try:
            payload = json.loads(joined)
        except json.JSONDecodeError as exc:
            _append_error_sample(errors, f"invalid SSE JSON: {exc.msg}")
            continue
        except RecursionError, ValueError:
            _append_error_sample(errors, "invalid SSE JSON value")
            continue
        if isinstance(payload, dict):
            payloads.append(payload)
    return payloads


def parse_ndjson_payload(
    line: str, *, errors: list[str] | None = None
) -> dict[str, object] | None:
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        _append_error_sample(errors, f"invalid NDJSON: {exc.msg}")
        return None
    except RecursionError, ValueError:
        _append_error_sample(errors, "invalid NDJSON value")
        return None
    if isinstance(payload, dict):
        return payload
    return None


def parse_ndjson_payloads(
    raw_content: str, *, errors: list[str] | None = None
) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for line in to_lf_line_endings(raw_content).splitlines():
        line = line.strip()
        if not line:
            continue
        payload = parse_ndjson_payload(line, errors=errors)
        if payload is not None:
            payloads.append(payload)
    return payloads


def to_lf_line_endings(raw_content: str) -> str:
    return raw_content.replace("\r\n", "\n").replace("\r", "\n")


def stream_payload_has_output(
    protocol: ProtocolKind, payload: dict[str, object]
) -> bool:
    if protocol == ProtocolKind.OPENAI_CHAT:
        return _chat_stream_payload_has_output(payload)
    if protocol == ProtocolKind.OPENAI_RESPONSES:
        return _responses_stream_payload_has_output(payload)
    if protocol == ProtocolKind.ANTHROPIC:
        return _anthropic_stream_payload_has_output(payload)
    if protocol == ProtocolKind.GEMINI:
        return _gemini_stream_payload_has_output(payload)
    return bool(payload)


def _chat_stream_payload_has_output(payload: dict[str, object]) -> bool:
    choices = parse_chat_stream_payload(payload)
    if not choices:
        return False

    for choice in choices:
        delta = choice.delta
        if (
            _has_non_empty_stream_value(_stringify_text_content(delta.content))
            or delta.refusal
        ):
            return True
        if _has_non_empty_stream_value(delta.reasoning_content):
            return True
        if _has_non_empty_stream_value(delta.reasoning):
            return True
        if delta.function_call and _chat_function_delta_has_output(delta.function_call):
            return True
        if delta.tool_calls and any(
            _chat_tool_call_delta_has_output(item) for item in delta.tool_calls
        ):
            return True
    return False


def _chat_function_delta_has_output(value: dict[str, object]) -> bool:
    return _has_non_empty_stream_value(
        value.get("name")
    ) or _has_non_empty_stream_value(value.get("arguments"))


def _chat_tool_call_delta_has_output(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    if _has_non_empty_stream_value(value.get("id")):
        return True
    if _has_non_empty_stream_value(value.get("type")):
        return True
    function = value.get("function")
    return isinstance(function, dict) and _chat_function_delta_has_output(function)


def _responses_stream_payload_has_output(payload: dict[str, object]) -> bool:
    payload_type = str(payload.get("type") or "")
    if payload_type.endswith(".delta"):
        return any(
            _has_non_empty_stream_value(payload.get(key))
            for key in ("delta", "text", "partial_json")
        )
    item = payload.get("item")
    if payload_type == "response.output_item.added" and isinstance(item, dict):
        return item.get("type") == "function_call" and (
            _has_non_empty_stream_value(item.get("name"))
            or _has_non_empty_stream_value(item.get("call_id"))
        )
    return False


def _anthropic_stream_payload_has_output(payload: dict[str, object]) -> bool:
    block = parse_anthropic_stream_payload(payload)
    if not block:
        return False

    if block.type == "content_block_delta":
        if not block.delta:
            return False
        return any(
            _has_non_empty_stream_value(block.delta.get(key))
            for key in ("text", "thinking", "partial_json")
        )
    if block.type == "content_block_start":
        content_block = block.content_block
        return (
            content_block is not None
            and content_block.get("type") == "tool_use"
            and (
                _has_non_empty_stream_value(content_block.get("name"))
                or _has_non_empty_stream_value(content_block.get("id"))
            )
        )
    return False


def _gemini_stream_payload_has_output(payload: dict[str, object]) -> bool:
    feedback = payload.get("promptFeedback")
    if isinstance(feedback, dict) and feedback.get("blockReason"):
        return True
    for candidate in iter_gemini_candidates(payload):
        for part in iter_gemini_content_parts(candidate.get("content")):
            if any(
                _has_non_empty_stream_value(part.get(key))
                for key in (
                    "text",
                    "functionCall",
                    "inlineData",
                    "fileData",
                    "executableCode",
                    "codeExecutionResult",
                )
            ):
                return True
    return False


def _has_non_empty_stream_value(value: object) -> bool:
    if isinstance(value, str):
        return value != ""
    if isinstance(value, dict):
        return any(_has_non_empty_stream_value(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_non_empty_stream_value(item) for item in value)
    return value is not None
