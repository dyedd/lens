"""Protocol content boundaries and stream text fields for privacy masking and restoration."""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from lens_gateway.models.protocols import ProtocolKind

TextTransform = Callable[[str, str], str]
ANTHROPIC_TOOL_TYPES = {"tool_use", "server_tool_use", "mcp_tool_use"}
_TEXT_FIELDS = {
    "text",
    "thinking",
    "reasoning_content",
    "refusal",
    "description",
    "instructions",
    "system",
    "prompt",
    "revised_prompt",
    "query",
}
_CONTENT_FIELDS = {
    "system",
    "instructions",
    "messages",
    "input",
    "contents",
    "systemInstruction",
    "system_instruction",
    "content",
    "parts",
    "output",
    "summary",
    "reasoning",
    "choices",
    "candidates",
    "message",
    "delta",
    "item",
    "response",
    "content_block",
    "tools",
    "functions",
    "function_declarations",
    "functionDeclarations",
    "tool_calls",
    "function",
    "function_call",
    "functionCall",
    "functionResponse",
}
_SCHEMA_FIELDS = {
    "parameters",
    "input_schema",
    "parametersJsonSchema",
    "responseJsonSchema",
    "json_schema",
}


def _is_tool_data(node: dict[str, object], name: str) -> bool:
    return (
        name in {"args", "arguments"}
        or (name == "input" and node.get("type") in ANTHROPIC_TOOL_TYPES)
        or (name == "response" and "name" in node)
        or (
            name == "output"
            and node.get("type") in {"function_call_output", "custom_tool_call_output"}
        )
    )


def _is_signed_node(node: dict[str, object], protocol: ProtocolKind) -> bool:
    signature_field = {
        ProtocolKind.OPENAI_RESPONSES: "encrypted_content",
        ProtocolKind.ANTHROPIC: "signature",
        ProtocolKind.GEMINI: "thoughtSignature",
    }.get(protocol)
    if not signature_field or not isinstance(node.get(signature_field), str):
        return False
    if protocol == ProtocolKind.OPENAI_RESPONSES:
        return node.get("type") == "reasoning"
    if protocol == ProtocolKind.ANTHROPIC:
        return node.get("type") == "thinking"
    return "functionCall" in node or bool(node.get("thought"))


def transform_latest_content(
    body: dict[str, object], protocol: ProtocolKind, transform: TextTransform
) -> dict[str, object]:
    field = {
        ProtocolKind.OPENAI_CHAT: "messages",
        ProtocolKind.OPENAI_RESPONSES: "input",
        ProtocolKind.ANTHROPIC: "messages",
        ProtocolKind.GEMINI: "contents",
    }.get(protocol)
    if field is None or not isinstance(body.get(field), list):
        return transform_content(body, protocol, transform)

    entries = body[field]
    current_start = max(len(entries) - 1, 0)
    if protocol == ProtocolKind.OPENAI_RESPONSES and (
        body.get("previous_response_id") or body.get("conversation")
    ):
        current_start = 0
    elif protocol == ProtocolKind.OPENAI_CHAT:
        while current_start > 0:
            previous_entry = entries[current_start - 1]
            if not isinstance(previous_entry, dict) or previous_entry.get(
                "role"
            ) not in {"tool", "function"}:
                break
            current_start -= 1

    remaining = {key: value for key, value in body.items() if key != field}
    result = transform_content(remaining, protocol, transform)
    transformed_entries = list(entries)
    for index in range(current_start, len(entries)):
        transformed_entries[index] = transform_content(
            entries[index], protocol, transform
        )
    result[field] = transformed_entries
    return result


def transform_business(
    value: object, transform: TextTransform, field_name: str = ""
) -> object:
    if isinstance(value, str):
        return transform(value, field_name)
    if isinstance(value, list):
        return [transform_business(child, transform, field_name) for child in value]
    if isinstance(value, dict):
        return {
            name: transform_business(child, transform, name)
            for name, child in value.items()
        }
    return value


def transform_json_text(value: str, transform: TextTransform) -> str:
    try:
        parsed = json.loads(value)
    except ValueError:
        return transform(value, "")
    return json.dumps(
        transform_business(parsed, transform), ensure_ascii=False, separators=(",", ":")
    )


def _transform_jev_text(value: object, transform: TextTransform) -> object:
    if isinstance(value, str):
        return transform(value, "")
    if isinstance(value, list):
        return [_transform_jev_text(child, transform) for child in value]
    if isinstance(value, dict):
        return {
            name: _transform_jev_text(child, transform) for name, child in value.items()
        }
    return value


def _transform_jev_question(question: object, transform: TextTransform) -> object:
    if not isinstance(question, dict):
        return question
    result = dict(question)
    if "instructions" in result:
        result["instructions"] = _transform_jev_text(result["instructions"], transform)
    if "criteria" in result:
        result["criteria"] = _transform_jev_text(result["criteria"], transform)
    return result


def _transform_jev_content(value: object, transform: TextTransform) -> object:
    if not isinstance(value, dict):
        return _transform_jev_text(value, transform)
    result = dict(value)
    if "state" in result:
        result["state"] = _transform_jev_text(result["state"], transform)
    questions = result.get("questions")
    if isinstance(questions, dict):
        result["questions"] = {
            name: _transform_jev_question(question, transform)
            for name, question in questions.items()
        }
    answers = result.get("answers")
    if isinstance(answers, dict):
        result["answers"] = _transform_jev_text(answers, transform)
    return result


def transform_content(
    value: object,
    protocol: ProtocolKind,
    transform: TextTransform,
    *,
    preserve_signed_tokens: tuple[str, ...] = (),
) -> object:
    if protocol == ProtocolKind.JEV:
        return _transform_jev_content(value, transform)

    def schema_descriptions(schema: object) -> object:
        if isinstance(schema, dict):
            return {
                name: transform(child, "")
                if name == "description" and isinstance(child, str)
                else child
                if name in {"enum", "const", "default"}
                else schema_descriptions(child)
                for name, child in schema.items()
            }
        if isinstance(schema, list):
            return [schema_descriptions(child) for child in schema]
        return schema

    def visit(node: object) -> object:
        if isinstance(node, str):
            return transform(node, "")
        if isinstance(node, list):
            return [visit(child) for child in node]
        if not isinstance(node, dict):
            return node
        if (
            preserve_signed_tokens
            and _is_signed_node(node, protocol)
            and any(
                token in json.dumps(node, ensure_ascii=False)
                for token in preserve_signed_tokens
            )
        ):
            return node
        result = dict(node)
        for name, child in node.items():
            if name in _TEXT_FIELDS and isinstance(child, str):
                result[name] = transform(child, "")
            elif _is_tool_data(node, name):
                result[name] = (
                    transform_json_text(child, transform)
                    if name in {"arguments", "output"} and isinstance(child, str)
                    else transform_business(child, transform)
                )
            elif name == "content" and (
                node.get("type") == "tool_result" or node.get("role") == "tool"
            ):
                result[name] = (
                    transform_json_text(child, transform)
                    if isinstance(child, str)
                    else visit(child)
                )
            elif name in _CONTENT_FIELDS:
                result[name] = visit(child)
            elif name in _SCHEMA_FIELDS:
                result[name] = schema_descriptions(child)
            elif (
                name in {"documents", "results", "document"}
                and protocol == ProtocolKind.RERANK
            ) or (name == "data" and protocol == ProtocolKind.OPENAI_IMAGE):
                result[name] = visit(child)
        return result

    return visit(value)


@dataclass(slots=True, kw_only=True)
class PrivacyStreamField:
    owner: dict[str, object]
    name: str
    identity: tuple[object, ...]
    json_string: bool = False


def stream_text_fields(
    payload: dict[str, object], protocol: ProtocolKind
) -> Iterator[PrivacyStreamField]:
    if protocol == ProtocolKind.OPENAI_CHAT:
        for choice in payload.get("choices") or []:
            identity = ("choice", choice.get("index", 0))
            delta = choice.get("delta") or {}
            for name in ("content", "reasoning_content", "reasoning", "refusal"):
                if isinstance(delta.get(name), str):
                    yield PrivacyStreamField(
                        owner=delta, name=name, identity=(*identity, name)
                    )
            for tool in delta.get("tool_calls") or []:
                function = tool.get("function") or {}
                if isinstance(function.get("arguments"), str):
                    yield PrivacyStreamField(
                        owner=function,
                        name="arguments",
                        identity=(
                            *identity,
                            "tool",
                            tool.get("index", tool.get("id", 0)),
                        ),
                        json_string=True,
                    )
            function = delta.get("function_call") or {}
            if isinstance(function.get("arguments"), str):
                yield PrivacyStreamField(
                    owner=function,
                    name="arguments",
                    identity=(*identity, "function"),
                    json_string=True,
                )
    elif protocol == ProtocolKind.ANTHROPIC:
        if payload.get("type") == "content_block_start":
            owner = payload.get("content_block") or {}
        else:
            owner = payload.get("delta") or {}
        for name in ("text", "thinking", "partial_json"):
            if isinstance(owner.get(name), str):
                yield PrivacyStreamField(
                    owner=owner,
                    name=name,
                    identity=("block", payload.get("index", 0), name),
                    json_string=name == "partial_json",
                )
    elif protocol == ProtocolKind.OPENAI_RESPONSES:
        event_type = payload.get("type", "")
        if event_type.endswith(".delta") and isinstance(payload.get("delta"), str):
            yield PrivacyStreamField(
                owner=payload,
                name="delta",
                identity=(
                    "item",
                    payload.get("item_id", payload.get("output_index", 0)),
                    payload.get("content_index", payload.get("summary_index", 0)),
                    event_type,
                ),
                json_string="arguments" in event_type,
            )
    elif protocol == ProtocolKind.GEMINI:
        for candidate_index, candidate in enumerate(payload.get("candidates") or []):
            for part_index, part in enumerate(
                (candidate.get("content") or {}).get("parts") or []
            ):
                if isinstance(part.get("text"), str):
                    yield PrivacyStreamField(
                        owner=part,
                        name="text",
                        identity=(
                            "candidate",
                            candidate.get("index", candidate_index),
                            part_index,
                            bool(part.get("thought")),
                        ),
                    )
