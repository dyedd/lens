"""Parse and serialize Responses stream events."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Literal

from lens_gateway.converters import capabilities
from lens_gateway.converters.responses_common import (
    decode_reasoning_item,
    encode_reasoning_item,
    is_reasoning_envelope,
    raise_for_failed_response,
    validate_terminal_response,
)
from lens_gateway.converters.spoke_responses import (
    _responses_finish_reason,
    _responses_usage,
    _responses_usage_wire,
)
from lens_gateway.converters.sse import format_sse_event, parse_sse_json_stream
from lens_gateway.converters.unified import FinishReason, ToolKind, Usage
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


async def parse_responses_stream(
    raw_iterator: AsyncIterator[bytes],
) -> AsyncIterator[StreamEvent]:
    text_blocks: dict[tuple[int, int], int] = {}
    item_blocks: dict[int, int] = {}
    open_blocks: set[int] = set()
    next_index = 0
    started = False
    message_id = ""

    def allocate() -> int:
        nonlocal next_index
        index = next_index
        next_index += 1
        open_blocks.add(index)
        return index

    async for payload in parse_sse_json_stream(raw_iterator):
        response = payload.get("response")
        event_type = payload.get("type")
        if isinstance(response, Mapping) and not started:
            started = True
            message_id = text_value(response.get("id"))
            yield StreamStart(id=message_id, model=text_value(response.get("model")))
        if event_type == "response.reasoning_summary_text.delta":
            output_index = _event_int(payload, "output_index")
            index = item_blocks.get(output_index)
            if index is None:
                index = allocate()
                item_blocks[output_index] = index
                yield BlockStart(index=index, kind=BlockKind.REASONING)
            yield ReasoningDelta(index=index, text=text_value(payload.get("delta")))
        elif event_type in {"response.output_text.delta", "response.refusal.delta"}:
            is_refusal = event_type == "response.refusal.delta"
            key = (
                _event_int(payload, "output_index"),
                _event_int(payload, "content_index"),
            )
            index = text_blocks.get(key)
            if index is None:
                index = allocate()
                text_blocks[key] = index
                yield BlockStart(
                    index=index,
                    kind=BlockKind.REFUSAL if is_refusal else BlockKind.TEXT,
                )
            text = text_value(payload.get("delta"))
            if is_refusal:
                yield RefusalDelta(index=index, text=text)
            else:
                yield TextDelta(index=index, text=text)
        elif event_type == "response.output_item.added":
            item = payload.get("item")
            if isinstance(item, Mapping) and item.get("type") == "function_call":
                index = allocate()
                item_blocks[_event_int(payload, "output_index")] = index
                yield BlockStart(
                    index=index,
                    kind=BlockKind.TOOL_CALL,
                    call_id=text_value(item.get("call_id")),
                    name=text_value(item.get("name")),
                )
        elif event_type == "response.function_call_arguments.delta":
            index = item_blocks.get(_event_int(payload, "output_index"))
            if index is None:
                raise ValueError("Responses arguments arrived before function_call")
            yield ToolCallArgsDelta(
                index=index, arguments=text_value(payload.get("delta"))
            )
        elif event_type == "response.output_item.done":
            item = payload.get("item")
            if isinstance(item, Mapping) and item.get("type") == "reasoning":
                output_index = _event_int(payload, "output_index")
                index = item_blocks.get(output_index)
                if index is None:
                    index = allocate()
                    item_blocks[output_index] = index
                    yield BlockStart(index=index, kind=BlockKind.REASONING)
                yield SignatureDelta(index=index, opaque=encode_reasoning_item(item))
            index = item_blocks.get(_event_int(payload, "output_index"))
            if index is not None and index in open_blocks:
                open_blocks.discard(index)
                yield BlockStop(index=index)
        elif event_type in {"response.completed", "response.incomplete"}:
            if not isinstance(response, Mapping):
                raise ValueError(f"Invalid {event_type} event")
            output = validate_terminal_response(response)
            usage = response.get("usage")
            yield StreamFinish(
                reason=_responses_finish_reason(response, output),
                usage=_responses_usage(usage if isinstance(usage, Mapping) else {}),
            )
            return
        elif event_type in {"response.failed", "error"}:
            raise_for_failed_response(response if isinstance(response, Mapping) else {})
            message = text_value(payload.get("message"))
            error = payload.get("error")
            if not message and isinstance(error, Mapping):
                message = text_value(error.get("message"))
            raise ValueError(message or "Responses stream failed")
    raise ValueError("Responses stream ended before terminal event")


async def serialize_responses_stream(
    events: AsyncIterator[StreamEvent], original_model: str
) -> AsyncIterator[bytes]:
    state = _ResponsesStreamState(
        response_id=f"resp_{uuid.uuid4().hex[:24]}",
        message_id=f"msg_{uuid.uuid4().hex[:24]}",
        created_at=int(time.time()),
        model=original_model,
    )
    for event in state.start_events():
        yield event
    async for event in events:
        if isinstance(event, StreamStart):
            continue
        if isinstance(event, BlockStart):
            if event.kind == BlockKind.TOOL_CALL:
                state.tool_calls[event.index] = _ResponsesToolCall(event)
        elif isinstance(event, TextDelta | RefusalDelta):
            for frame in state._content_events(
                "refusal" if isinstance(event, RefusalDelta) else "output_text",
                event.text,
            ):
                yield frame
        elif isinstance(event, CitationDelta):
            if event.citation.url:
                for frame in state._content_events(
                    "output_text", f" [{event.citation.url}]"
                ):
                    yield frame
        elif isinstance(event, ServerToolStatusDelta):
            continue
        elif isinstance(event, ToolCallArgsDelta):
            for frame in state._tool_events(event.index, event.arguments):
                yield frame
        elif isinstance(event, ReasoningDelta):
            for frame in state._reasoning_events(event.text):
                yield frame
        elif isinstance(event, SignatureDelta):
            for frame in state._reasoning_signature_events(event.opaque):
                yield frame
        elif isinstance(event, StreamFinish):
            for index, tool_call in sorted(state.tool_calls.items()):
                identity = tool_call.identity
                if tool_call.output_index is not None or not (
                    identity.call_id or identity.name
                ):
                    continue
                for frame in state._tool_events(index, "{}"):
                    yield frame
            for frame in state.finish_events(event.reason, event.usage):
                yield frame
            yield b"data: [DONE]\n\n"
            return
    raise ValueError("Unified stream ended before finish event")


def _event_int(payload: Mapping[str, object], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Responses event must contain {key}")
    return value


@dataclass(slots=True)
class _ResponsesToolCall:
    identity: BlockStart
    argument_parts: list[str] = field(default_factory=list)
    emitted_argument_parts: int = 0
    output_index: int | None = None
    announced: bool = False

    @property
    def arguments(self) -> str:
        return "".join(self.argument_parts)

    def take_argument_delta(self) -> str:
        delta = "".join(self.argument_parts[self.emitted_argument_parts :])
        self.emitted_argument_parts = len(self.argument_parts)
        return delta


@dataclass(slots=True)
class _ResponsesStreamState:
    response_id: str
    message_id: str
    created_at: int
    model: str
    reasoning_output_index: int | None = None
    reasoning_parts: list[str] = field(default_factory=list)
    reasoning_signature: str = ""
    message_output_index: int | None = None
    message_content: list[dict[str, object]] = field(default_factory=list)
    content_deltas: list[str] = field(default_factory=list)
    tool_calls: dict[int, _ResponsesToolCall] = field(default_factory=dict)
    next_output_index: int = 0
    sequence_number: int = 0

    def start_events(self) -> list[bytes]:
        return [
            self.event(
                event_type,
                response=self.response(status="in_progress", output=[], usage=None),
            )
            for event_type in ("response.created", "response.in_progress")
        ]

    def finish_events(self, reason: FinishReason, usage: Usage) -> list[bytes]:
        incomplete_reason = {
            FinishReason.MAX_TOKENS: "max_output_tokens",
            FinishReason.CONTENT_FILTER: "content_filter",
        }.get(reason)
        status = "incomplete" if incomplete_reason else "completed"
        events: list[bytes] = []
        output_by_index: dict[int, dict[str, object]] = {}

        reasoning_events, reasoning_output = self._finish_reasoning()
        events.extend(reasoning_events)
        if reasoning_output is not None:
            output_index, item = reasoning_output
            output_by_index[output_index] = item

        message_events, message_output = self._finish_message(status)
        events.extend(message_events)
        if message_output is not None:
            output_index, item = message_output
            output_by_index[output_index] = item

        for _, tool_call in sorted(self.tool_calls.items()):
            if tool_call.output_index is None:
                continue
            tool_events, output_index, item = self._finish_tool(tool_call, status)
            events.extend(tool_events)
            output_by_index[output_index] = item

        response = self.response(
            status=status,
            output=[output_by_index[index] for index in sorted(output_by_index)],
            usage=_responses_usage_wire(usage),
        )
        if incomplete_reason is not None:
            response["incomplete_details"] = {"reason": incomplete_reason}
        terminal_type = (
            "response.completed" if status == "completed" else "response.incomplete"
        )
        events.append(self.event(terminal_type, response=response))
        return events

    def _reasoning_item_id(self) -> str:
        return f"rs_{self.response_id.removeprefix('resp_')}"

    def _ensure_reasoning_started(self) -> list[bytes]:
        if self.reasoning_output_index is not None:
            return []
        self.reasoning_output_index = self.allocate_output_index()
        return [
            self.event(
                "response.output_item.added",
                output_index=self.reasoning_output_index,
                item={
                    "id": self._reasoning_item_id(),
                    "type": "reasoning",
                    "status": "in_progress",
                    "summary": [],
                },
            ),
            self.event(
                "response.reasoning_summary_part.added",
                output_index=self.reasoning_output_index,
                summary_index=0,
                part={"type": "summary_text", "text": ""},
            ),
        ]

    def _reasoning_events(self, delta: str) -> list[bytes]:
        if not delta:
            return []
        if not isinstance(delta, str):
            raise ValueError("Reasoning delta must be a string")
        events = self._ensure_reasoning_started()
        self.reasoning_parts.append(delta)
        events.append(
            self.event(
                "response.reasoning_summary_text.delta",
                output_index=self.reasoning_output_index,
                summary_index=0,
                delta=delta,
            )
        )
        return events

    def _reasoning_signature_events(self, value: str) -> list[bytes]:
        if not isinstance(value, str) or not value:
            return []
        events = self._ensure_reasoning_started()
        self.reasoning_signature = value
        return events

    def _reasoning_item(self) -> dict[str, object]:
        if self.reasoning_signature and is_reasoning_envelope(self.reasoning_signature):
            decoded = decode_reasoning_item(self.reasoning_signature)
            if decoded is not None:
                return decoded
        text = "".join(self.reasoning_parts)
        return {
            "id": self._reasoning_item_id(),
            "type": "reasoning",
            "status": "completed",
            "summary": [
                {"type": "summary_text", "text": part}
                for part in text.split("\n\n")
                if part
            ],
        }

    def _finish_reasoning(
        self,
    ) -> tuple[list[bytes], tuple[int, dict[str, object]] | None]:
        if self.reasoning_output_index is None:
            return [], None
        text = "".join(self.reasoning_parts)
        item = self._reasoning_item()
        events = [
            self.event(
                "response.reasoning_summary_text.done",
                output_index=self.reasoning_output_index,
                summary_index=0,
                text=text,
            ),
            self.event(
                "response.reasoning_summary_part.done",
                output_index=self.reasoning_output_index,
                summary_index=0,
                part={"type": "summary_text", "text": text},
            ),
            self.event(
                "response.output_item.done",
                output_index=self.reasoning_output_index,
                item=item,
            ),
        ]
        return events, (self.reasoning_output_index, item)

    def _content_events(
        self, part_type: Literal["output_text", "refusal"], delta: str
    ) -> list[bytes]:
        if not delta:
            return []
        if not isinstance(delta, str):
            raise ValueError("Content delta must be a string")
        events: list[bytes] = []
        if self.message_output_index is None:
            self.message_output_index = self.allocate_output_index()
            events.append(
                self.event(
                    "response.output_item.added",
                    output_index=self.message_output_index,
                    item={
                        "id": self.message_id,
                        "type": "message",
                        "status": "in_progress",
                        "role": "assistant",
                        "content": [],
                    },
                )
            )
        if not self.message_content or self.message_content[-1]["type"] != part_type:
            if self.message_content:
                events.extend(self._finish_content_part())
            part = (
                {"type": "refusal", "refusal": ""}
                if part_type == "refusal"
                else {"type": "output_text", "text": "", "annotations": []}
            )
            self.message_content.append(part)
            events.append(
                self._content_part_event(
                    "response.content_part.added",
                    part=part,
                )
            )
        self.content_deltas.append(delta)
        events.append(
            self._content_part_event(f"response.{part_type}.delta", delta=delta)
        )
        return events

    def _content_part_event(self, event_type: str, **payload: object) -> bytes:
        if event_type in {"response.output_text.delta", "response.output_text.done"}:
            payload["logprobs"] = []
        return self.event(
            event_type,
            item_id=self.message_id,
            output_index=self.message_output_index,
            content_index=len(self.message_content) - 1,
            **payload,
        )

    def _tool_events(self, index: int, arguments: str) -> list[bytes]:
        tool_call = self.tool_calls[index]
        tool_call.argument_parts.append(arguments)
        if tool_call.output_index is None:
            tool_call.output_index = self.allocate_output_index()
        events: list[bytes] = []
        identity = tool_call.identity
        if not tool_call.announced and identity.call_id and identity.name:
            events.append(self._announce_tool(tool_call))
        if tool_call.announced and identity.tool_kind is not ToolKind.CUSTOM:
            arguments_delta = tool_call.take_argument_delta()
            if arguments_delta:
                events.append(self._tool_arguments_event(tool_call, arguments_delta))
        return events

    def _finish_content_part(self) -> list[bytes]:
        part = self.message_content[-1]
        part_type = part["type"]
        field_name = "refusal" if part_type == "refusal" else "text"
        text = "".join(self.content_deltas)
        self.content_deltas.clear()
        part[field_name] = text
        return [
            self._content_part_event(
                f"response.{part_type}.done", **{field_name: text}
            ),
            self._content_part_event("response.content_part.done", part=part),
        ]

    def _finish_message(
        self, status: str
    ) -> tuple[list[bytes], tuple[int, dict[str, object]] | None]:
        if self.message_output_index is None:
            return [], None
        events = self._finish_content_part()
        item = {
            "id": self.message_id,
            "type": "message",
            "status": status,
            "role": "assistant",
            "content": self.message_content,
        }
        events.append(
            self.event(
                "response.output_item.done",
                output_index=self.message_output_index,
                item=item,
            )
        )
        return events, (self.message_output_index, item)

    def _finish_tool(
        self, tool_call: _ResponsesToolCall, status: str
    ) -> tuple[list[bytes], int, dict[str, object]]:
        events: list[bytes] = []
        if not tool_call.announced:
            events.append(self._announce_tool(tool_call))
        output_index = tool_call.output_index
        if output_index is None:
            raise ValueError("Tool call stream ended without an output index")
        item = _tool_item(self, tool_call, status=status)
        if item["type"] == "custom_tool_call":
            raw_input = item["input"]
            if raw_input:
                events.append(
                    self.event(
                        "response.custom_tool_call_input.delta",
                        item_id=item["id"],
                        output_index=output_index,
                        delta=raw_input,
                    )
                )
            events.append(
                self.event(
                    "response.custom_tool_call_input.done",
                    item_id=item["id"],
                    output_index=output_index,
                    input=raw_input,
                )
            )
        else:
            arguments_delta = tool_call.take_argument_delta()
            if arguments_delta:
                events.append(self._tool_arguments_event(tool_call, arguments_delta))
            events.append(
                self.event(
                    "response.function_call_arguments.done",
                    item_id=item["id"],
                    output_index=output_index,
                    arguments=tool_call.arguments,
                )
            )
        events.append(
            self.event(
                "response.output_item.done",
                output_index=output_index,
                item=item,
            )
        )
        return events, output_index, item

    def _announce_tool(self, tool_call: _ResponsesToolCall) -> bytes:
        event = self.event(
            "response.output_item.added",
            output_index=tool_call.output_index,
            item=_tool_item(self, tool_call, status="in_progress"),
        )
        tool_call.announced = True
        return event

    def _tool_arguments_event(self, tool_call: _ResponsesToolCall, delta: str) -> bytes:
        return self.event(
            "response.function_call_arguments.delta",
            item_id=_tool_item_id(self, tool_call),
            output_index=tool_call.output_index,
            delta=delta,
        )

    def allocate_output_index(self) -> int:
        output_index = self.next_output_index
        self.next_output_index += 1
        return output_index

    def event(self, event_type: str, **payload: object) -> bytes:
        data = {
            "type": event_type,
            "sequence_number": self.sequence_number,
            **payload,
        }
        self.sequence_number += 1
        return format_sse_event(event_type, data)

    def response(
        self,
        *,
        status: str,
        output: list[dict[str, object]],
        usage: dict[str, object] | None,
    ) -> dict[str, object]:
        return {
            "id": self.response_id,
            "object": "response",
            "created_at": self.created_at,
            "model": self.model,
            "status": status,
            "output": output,
            "usage": usage,
        }


def _tool_item(
    state: _ResponsesStreamState,
    tool_call: _ResponsesToolCall,
    *,
    status: str,
) -> dict[str, object]:
    identity = tool_call.identity
    if not identity.call_id:
        raise ValueError("Tool call stream ended without id")
    if not identity.name:
        raise ValueError("Tool call stream ended without a name")
    item = {
        "id": _tool_item_id(state, tool_call),
        "status": status,
        "name": identity.name,
        "call_id": identity.call_id,
    }
    if identity.namespace:
        item["namespace"] = identity.namespace
    if identity.tool_kind is ToolKind.CUSTOM:
        item["type"] = "custom_tool_call"
        item["input"] = (
            capabilities.unwrap_custom_tool_input(tool_call.arguments)
            if status != "in_progress"
            else ""
        )
    else:
        item["type"] = "function_call"
        item["arguments"] = tool_call.arguments if status != "in_progress" else ""
    return item


def _tool_item_id(state: _ResponsesStreamState, tool_call: _ResponsesToolCall) -> str:
    identity = tool_call.identity
    prefix = "ctc" if identity.tool_kind is ToolKind.CUSTOM else "fc"
    return f"{prefix}_{state.response_id.removeprefix('resp_')}_{identity.index}"
