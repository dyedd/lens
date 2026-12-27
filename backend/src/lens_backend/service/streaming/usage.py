from __future__ import annotations

from lens_gateway.core.upstream_attribution import UpstreamAttribution
from lens_gateway.core.usage import (
    EMPTY_USAGE,
    StreamUsage,
    extract_response_usage,
    extract_usage_from_payload,
)
from lens_gateway.models.protocols import ProtocolKind

from lens_backend.service.streaming.capture import (
    StreamCapture,
    parse_sse_payloads,
)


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


__all__ = [
    "EMPTY_USAGE",
    "StreamUsage",
    "_describe_stream_capture_issue",
    "_is_pure_client_stream_disconnect",
    "_is_stream_body_cut_short",
    "extract_response_usage",
    "extract_stream_usage",
    "extract_usage_from_payload",
]
