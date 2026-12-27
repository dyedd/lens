from __future__ import annotations

import asyncio
import logging

from lens_gateway.converters.stream_payloads import (
    OPENAI_RESPONSES_TERMINAL_EVENTS,
    iter_gemini_candidates,
)
from lens_gateway.models.protocols import ProtocolKind

from lens_backend.service.app_state import app_state
from lens_backend.service.request_support import elapsed_ms
from lens_backend.service.streaming.capture import StreamCapture

logger = logging.getLogger(__name__)


def _record_chat_stream_finish_reasons(
    capture: StreamCapture, payload: dict[str, object]
) -> None:
    choices = payload.get("choices")
    if not isinstance(choices, list):
        return
    for choice in choices:
        if not isinstance(choice, dict) or choice.get("finish_reason") is None:
            continue
        index = choice.get("index", 0)
        if isinstance(index, bool) or not isinstance(index, int):
            index = 0
        if 0 <= index < capture.chat_expected_choices:
            capture.chat_finished_choices.add(index)


def _record_stream_completion(
    protocol: ProtocolKind, capture: StreamCapture, payload: dict[str, object]
) -> bool:
    if protocol == ProtocolKind.OPENAI_CHAT:
        _record_chat_stream_finish_reasons(capture, payload)
        capture.protocol_completed = (
            len(capture.chat_finished_choices) >= capture.chat_expected_choices
        )
        return False
    if protocol == ProtocolKind.OPENAI_RESPONSES:
        event_type = payload.get("type")
        response_payload = payload.get("response")
        is_terminal = event_type in OPENAI_RESPONSES_TERMINAL_EVENTS and isinstance(
            response_payload, dict
        )
        if is_terminal:
            capture.protocol_completed = True
        return is_terminal
    if protocol == ProtocolKind.ANTHROPIC:
        is_terminal = payload.get("type") == "message_stop"
        if is_terminal:
            capture.protocol_completed = True
        return is_terminal
    if protocol == ProtocolKind.OPENAI_IMAGE:
        if payload.get("type") in (
            "image_generation.completed",
            "image_edit.completed",
        ):
            capture.image_count += 1
            capture.protocol_completed = True
        return False
    if protocol != ProtocolKind.GEMINI:
        return False
    feedback = payload.get("promptFeedback")
    if (isinstance(feedback, dict) and feedback.get("blockReason")) or any(
        candidate.get("finishReason") for candidate in iter_gemini_candidates(payload)
    ):
        capture.protocol_completed = True
    return False


def _mark_stream_first_chunk(capture: StreamCapture, stream_started_at: float) -> None:
    if capture.has_seen_first_chunk:
        return
    capture.has_seen_first_chunk = True
    capture.first_token_latency_ms = elapsed_ms(stream_started_at)
    request_log_id = capture.request_log_id
    if request_log_id is None:
        return
    capture.first_token_update_task = asyncio.create_task(
        _persist_stream_first_token_latency(
            request_log_id=request_log_id,
            first_token_latency_ms=capture.first_token_latency_ms,
            latency_ms=elapsed_ms(capture.stream_started_at or stream_started_at),
        )
    )


async def _persist_stream_first_token_latency(
    *,
    request_log_id: int,
    first_token_latency_ms: int,
    latency_ms: int,
) -> None:
    try:
        await app_state.request_log_store.commands.update_request_log_runtime(
            request_log_id,
            first_token_latency_ms=first_token_latency_ms,
            latency_ms=latency_ms,
        )
    except Exception:
        logger.warning("Failed to update stream first token latency", exc_info=True)
