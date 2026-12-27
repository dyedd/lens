"""Dispatch request, response and stream conversions between gateway protocols."""

import json
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, replace

from lens_gateway.converters import capabilities
from lens_gateway.converters.chat_stream import repair_chat_tool_call_stream
from lens_gateway.converters.responses_common import is_reasoning_envelope
from lens_gateway.converters.signatures import FOREIGN_THINKING_SIGNATURE, fits
from lens_gateway.converters.unified import (
    ToolCallPart,
    ToolDefinition,
    ToolKind,
    UnifiedRequest,
    UnifiedResponse,
)
from lens_gateway.converters.unified_stream import BlockKind, BlockStart, StreamEvent
from lens_gateway.core.protocol_reachability import can_reach_protocol
from lens_gateway.models.protocols import ProtocolKind

__all__ = [
    "ConvertedRequest",
    "can_reach_protocol",
    "convert_request",
    "convert_response",
    "convert_stream_iterator",
    "needs_protocol_conversion",
    "repair_chat_tool_call_stream",
    "strip_foreign_reasoning",
]


@dataclass(frozen=True, slots=True)
class ConvertedRequest:
    generated_defaults: frozenset[str]
    body: dict[str, object]
    tool_mapping: dict[str, ToolDefinition]


@dataclass(frozen=True, slots=True)
class Spoke:
    parse_request: Callable[[dict[str, object]], UnifiedRequest]
    build_request: Callable[[UnifiedRequest], dict[str, object]]
    parse_response: Callable[[dict[str, object]], UnifiedResponse]
    build_response: Callable[[UnifiedResponse], dict[str, object]]
    parse_stream: Callable[[AsyncIterator[bytes]], AsyncIterator[StreamEvent]]
    build_stream: Callable[[AsyncIterator[StreamEvent], str], AsyncIterator[bytes]]


def _spokes() -> dict[ProtocolKind, Spoke]:
    from lens_gateway.converters.spoke_anthropic import (
        build_anthropic_request,
        build_anthropic_response,
        parse_anthropic_request,
        parse_anthropic_response,
    )
    from lens_gateway.converters.spoke_anthropic_stream import (
        parse_anthropic_stream,
        serialize_anthropic_stream,
    )
    from lens_gateway.converters.spoke_chat import (
        build_chat_request,
        build_chat_response,
        parse_chat_request,
        parse_chat_response,
    )
    from lens_gateway.converters.spoke_chat_stream import (
        parse_chat_stream,
        serialize_chat_stream,
    )
    from lens_gateway.converters.spoke_gemini import (
        build_gemini_request,
        build_gemini_response,
        parse_gemini_request,
        parse_gemini_response,
        parse_gemini_stream,
        serialize_gemini_stream,
    )
    from lens_gateway.converters.spoke_responses import (
        build_responses_request,
        build_responses_response,
        parse_responses_request,
        parse_responses_response,
    )
    from lens_gateway.converters.spoke_responses_stream import (
        parse_responses_stream,
        serialize_responses_stream,
    )

    return {
        ProtocolKind.OPENAI_CHAT: Spoke(
            parse_request=parse_chat_request,
            build_request=build_chat_request,
            parse_response=parse_chat_response,
            build_response=build_chat_response,
            parse_stream=parse_chat_stream,
            build_stream=serialize_chat_stream,
        ),
        ProtocolKind.OPENAI_RESPONSES: Spoke(
            parse_request=parse_responses_request,
            build_request=build_responses_request,
            parse_response=parse_responses_response,
            build_response=build_responses_response,
            parse_stream=parse_responses_stream,
            build_stream=serialize_responses_stream,
        ),
        ProtocolKind.ANTHROPIC: Spoke(
            parse_request=parse_anthropic_request,
            build_request=build_anthropic_request,
            parse_response=parse_anthropic_response,
            build_response=build_anthropic_response,
            parse_stream=parse_anthropic_stream,
            build_stream=serialize_anthropic_stream,
        ),
        ProtocolKind.GEMINI: Spoke(
            parse_request=parse_gemini_request,
            build_request=build_gemini_request,
            parse_response=parse_gemini_response,
            build_response=build_gemini_response,
            parse_stream=parse_gemini_stream,
            build_stream=serialize_gemini_stream,
        ),
    }


_SPOKES = _spokes()


def spoke_for(protocol: ProtocolKind) -> Spoke:
    spoke = _SPOKES.get(protocol)
    if spoke is None:
        raise ValueError(f"Unsupported conversion protocol: {protocol.value}")
    return spoke


def needs_protocol_conversion(
    client_protocol: ProtocolKind, channel_protocol: ProtocolKind
) -> bool:
    return client_protocol != channel_protocol


def _check_reachable(
    client_protocol: ProtocolKind, channel_protocol: ProtocolKind
) -> None:
    if not can_reach_protocol(channel_protocol, client_protocol):
        raise ValueError(
            f"Unsupported conversion: {client_protocol.value} -> {channel_protocol.value}"
        )


def convert_request(
    client_protocol: ProtocolKind,
    channel_protocol: ProtocolKind,
    body: dict[str, object],
    target_model: str | None = None,
    preserve_reasoning: bool = False,
) -> ConvertedRequest:
    _check_reachable(client_protocol, channel_protocol)
    request = spoke_for(client_protocol).parse_request(dict(body))
    request.origin = client_protocol
    request.replay_reasoning = preserve_reasoning
    if target_model:
        request.model = target_model
    tool_mapping: dict[str, ToolDefinition] = {}
    if channel_protocol is not ProtocolKind.OPENAI_RESPONSES:
        for tool in request.tools:
            name = capabilities.namespaced_name(tool.namespace, tool.name)
            previous = tool_mapping.get(name)
            if previous is not None and (
                previous.name != tool.name
                or previous.namespace != tool.namespace
                or previous.kind != tool.kind
            ):
                raise ValueError(f"Tool names collide in upstream protocol: {name}")
            tool_mapping[name] = tool
    result = spoke_for(channel_protocol).build_request(request)
    if target_model:
        result["model"] = target_model
    if request.stream:
        result["stream"] = True
    generated_defaults: set[str] = set()
    if (
        channel_protocol == ProtocolKind.ANTHROPIC
        and request.generation.max_output_tokens is None
    ):
        generated_defaults.add("max_tokens")
    if (
        channel_protocol == ProtocolKind.OPENAI_RESPONSES
        and client_protocol == ProtocolKind.ANTHROPIC
    ):
        generated_defaults.add("store")
    if "stream_options" not in body:
        generated_defaults.add("stream_options")
    return ConvertedRequest(
        body=result,
        tool_mapping=tool_mapping,
        generated_defaults=frozenset(generated_defaults),
    )


def strip_foreign_reasoning(
    body: dict[str, object], protocol: ProtocolKind, target_model: str
) -> dict[str, object]:
    if protocol is ProtocolKind.ANTHROPIC:
        return _strip_anthropic_thinking(body, target_model)
    if protocol is ProtocolKind.OPENAI_RESPONSES:
        return _strip_responses_reasoning(body, target_model)
    return body


def _strip_anthropic_thinking(
    body: dict[str, object], target_model: str
) -> dict[str, object]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return body

    kept: list[object] = []
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            kept.append(message)
            continue
        blocks = [
            block for block in content if not _foreign_anthropic(block, target_model)
        ]
        if len(blocks) == len(content):
            kept.append(message)
        elif blocks:
            kept.append({**message, "content": blocks})
    return {**body, "messages": kept}


def _foreign_anthropic(block: object, target_model: str) -> bool:
    if not isinstance(block, dict):
        return False
    field = {"thinking": "signature", "redacted_thinking": "data"}.get(
        block.get("type", "")
    )
    value = block.get(field) if field else None
    if not isinstance(value, str) or not value:
        return False
    return (
        value == FOREIGN_THINKING_SIGNATURE
        or is_reasoning_envelope(value)
        or not fits(value, target_model)
    )


def _strip_responses_reasoning(
    body: dict[str, object], target_model: str
) -> dict[str, object]:
    items = body.get("input")
    if not isinstance(items, list):
        return body
    return {
        **body,
        "input": [item for item in items if not _foreign_response(item, target_model)],
    }


def _foreign_response(item: object, target_model: str) -> bool:
    if not isinstance(item, dict) or item.get("type") != "reasoning":
        return False
    value = item.get("encrypted_content")
    return isinstance(value, str) and bool(value) and not fits(value, target_model)


def convert_response(
    client_protocol: ProtocolKind,
    channel_protocol: ProtocolKind,
    response_body: bytes,
    original_model: str = "",
    *,
    tool_mapping: Mapping[str, ToolDefinition] | None = None,
) -> bytes:
    _check_reachable(client_protocol, channel_protocol)
    body = json.loads(response_body)
    response = spoke_for(channel_protocol).parse_response(body)
    if not response.model:
        response.model = original_model
    if tool_mapping:
        for part in response.parts:
            if not isinstance(part, ToolCallPart):
                continue
            tool = tool_mapping.get(part.name)
            if tool is None:
                continue
            part.name, part.namespace, part.kind = tool.name, tool.namespace, tool.kind
            if tool.kind is ToolKind.CUSTOM:
                part.arguments = capabilities.unwrap_custom_tool_input(part.arguments)
    converted = spoke_for(client_protocol).build_response(response)
    return json.dumps(converted, ensure_ascii=False).encode("utf-8")


async def convert_stream_iterator(
    client_protocol: ProtocolKind,
    channel_protocol: ProtocolKind,
    raw_iterator: AsyncIterator[bytes],
    original_model: str = "",
    *,
    tool_mapping: Mapping[str, ToolDefinition] | None = None,
) -> AsyncIterator[bytes]:
    _check_reachable(client_protocol, channel_protocol)

    async def events() -> AsyncIterator[StreamEvent]:
        async for event in spoke_for(channel_protocol).parse_stream(raw_iterator):
            if (
                tool_mapping
                and isinstance(event, BlockStart)
                and event.kind is BlockKind.TOOL_CALL
                and (tool := tool_mapping.get(event.name)) is not None
            ):
                event = replace(
                    event,
                    name=tool.name,
                    namespace=tool.namespace,
                    tool_kind=tool.kind,
                )
            yield event

    stream = spoke_for(client_protocol).build_stream(events(), original_model)
    async for chunk in stream:
        yield chunk
