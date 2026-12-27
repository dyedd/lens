from __future__ import annotations

import asyncio
import codecs
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from lens_gateway.converters.stream_payloads import (
    OPENAI_RESPONSES_TERMINAL_EVENTS,
    AnthropicStreamBlock,
    ChatStreamChoice,
    ChatStreamDelta,
    iter_gemini_candidates,
    iter_gemini_content_parts,
    parse_anthropic_stream_payload,
    parse_chat_stream_payload,
    parse_ndjson_payload,
    parse_ndjson_payloads,
    parse_sse_payloads,
    to_lf_line_endings,
)
from lens_gateway.core.cooldown_rules import CompiledCooldownDetectionRule
from lens_gateway.core.upstream_attribution import UpstreamAttribution
from lens_gateway.router.cooldown import (
    ErrorCategory,
    ErrorClassification,
    classify_error,
)

if TYPE_CHECKING:
    from lens_backend.service.runtime_types import RequestDeadline


_STREAM_CONTENT_CAPTURE_LIMIT_BYTES = 1_000_000
_STREAM_ERROR_SAMPLE_LIMIT = 20


def _new_incremental_utf8_decoder() -> codecs.IncrementalDecoder:
    """Hold partial multi-byte sequences across chunk boundaries."""
    return codecs.getincrementaldecoder("utf-8")(errors="replace")


def append_error_sample(errors: list[str] | None, message: str) -> None:
    if errors is None or not message or message in errors:
        return
    if len(errors) < _STREAM_ERROR_SAMPLE_LIMIT:
        errors.append(message)


@dataclass(slots=True, kw_only=True)
class StreamCapture:
    capture_body: bool
    deadline: RequestDeadline
    has_seen_first_chunk: bool = False
    chat_expected_choices: int = 1
    chat_finished_choices: set[int] = field(default_factory=set)
    first_token_latency_ms: int = 0
    response_content_chunks: list[str] = field(default_factory=list)
    response_content_bytes: int = 0
    is_response_content_truncated: bool = False
    client_response_content_chunks: list[str] = field(default_factory=list)
    client_response_content_bytes: int = 0
    is_client_response_content_truncated: bool = False
    event_buffer: str = ""
    event_format: str | None = None
    event_pending_carriage_return: bool = False
    is_discarding_oversized_event: bool = False
    is_client_stream_completed: bool = False
    protocol_completed: bool = False
    is_client_disconnected: bool = False
    is_admin_cancelled: bool = False
    first_token_update_task: asyncio.Task[None] | None = None
    parse_errors: list[str] = field(default_factory=list)
    input_tokens: int = 0
    image_input_tokens: int = 0
    image_count: int = 0
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    attribution: UpstreamAttribution = field(default_factory=UpstreamAttribution)
    resolved_model: str | None = None
    errors: list[str] = field(default_factory=list)
    request_log_id: int | None = None
    stream_started_at: float = 0.0
    route_started_revision: int = -1
    route_cursor_key: str = ""
    route_was_probe: bool = False
    error_status_code: int | None = None
    error_classification: ErrorClassification | None = None
    detection_rules: tuple[CompiledCooldownDetectionRule, ...] = ()
    response_headers: Mapping[str, str] = field(default_factory=dict)
    skip_route_failure: bool = False
    content_decoder: codecs.IncrementalDecoder = field(
        default_factory=_new_incremental_utf8_decoder
    )
    client_content_decoder: codecs.IncrementalDecoder = field(
        default_factory=_new_incremental_utf8_decoder
    )


def capture_stream_content(
    capture: StreamCapture, text: str, *, client_response: bool = False
) -> None:
    if not capture.capture_body or not text:
        return

    if client_response:
        chunks = capture.client_response_content_chunks
        captured_bytes = capture.client_response_content_bytes
        is_truncated = capture.is_client_response_content_truncated
    else:
        chunks = capture.response_content_chunks
        captured_bytes = capture.response_content_bytes
        is_truncated = capture.is_response_content_truncated
    if is_truncated:
        return

    remaining_bytes = _STREAM_CONTENT_CAPTURE_LIMIT_BYTES - captured_bytes
    encoded = text.encode("utf-8")
    captured_text = text
    if len(encoded) > remaining_bytes:
        captured_text = encoded[:remaining_bytes].decode("utf-8", errors="ignore")
        encoded = captured_text.encode("utf-8")
        is_truncated = True
    if captured_text:
        chunks.append(captured_text)
        captured_bytes += len(encoded)

    if client_response:
        capture.client_response_content_bytes = captured_bytes
        capture.is_client_response_content_truncated = is_truncated
    else:
        capture.response_content_bytes = captured_bytes
        capture.is_response_content_truncated = is_truncated


def record_stream_error(
    capture: StreamCapture,
    message: str,
    *,
    status_code: int | None = None,
    category: ErrorCategory | None = None,
    cooldown_seconds: float | None = None,
    error_body: str | None = None,
    skip_route_failure: bool = False,
) -> None:
    if status_code is not None:
        capture.error_status_code = status_code
    if capture.error_classification is None:
        classification = classify_error(
            status_code,
            error_body or message,
            capture.detection_rules,
            capture.response_headers,
            fallback_category=category,
        )
        if classification is not None and classification.cooldown_seconds is None:
            classification = classification._replace(cooldown_seconds=cooldown_seconds)
        capture.error_classification = classification
    if skip_route_failure:
        capture.skip_route_failure = True
    append_error_sample(capture.errors, message)


def record_stream_parse_error(capture: StreamCapture, message: str) -> None:
    append_error_sample(capture.parse_errors, message)


__all__ = [
    "OPENAI_RESPONSES_TERMINAL_EVENTS",
    "AnthropicStreamBlock",
    "ChatStreamChoice",
    "ChatStreamDelta",
    "StreamCapture",
    "append_error_sample",
    "capture_stream_content",
    "iter_gemini_candidates",
    "iter_gemini_content_parts",
    "parse_anthropic_stream_payload",
    "parse_chat_stream_payload",
    "parse_ndjson_payload",
    "parse_ndjson_payloads",
    "parse_sse_payloads",
    "record_stream_error",
    "record_stream_parse_error",
    "to_lf_line_endings",
]
