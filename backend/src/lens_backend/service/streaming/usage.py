from __future__ import annotations

from collections.abc import Mapping

from lens_gateway.models.protocols import ProtocolKind

from lens_backend.service.streaming.capture import (
    OPENAI_RESPONSES_TERMINAL_EVENTS,
    StreamCapture,
    parse_sse_payloads,
)
from lens_backend.service.upstream_attribution import UpstreamAttribution

type StreamUsage = dict[str, int | str | None]


def _usage_mapping(value: object, key: str = "usage") -> Mapping[str, object]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"Invalid usage object: {key}")
    return value


def _usage_int(mapping: Mapping[str, object], key: str) -> int:
    value = mapping.get(key)
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError(f"Invalid usage value: {key}")
    try:
        parsed = int(value)
    except TypeError, ValueError:
        raise ValueError(f"Invalid usage value: {key}") from None
    if parsed < 0:
        raise ValueError(f"Invalid negative usage value: {key}")
    return parsed


def _openai_cache_tokens(
    usage: Mapping[str, object], detail_key: str
) -> tuple[int, int]:
    details = usage.get(detail_key)
    if details is None:
        return 0, 0
    if not isinstance(details, Mapping):
        raise ValueError(f"Invalid usage object: {detail_key}")
    return (
        _usage_int(details, "cached_tokens"),
        _usage_int(details, "cache_write_tokens"),
    )


def _image_input_tokens(usage: Mapping[str, object], detail_key: str) -> int:
    details = _usage_mapping(usage.get(detail_key), detail_key)
    return _usage_int(details, "image_tokens")


def _anthropic_usage(usage: Mapping[str, object], *, model: str | None) -> StreamUsage:
    base_input_tokens = _usage_int(usage, "input_tokens")
    cache_read_input_tokens = _usage_int(usage, "cache_read_input_tokens")
    cache_write_input_tokens = _usage_int(usage, "cache_creation_input_tokens")
    # Anthropic reports input_tokens excluding cache; OpenAI-style upstreams
    # report it including cache and mark that with billing_usage.semantic.
    if (
        _usage_mapping(usage.get("billing_usage"), "billing_usage").get("semantic")
        == "openai"
    ):
        input_tokens = max(
            base_input_tokens, cache_read_input_tokens + cache_write_input_tokens
        )
    else:
        input_tokens = (
            base_input_tokens + cache_read_input_tokens + cache_write_input_tokens
        )
    output_tokens = _usage_int(usage, "output_tokens")
    return {
        "resolved_model": model,
        "input_tokens": input_tokens,
        "image_input_tokens": 0,
        "cache_read_input_tokens": cache_read_input_tokens,
        "cache_write_input_tokens": cache_write_input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
    }


def _gemini_usage(payload: Mapping[str, object]) -> StreamUsage:
    usage = _usage_mapping(payload.get("usageMetadata"), "usageMetadata")
    input_tokens = _usage_int(usage, "promptTokenCount")
    output_tokens = _usage_int(usage, "candidatesTokenCount") + _usage_int(
        usage, "thoughtsTokenCount"
    )
    details = usage.get("promptTokensDetails")
    image_tokens = (
        sum(
            _usage_int(item, "tokenCount")
            for item in details
            if isinstance(item, Mapping) and item.get("modality") == "IMAGE"
        )
        if isinstance(details, list)
        else 0
    )
    return {
        "resolved_model": payload.get("modelVersion"),
        "input_tokens": input_tokens,
        "image_input_tokens": image_tokens,
        "cache_read_input_tokens": min(
            _usage_int(usage, "cachedContentTokenCount"), input_tokens
        ),
        "cache_write_input_tokens": 0,
        "output_tokens": output_tokens,
        "total_tokens": _usage_int(usage, "totalTokenCount")
        or input_tokens + output_tokens,
    }


def _jev_usage(
    payload: Mapping[str, object], *, fallback_model: str | None = None
) -> StreamUsage:
    usage = _usage_mapping(payload.get("usage"))
    input_tokens = _usage_int(usage, "input_tokens")
    output_tokens = _usage_int(usage, "output_tokens")
    resolved = payload.get("model")
    resolved_model = (
        resolved if isinstance(resolved, str) and resolved else fallback_model
    )
    return {
        "resolved_model": resolved_model,
        "input_tokens": input_tokens,
        "image_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "cache_write_input_tokens": 0,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
    }


def _openai_chat_usage(payload: Mapping[str, object]) -> StreamUsage:
    usage = _usage_mapping(payload.get("usage"))
    cache_read_input_tokens, cache_write_input_tokens = _openai_cache_tokens(
        usage, "prompt_tokens_details"
    )
    input_tokens = _usage_int(usage, "prompt_tokens")
    return {
        "resolved_model": payload.get("model"),
        "input_tokens": input_tokens,
        "image_input_tokens": _image_input_tokens(usage, "prompt_tokens_details"),
        "cache_read_input_tokens": min(cache_read_input_tokens, input_tokens),
        "cache_write_input_tokens": min(cache_write_input_tokens, input_tokens),
        "output_tokens": _usage_int(usage, "completion_tokens"),
        "total_tokens": _usage_int(usage, "total_tokens"),
    }


def _openai_responses_usage(
    payload: Mapping[str, object], *, model: str | None
) -> StreamUsage:
    usage = _usage_mapping(payload.get("usage"))
    cache_read_input_tokens, cache_write_input_tokens = _openai_cache_tokens(
        usage, "input_tokens_details"
    )
    input_tokens = _usage_int(usage, "input_tokens")
    return {
        "resolved_model": model,
        "input_tokens": input_tokens,
        "image_input_tokens": _image_input_tokens(usage, "input_tokens_details"),
        "cache_read_input_tokens": min(cache_read_input_tokens, input_tokens),
        "cache_write_input_tokens": min(cache_write_input_tokens, input_tokens),
        "output_tokens": _usage_int(usage, "output_tokens"),
        "total_tokens": _usage_int(usage, "total_tokens"),
    }


def _openai_image_usage(
    payload: Mapping[str, object], *, model: str | None
) -> StreamUsage:
    usage = _usage_mapping(payload.get("usage"))
    input_tokens = _usage_int(
        usage, "input_tokens" if "input_tokens" in usage else "prompt_tokens"
    )
    output_tokens = (
        _usage_int(usage, "output_tokens")
        if "output_tokens" in usage
        else max(_usage_int(usage, "total_tokens") - input_tokens, 0)
    )
    return {
        "resolved_model": model,
        "input_tokens": input_tokens,
        "image_input_tokens": _image_input_tokens(usage, "input_tokens_details"),
        "cache_read_input_tokens": 0,
        "cache_write_input_tokens": 0,
        "output_tokens": output_tokens,
        "total_tokens": _usage_int(usage, "total_tokens")
        or input_tokens + output_tokens,
    }


def _openai_embedding_usage(payload: Mapping[str, object]) -> StreamUsage:
    usage = _usage_mapping(payload.get("usage"))
    input_tokens = _usage_int(usage, "prompt_tokens") or _usage_int(
        usage, "total_tokens"
    )
    return {
        "resolved_model": payload.get("model"),
        "input_tokens": input_tokens,
        "image_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "cache_write_input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": _usage_int(usage, "total_tokens") or input_tokens,
    }


EMPTY_USAGE: StreamUsage = {
    "resolved_model": None,
    "input_tokens": 0,
    "image_input_tokens": 0,
    "cache_read_input_tokens": 0,
    "cache_write_input_tokens": 0,
    "output_tokens": 0,
    "total_tokens": 0,
}


def _rerank_usage(payload: Mapping[str, object], *, model: str | None) -> StreamUsage:
    usage = _usage_mapping(payload.get("usage"))
    meta = _usage_mapping(payload.get("meta"), "meta")
    billed = _usage_mapping(meta.get("billed_units"), "meta.billed_units")
    input_tokens = (
        _usage_int(usage, "input_tokens")
        or _usage_int(usage, "prompt_tokens")
        or _usage_int(usage, "total_tokens")
        or _usage_int(billed, "input_tokens")
    )
    return {
        **EMPTY_USAGE,
        "resolved_model": model,
        "input_tokens": input_tokens,
        "total_tokens": _usage_int(usage, "total_tokens") or input_tokens,
    }


def extract_stream_usage(
    protocol: ProtocolKind,
    raw_content: str | None,
    parse_errors: list[str] | None = None,
    *,
    attribution: UpstreamAttribution | None = None,
) -> StreamUsage:
    if (
        protocol
        in {ProtocolKind.OPENAI_EMBEDDING, ProtocolKind.RERANK, ProtocolKind.JEV}
        or not raw_content
    ):
        return dict(EMPTY_USAGE)

    payloads = parse_sse_payloads(raw_content, errors=parse_errors)
    merged: StreamUsage = dict(EMPTY_USAGE)
    int_keys = (
        "input_tokens",
        "image_input_tokens",
        "cache_read_input_tokens",
        "cache_write_input_tokens",
        "output_tokens",
        "total_tokens",
    )
    local_attribution = (
        attribution if attribution is not None else UpstreamAttribution()
    )
    for payload in payloads:
        local_attribution.observe_payload(payload)
        parsed = extract_usage_from_payload(protocol, payload)
        if parsed["resolved_model"]:
            merged["resolved_model"] = parsed["resolved_model"]
        for key in int_keys:
            value = parsed[key]
            assert isinstance(value, int)
            if value:
                merged[key] = max(merged[key], value)
    if local_attribution.upstream_provider is not None:
        merged["upstream_provider"] = local_attribution.upstream_provider
    merged["total_tokens"] = max(
        int(merged["total_tokens"] or 0),
        int(merged["input_tokens"] or 0) + int(merged["output_tokens"] or 0),
    )
    return merged


def _describe_stream_capture_issue(capture: StreamCapture | None) -> str | None:
    if capture is None:
        return None
    issues = [*capture.errors, *capture.parse_errors]
    return "; ".join(dict.fromkeys(issues)) or None


def _is_stream_body_cut_short(capture: StreamCapture | None) -> bool:
    """Client hung up mid-stream: the captured body ends inside an SSE frame."""
    return (
        capture is not None
        and capture.is_client_disconnected
        and not capture.protocol_completed
    )


def _is_pure_client_stream_disconnect(capture: StreamCapture | None) -> bool:
    if capture is None or not _is_stream_body_cut_short(capture):
        return False
    return not capture.errors and not capture.parse_errors


def extract_usage_from_payload(
    protocol: ProtocolKind, payload: dict[str, object]
) -> StreamUsage:
    if protocol == ProtocolKind.JEV:
        return _jev_usage(payload, fallback_model=payload.get("model"))
    if protocol == ProtocolKind.OPENAI_CHAT:
        return _openai_chat_usage(payload)
    if protocol == ProtocolKind.OPENAI_RESPONSES:
        if payload.get("type") in OPENAI_RESPONSES_TERMINAL_EVENTS:
            response_payload = _usage_mapping(payload.get("response"))
            return _openai_responses_usage(
                response_payload,
                model=response_payload.get("model") or payload.get("model"),
            )
        return _openai_responses_usage(payload, model=payload.get("model"))
    if protocol == ProtocolKind.OPENAI_IMAGE:
        return _openai_image_usage(payload, model=payload.get("model"))
    if protocol == ProtocolKind.OPENAI_EMBEDDING:
        return _openai_embedding_usage(payload)
    if protocol == ProtocolKind.ANTHROPIC:
        if payload.get("type") == "message_start":
            message = _usage_mapping(payload.get("message"))
            return _anthropic_usage(
                _usage_mapping(message.get("usage")), model=message.get("model")
            )
        if payload.get("type") == "message_delta":
            return _anthropic_usage(_usage_mapping(payload.get("usage")), model=None)
        return _anthropic_usage(
            _usage_mapping(payload.get("usage")), model=payload.get("model")
        )
    return _gemini_usage(payload)


def extract_response_usage(
    protocol: ProtocolKind, payload: object, fallback_model: str | None = None
) -> StreamUsage:
    if not isinstance(payload, dict):
        raise ValueError("Upstream response JSON must be an object")
    if protocol == ProtocolKind.RERANK:
        return _rerank_usage(payload, model=payload.get("model") or fallback_model)
    if protocol == ProtocolKind.JEV:
        return _jev_usage(payload, fallback_model=fallback_model)
    if protocol == ProtocolKind.OPENAI_CHAT:
        return _openai_chat_usage(payload)
    if protocol == ProtocolKind.OPENAI_RESPONSES:
        return _openai_responses_usage(payload, model=payload.get("model"))
    if protocol == ProtocolKind.OPENAI_IMAGE:
        return _openai_image_usage(payload, model=fallback_model)
    if protocol == ProtocolKind.OPENAI_EMBEDDING:
        return _openai_embedding_usage(payload)
    if protocol == ProtocolKind.ANTHROPIC:
        return _anthropic_usage(
            _usage_mapping(payload.get("usage")), model=payload.get("model")
        )
    return _gemini_usage(payload)
