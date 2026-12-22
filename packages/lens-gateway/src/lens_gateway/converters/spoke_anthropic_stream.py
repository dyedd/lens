"""Parse and serialize Anthropic stream events."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import aclosing
from typing import Any

from lens_gateway.converters.responses_common import is_reasoning_envelope
from lens_gateway.converters.signatures import FOREIGN_THINKING_SIGNATURE
from lens_gateway.converters.spoke_anthropic import (
    _anthropic_finish_reason,
    _anthropic_stop_reason,
    _anthropic_usage,
    _anthropic_usage_wire,
    _citation_to_anthropic,
)
from lens_gateway.converters.sse import (
    anthropic_block_delta,
    anthropic_block_start,
    anthropic_block_stop,
    format_sse_event,
    parse_sse_json_stream,
)
from lens_gateway.converters.unified import Usage
from lens_gateway.converters.unified_stream import (
    BlockKind,
    BlockStart,
    BlockStop,
    CitationDelta,
    ReasoningDelta,
    RefusalDelta,
    ServerToolStatusDelta,
    SignatureDelta,
    StreamEvent,
    StreamFinish,
    StreamStart,
    TextDelta,
    ToolCallArgsDelta,
)
from lens_gateway.converters.validation import text_value


async def parse_anthropic_stream(
    raw_iterator: AsyncIterator[bytes],
) -> AsyncIterator[StreamEvent]:
    state = _AnthropicParseState()
    async with aclosing(parse_sse_json_stream(raw_iterator)) as payloads:
        async for payload in payloads:
            if payload.get("type") == "message_stop":
                break
            for event in state.update(payload):
                yield event
        else:
            raise ValueError("Anthropic stream ended before message_stop")
    yield state.finish()


class _AnthropicParseState:
    def __init__(self) -> None:

        self.message_id = ""
        self.model = ""
        self.started = False
        self.block_index: dict[int, int] = {}
        self.next_index = 0
        self.stop_reason: Any = None
        self.usage = Usage()

    def update(self, payload: Mapping[str, Any]) -> list[StreamEvent]:

        event_type = payload.get("type")
        events: list[StreamEvent] = []
        if event_type == "message_start":
            message = payload.get("message")
            if isinstance(message, Mapping):
                self.message_id = text_value(message.get("id"))
                self.model = text_value(message.get("model"))
                usage = message.get("usage")
                if isinstance(usage, Mapping):
                    self.usage = _merge_usage(self.usage, _anthropic_usage(usage))
            if not self.started:
                self.started = True
                events.append(StreamStart(id=self.message_id, model=self.model))
            return events
        if event_type == "content_block_start":
            index = _event_index(payload, "index")
            block = payload.get("content_block")
            if not isinstance(block, Mapping):
                raise ValueError("Anthropic content_block_start must contain a block")
            block_type = block.get("type")
            unified_index = self._allocate(index)
            if block_type == "text":
                events.append(BlockStart(index=unified_index, kind=BlockKind.TEXT))
            elif block_type == "thinking":
                events.append(BlockStart(index=unified_index, kind=BlockKind.REASONING))
            elif block_type == "redacted_thinking":
                events.append(BlockStart(index=unified_index, kind=BlockKind.REASONING))
                data = text_value(block.get("data"))
                if data:
                    events.append(SignatureDelta(index=unified_index, opaque=data))
            elif block_type == "tool_use":
                events.append(
                    BlockStart(
                        index=unified_index,
                        kind=BlockKind.TOOL_CALL,
                        call_id=text_value(block.get("id")),
                        name=text_value(block.get("name")),
                    )
                )
            return events
        if event_type == "content_block_delta":
            index = _event_index(payload, "index")
            delta = payload.get("delta")
            if not isinstance(delta, Mapping):
                raise ValueError("Anthropic content_block_delta must contain a delta")
            unified_index = self.block_index.get(index)
            if unified_index is None:
                raise ValueError("Anthropic delta arrived before content_block_start")
            delta_type = delta.get("type")
            if delta_type == "text_delta":
                events.append(
                    TextDelta(index=unified_index, text=text_value(delta.get("text")))
                )
            elif delta_type == "thinking_delta":
                events.append(
                    ReasoningDelta(
                        index=unified_index, text=text_value(delta.get("thinking"))
                    )
                )
            elif delta_type == "signature_delta":
                events.append(
                    SignatureDelta(
                        index=unified_index, opaque=text_value(delta.get("signature"))
                    )
                )
            elif delta_type == "input_json_delta":
                events.append(
                    ToolCallArgsDelta(
                        index=unified_index,
                        arguments=text_value(delta.get("partial_json")),
                    )
                )
            return events
        if event_type == "content_block_stop":
            index = _event_index(payload, "index")
            unified_index = self.block_index.get(index)
            if unified_index is None:
                raise ValueError(
                    "Anthropic block stop arrived before content_block_start"
                )
            return [BlockStop(index=unified_index)]
        if event_type == "error":
            error = payload.get("error")
            message = (
                text_value(error.get("message")) if isinstance(error, Mapping) else ""
            )
            detail = text_value(error.get("type")) if isinstance(error, Mapping) else ""
            label = f"{detail}: {message}" if detail and message else message or detail
            raise ValueError(f"Anthropic upstream error: {label or 'unknown error'}")
        if event_type == "message_delta":
            delta = payload.get("delta")
            if isinstance(delta, Mapping) and delta.get("stop_reason"):
                self.stop_reason = delta.get("stop_reason")
            usage = payload.get("usage")
            if isinstance(usage, Mapping):
                self.usage = _merge_usage(self.usage, _anthropic_usage(usage))
            return events
        return events

    def _allocate(self, index: int) -> int:
        unified_index = self.next_index
        self.next_index += 1
        self.block_index[index] = unified_index
        return unified_index

    def finish(self) -> StreamFinish:
        if not self.started:
            raise ValueError("Anthropic stream ended before message_start")
        return StreamFinish(
            reason=_anthropic_finish_reason(self.stop_reason), usage=self.usage
        )


def serialize_anthropic_stream(
    events: AsyncIterator[Any],
    original_model: str,
) -> AsyncIterator[bytes]:
    return _anthropic_serializer(events, original_model)


async def _anthropic_serializer(
    events: AsyncIterator[Any],
    original_model: str,
) -> AsyncIterator[bytes]:
    kind_by_index: dict[int, BlockKind] = {}
    started = False
    message_id = f"msg_{uuid.uuid4().hex[:24]}"
    model = original_model
    open_blocks: set[int] = set()
    signed_blocks: set[int] = set()

    def message_start() -> bytes:
        return format_sse_event(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": message_id,
                    "type": "message",
                    "role": "assistant",
                    "model": model,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": 0, "output_tokens": 0},
                },
            },
        )

    def block_stop_frames(index: int) -> Iterator[bytes]:
        if (
            kind_by_index.get(index) == BlockKind.REASONING
            and index not in signed_blocks
        ):
            yield anthropic_block_delta(
                index,
                {"type": "signature_delta", "signature": FOREIGN_THINKING_SIGNATURE},
            )
        yield anthropic_block_stop(index)

    async for event in events:
        if isinstance(event, StreamStart):
            message_id = event.id or message_id
            model = event.model or model
            if not started:
                started = True
                yield message_start()
                yield format_sse_event("ping", {"type": "ping"})
            continue
        if isinstance(event, BlockStart):
            if not started:
                started = True
                yield message_start()
                yield format_sse_event("ping", {"type": "ping"})
            kind_by_index[event.index] = event.kind
            open_blocks.add(event.index)
            if event.kind == BlockKind.TEXT:
                yield anthropic_block_start(event.index, {"type": "text", "text": ""})
            elif event.kind == BlockKind.REASONING:
                yield anthropic_block_start(
                    event.index, {"type": "thinking", "thinking": ""}
                )
            elif event.kind == BlockKind.REFUSAL:
                # note (Codex): Anthropic Messages has no separate refusal content block.
                yield anthropic_block_start(event.index, {"type": "text", "text": ""})
            elif event.kind == BlockKind.SERVER_TOOL:
                yield anthropic_block_start(
                    event.index,
                    {
                        "type": "server_tool_use",
                        "id": event.call_id,
                        "name": event.name,
                        "input": {},
                    },
                )
            else:
                yield anthropic_block_start(
                    event.index,
                    {
                        "type": "tool_use",
                        "id": event.call_id,
                        "name": event.name,
                        "input": {},
                    },
                )
            continue
        if isinstance(event, TextDelta):
            yield anthropic_block_delta(
                event.index, {"type": "text_delta", "text": event.text}
            )
            continue
        if isinstance(event, RefusalDelta):
            if event.index not in open_blocks:
                open_blocks.add(event.index)
                yield anthropic_block_start(event.index, {"type": "text", "text": ""})
            yield anthropic_block_delta(
                event.index, {"type": "text_delta", "text": event.text}
            )
            continue
        if isinstance(event, CitationDelta):
            yield anthropic_block_delta(
                event.index,
                {
                    "type": "citations_delta",
                    "citation": _citation_to_anthropic(event.citation),
                },
            )
            continue
        if isinstance(event, ServerToolStatusDelta):
            if event.status in {"completed", "failed"} and event.index in open_blocks:
                open_blocks.remove(event.index)
                yield anthropic_block_stop(event.index)
            continue
        if isinstance(event, ReasoningDelta):
            if event.index not in open_blocks and event.text:
                yield anthropic_block_start(
                    event.index, {"type": "thinking", "thinking": ""}
                )
                open_blocks.add(event.index)
            yield anthropic_block_delta(
                event.index, {"type": "thinking_delta", "thinking": event.text}
            )
            continue
        if isinstance(event, SignatureDelta):
            if kind_by_index.get(
                event.index
            ) == BlockKind.REASONING and is_reasoning_envelope(event.opaque):
                signed_blocks.add(event.index)
                yield anthropic_block_delta(
                    event.index, {"type": "signature_delta", "signature": event.opaque}
                )
            continue
        if isinstance(event, ToolCallArgsDelta):
            yield anthropic_block_delta(
                event.index,
                {"type": "input_json_delta", "partial_json": event.arguments},
            )
            continue
        if isinstance(event, BlockStop):
            open_blocks.discard(event.index)
            for frame in block_stop_frames(event.index):
                yield frame
            continue
        if isinstance(event, StreamFinish):
            if not started:
                started = True
                yield message_start()
                yield format_sse_event("ping", {"type": "ping"})
            for index in sorted(open_blocks):
                for frame in block_stop_frames(index):
                    yield frame
            open_blocks.clear()
            has_tools = any(
                kind in {BlockKind.TOOL_CALL, BlockKind.SERVER_TOOL}
                for kind in kind_by_index.values()
            )
            yield format_sse_event(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {
                        "stop_reason": _anthropic_stop_reason(
                            event.reason, has_tools=has_tools
                        ),
                        "stop_sequence": None,
                    },
                    "usage": {
                        **_anthropic_usage_wire(event.usage),
                        "output_tokens": event.usage.output_tokens,
                    },
                },
            )
            yield format_sse_event("message_stop", {"type": "message_stop"})
            return
    for index in sorted(open_blocks):
        yield anthropic_block_stop(index)


def _event_index(payload: Mapping[str, Any], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Anthropic event must contain {key}")
    return value


def _merge_usage(first: Usage, second: Usage) -> Usage:
    return Usage(
        input_tokens=second.input_tokens or first.input_tokens,
        output_tokens=second.output_tokens or first.output_tokens,
        cached_input_tokens=second.cached_input_tokens or first.cached_input_tokens,
        cache_creation_input_tokens=(
            second.cache_creation_input_tokens or first.cache_creation_input_tokens
        ),
        reasoning_tokens=second.reasoning_tokens or first.reasoning_tokens,
    )
