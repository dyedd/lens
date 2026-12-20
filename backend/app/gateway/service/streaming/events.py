from __future__ import annotations

import json
from typing import Any

from ....models.protocols import ProtocolKind
from ...router.cooldown import (
    ErrorCategory,
    parse_cooldown_seconds,
)
from ..provider_attribution import response_provider
from .capture import (
    StreamCapture,
    record_stream_error,
    record_stream_parse_error,
)
from .detect import (
    _mark_stream_first_chunk,
    _record_stream_completion,
    stream_payload_has_output,
)
from .types import parse_sse_payloads, to_lf_line_endings
from .usage import EMPTY_USAGE, extract_usage_from_payload

_STREAM_EVENT_BUFFER_LIMIT_CHARS = 1_000_000


def _capture_stream_event_chunk(
    protocol: ProtocolKind,
    capture: StreamCapture,
    text: str,
    stream_started_at: float,
) -> int | None:
    if protocol in (ProtocolKind.OPENAI_EMBEDDING, ProtocolKind.RERANK):
        return None
    raw_text = text
    had_pending_carriage_return = capture.event_pending_carriage_return
    text = _to_lf_stream_chunk(capture, text)
    stream_format = _stream_event_format(protocol, capture, text)
    delimiter = "\n" if stream_format == "ndjson" else "\n\n"
    skipped_prefix_length = 0
    if capture.is_discarding_oversized_event:
        resumed_text = _resume_after_oversized_event(capture, text, delimiter)
        if not resumed_text:
            return None
        skipped_prefix_length = len(text) - len(resumed_text)
        text = resumed_text
    pending_length = len(capture.event_buffer)
    capture.event_buffer += text
    if stream_format == "ndjson":
        terminal_boundary = _drain_ndjson_event_buffer(
            protocol, capture, stream_started_at, is_final=False
        )
    else:
        terminal_boundary = _drain_sse_event_buffer(
            protocol, capture, stream_started_at, is_final=False
        )
    if terminal_boundary is not None:
        lf_prefix_length = skipped_prefix_length + max(
            terminal_boundary - pending_length, 0
        )
        return _raw_prefix_length_for_lf_text(
            raw_text,
            lf_prefix_length,
            had_pending_carriage_return=had_pending_carriage_return,
        )
    if _is_oversized_event(capture.event_buffer):
        capture.is_discarding_oversized_event = True
        tail_length = len(delimiter) - 1
        capture.event_buffer = (
            capture.event_buffer[-tail_length:] if tail_length else ""
        )
    return None


def _flush_stream_event_buffer(
    protocol: ProtocolKind, capture: StreamCapture, stream_started_at: float
) -> None:
    if capture.event_pending_carriage_return:
        capture.event_buffer += "\n"
        capture.event_pending_carriage_return = False
    if capture.is_discarding_oversized_event:
        capture.event_buffer = ""
        capture.is_discarding_oversized_event = False
        return
    if not capture.event_buffer:
        return
    stream_format = _stream_event_format(protocol, capture, "")
    if stream_format == "ndjson":
        _drain_ndjson_event_buffer(protocol, capture, stream_started_at, is_final=True)
    else:
        _drain_sse_event_buffer(protocol, capture, stream_started_at, is_final=True)


def _stream_event_format(
    protocol: ProtocolKind, capture: StreamCapture, pending_text: str
) -> str:
    del protocol, pending_text
    if capture.event_format is not None:
        return capture.event_format
    capture.event_format = "sse"
    return capture.event_format


def _to_lf_stream_chunk(capture: StreamCapture, text: str) -> str:
    if capture.event_pending_carriage_return:
        text = f"\r{text}"
        capture.event_pending_carriage_return = False
    if text.endswith("\r"):
        text = text[:-1]
        capture.event_pending_carriage_return = True
    return to_lf_line_endings(text)


def _raw_prefix_length_for_lf_text(
    raw_text: str,
    lf_prefix_length: int,
    *,
    had_pending_carriage_return: bool,
) -> int:
    if lf_prefix_length <= 0:
        return 0
    source = f"\r{raw_text}" if had_pending_carriage_return else raw_text
    source_offset = 1 if had_pending_carriage_return else 0
    lf_length = 0
    source_index = 0
    while source_index < len(source):
        if source[source_index] == "\r" and source_index + 1 < len(source):
            if source[source_index + 1] == "\n":
                source_index += 2
            else:
                source_index += 1
        else:
            source_index += 1
        lf_length += 1
        if lf_length >= lf_prefix_length:
            return max(source_index - source_offset, 0)
    return len(raw_text)


def _resume_after_oversized_event(
    capture: StreamCapture, text: str, delimiter: str
) -> str:
    pending = f"{capture.event_buffer}{text}"
    boundary_index = pending.find(delimiter)
    if boundary_index < 0:
        tail_length = len(delimiter) - 1
        capture.event_buffer = pending[-tail_length:] if tail_length else ""
        return ""
    capture.event_buffer = ""
    capture.is_discarding_oversized_event = False
    return pending[boundary_index + len(delimiter) :]


def _is_oversized_event(value: str) -> bool:
    return len(value) > _STREAM_EVENT_BUFFER_LIMIT_CHARS


def _drain_sse_event_buffer(
    protocol: ProtocolKind,
    capture: StreamCapture,
    stream_started_at: float,
    *,
    is_final: bool,
) -> int | None:
    lf_content = to_lf_line_endings(capture.event_buffer)
    blocks = lf_content.split("\n\n")
    if is_final:
        capture.event_buffer = ""
    else:
        capture.event_buffer = blocks.pop()
    processed_length = 0
    for block in blocks:
        block_length = len(block) + 2
        if protocol == ProtocolKind.OPENAI_CHAT and _is_chat_done_event(block):
            capture.protocol_completed = True
            capture.event_buffer = ""
            return processed_length + block_length
        parse_errors: list[str] = []
        # 网络分片保留原始字节，完整事件在此还原跨片的 UTF-8 字符。
        event_text = block.encode("utf-8", errors="surrogateescape").decode(
            "utf-8", errors="replace"
        )
        payloads = parse_sse_payloads(f"{event_text}\n\n", errors=parse_errors)
        for error in parse_errors:
            record_stream_parse_error(capture, error)
        for payload in payloads:
            if _record_stream_event_payload(
                protocol, capture, payload, stream_started_at
            ):
                capture.event_buffer = ""
                return processed_length + block_length
        processed_length += block_length
    return None


def _drain_ndjson_event_buffer(
    protocol: ProtocolKind,
    capture: StreamCapture,
    stream_started_at: float,
    *,
    is_final: bool,
) -> int | None:
    lf_content = to_lf_line_endings(capture.event_buffer)
    lines = lf_content.split("\n")
    if is_final:
        capture.event_buffer = ""
    else:
        capture.event_buffer = lines.pop()
    processed_length = 0
    for raw_line in lines:
        line_length = len(raw_line) + 1
        line = raw_line.strip()
        if not line:
            processed_length += line_length
            continue
        line = line.encode("utf-8", errors="surrogateescape").decode(
            "utf-8", errors="replace"
        )
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            record_stream_parse_error(capture, f"invalid NDJSON: {exc.msg}")
            processed_length += line_length
            continue
        except (RecursionError, ValueError):
            record_stream_parse_error(capture, "invalid NDJSON value")
            processed_length += line_length
            continue
        if isinstance(payload, dict) and _record_stream_event_payload(
            protocol, capture, payload, stream_started_at
        ):
            capture.event_buffer = ""
            return processed_length + line_length
        processed_length += line_length
    return None


def _is_chat_done_event(block: str) -> bool:
    data_lines = [
        line[5:].strip() for line in block.splitlines() if line.startswith("data:")
    ]
    return data_lines == ["[DONE]"]


def _record_stream_event_payload(
    protocol: ProtocolKind,
    capture: StreamCapture,
    payload: dict[str, Any],
    stream_started_at: float,
) -> bool:
    if not capture.upstream_provider:
        capture.upstream_provider = response_provider(payload)
    if not capture.has_seen_first_chunk and stream_payload_has_output(
        protocol, payload
    ):
        _mark_stream_first_chunk(capture, stream_started_at)
    error_message = stream_payload_error_message(protocol, payload)
    if error_message is not None:
        message, category, cooldown_seconds = error_message
        record_stream_error(
            capture,
            message,
            status_code=200,
            category=category,
            cooldown_seconds=cooldown_seconds,
            error_body=json.dumps(payload, ensure_ascii=False),
        )
    is_terminal = error_message is not None or _record_stream_completion(
        protocol, capture, payload
    )
    try:
        parsed = extract_usage_from_payload(protocol, payload)
    except ValueError as exc:
        record_stream_parse_error(capture, str(exc))
        return is_terminal
    if parsed["resolved_model"]:
        capture.resolved_model = str(parsed["resolved_model"])
    for key in (
        "input_tokens",
        "image_input_tokens",
        "cache_read_input_tokens",
        "cache_write_input_tokens",
        "output_tokens",
        "total_tokens",
    ):
        value = parsed[key]
        assert isinstance(value, int)
        if value:
            setattr(capture, key, max(getattr(capture, key), value))
    return is_terminal


def stream_payload_error_message(
    protocol: ProtocolKind, payload: dict[str, Any]
) -> tuple[str, ErrorCategory, float | None] | None:
    event_type = payload.get("type")
    error: Any
    if protocol == ProtocolKind.OPENAI_RESPONSES:
        if event_type == "response.failed":
            response = payload.get("response")
            error = response.get("error") if isinstance(response, dict) else None
        elif event_type == "error":
            error = payload.get("error") or payload
        else:
            return None
    elif protocol == ProtocolKind.ANTHROPIC:
        if event_type != "error":
            return None
        error = payload.get("error")
    elif protocol in (
        ProtocolKind.OPENAI_CHAT,
        ProtocolKind.OPENAI_IMAGE,
        ProtocolKind.GEMINI,
    ):
        if "error" not in payload and event_type != "error":
            return None
        error = payload.get("error") or payload
    else:
        return None

    message = error.get("message") if isinstance(error, dict) else error
    if not isinstance(message, str) or not message.strip():
        message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        message = str(event_type or "error")
    category = _infer_stream_error_category(error)
    cooldown_seconds = _extract_stream_cooldown_seconds(error)
    return (
        f"{protocol.value} stream failed: {message.strip()}",
        category,
        cooldown_seconds,
    )


_RATE_LIMIT_MARKERS = (
    "rate_limit",
    "rate_limit_exceeded",
    "rate limit",
    "throttl",
    "too many requests",
    "too_many_requests",
    "quota_exceeded",
    "resource_exhausted",
)
_AUTH_MARKERS = (
    "authentication",
    "unauthenticated",
    "unauthorized",
    "permission_denied",
    "forbidden",
    "invalid_api_key",
    "invalid_api",
)
_NOT_FOUND_MARKERS = (
    "model_not_found",
    "model_not_available",
    "not_found",
)
_SERVER_MARKERS = (
    "overloaded",
    "capacity",
    "unavailable",
    "server_error",
    "internal_error",
)


def _extract_stream_cooldown_seconds(error_obj: Any) -> float | None:
    if not isinstance(error_obj, dict):
        return None
    for key in ("retry_after", "retry-after", "reset_in", "cooldown_seconds"):
        value = parse_cooldown_seconds(error_obj.get(key))
        if value is not None:
            return value
    for key in ("cooldown_until", "reset_at", "resetAt"):
        value = parse_cooldown_seconds(error_obj.get(key), absolute=True)
        if value is not None:
            return value
    return None


def _infer_stream_error_category(error_obj: Any) -> ErrorCategory:
    if error_obj is None:
        return ErrorCategory.SERVER
    try:
        serialized = json.dumps(error_obj, ensure_ascii=False).lower()
    except (TypeError, ValueError):
        return ErrorCategory.SERVER
    if any(marker in serialized for marker in _RATE_LIMIT_MARKERS):
        return ErrorCategory.RATE_LIMIT
    if any(marker in serialized for marker in _AUTH_MARKERS):
        return ErrorCategory.AUTH
    if any(marker in serialized for marker in _NOT_FOUND_MARKERS):
        return ErrorCategory.NOT_FOUND
    if any(marker in serialized for marker in _SERVER_MARKERS):
        return ErrorCategory.SERVER
    return ErrorCategory.SERVER


def stream_capture_usage(capture: StreamCapture | None) -> dict[str, int | str | None]:
    if capture is None:
        return dict(EMPTY_USAGE)
    total_tokens = max(
        capture.total_tokens, capture.input_tokens + capture.output_tokens
    )
    return {
        "resolved_model": capture.resolved_model,
        "input_tokens": capture.input_tokens,
        "image_input_tokens": capture.image_input_tokens,
        "cache_read_input_tokens": capture.cache_read_input_tokens,
        "cache_write_input_tokens": capture.cache_write_input_tokens,
        "output_tokens": capture.output_tokens,
        "total_tokens": total_tokens,
    }


def join_stream_chunks(chunks: list[str]) -> str | None:
    return "".join(chunks) if chunks else None
