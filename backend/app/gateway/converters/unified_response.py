"""Represent responses and normalized usage across chat protocols."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .unified import Citation, ContentPart, Refusal


class FinishReason(str, Enum):
    END_TURN = "end_turn"
    MAX_TOKENS = "max_tokens"
    TOOL_USE = "tool_use"
    CONTENT_FILTER = "content_filter"
    STOP_SEQUENCE = "stop_sequence"
    OTHER = "other"


class ResponseStatus(str, Enum):
    COMPLETED = "completed"
    INCOMPLETE = "incomplete"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    reasoning_tokens: int = 0
    audio_input_tokens: int = 0
    audio_output_tokens: int = 0
    accepted_prediction_tokens: int = 0
    rejected_prediction_tokens: int = 0
    # Provider-executed searches billed alongside tokens.
    web_search_requests: int = 0


@dataclass(slots=True)
class UnifiedResponse:
    id: str = ""
    model: str = ""
    parts: list[ContentPart] = field(default_factory=list)
    finish: FinishReason = FinishReason.END_TURN
    usage: Usage = field(default_factory=Usage)
    status: ResponseStatus = ResponseStatus.COMPLETED
    incomplete_reason: str = ""


__all__ = [
    "Citation",
    "FinishReason",
    "Refusal",
    "ResponseStatus",
    "UnifiedResponse",
    "Usage",
]
