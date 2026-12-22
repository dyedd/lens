"""Represent a response stream as block events followed by a finish event carrying usage."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from lens_gateway.converters.unified import (
    Citation,
    FinishReason,
    ResponseStatus,
    ToolKind,
    Usage,
)


class BlockKind(str, Enum):
    TEXT = "text"
    REASONING = "reasoning"
    TOOL_CALL = "tool_call"
    SERVER_TOOL = "server_tool"
    REFUSAL = "refusal"


@dataclass(slots=True)
class StreamStart:
    id: str = ""
    model: str = ""


@dataclass(slots=True)
class BlockStart:
    index: int
    kind: BlockKind
    call_id: str = ""
    name: str = ""
    item_id: str = ""
    status: str = ""
    tool_kind: ToolKind = ToolKind.FUNCTION
    namespace: str = ""


@dataclass(slots=True)
class TextDelta:
    index: int
    text: str


@dataclass(slots=True)
class ReasoningDelta:
    index: int
    text: str


@dataclass(slots=True)
class SignatureDelta:
    index: int
    opaque: str


@dataclass(slots=True)
class ToolCallArgsDelta:
    index: int
    arguments: str


@dataclass(slots=True)
class RefusalDelta:
    index: int
    text: str


@dataclass(slots=True)
class CitationDelta:
    index: int
    citation: Citation


@dataclass(slots=True)
class ServerToolStatusDelta:
    index: int
    status: str


@dataclass(slots=True)
class BlockStop:
    index: int


@dataclass(slots=True)
class StreamFinish:
    reason: FinishReason = FinishReason.END_TURN
    usage: Usage = field(default_factory=Usage)
    status: ResponseStatus = ResponseStatus.COMPLETED
    incomplete_reason: str = ""


@dataclass(slots=True)
class StreamError:
    message: str


type StreamEvent = (
    StreamStart
    | BlockStart
    | TextDelta
    | ReasoningDelta
    | SignatureDelta
    | ToolCallArgsDelta
    | RefusalDelta
    | CitationDelta
    | ServerToolStatusDelta
    | BlockStop
    | StreamFinish
    | StreamError
)
