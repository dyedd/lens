from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from lens_gateway.core.errors import RequestCancelledError
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.protocols import RequestLogLifecycleStatus

from lens_backend.models.request_logs import RequestLogInput
from lens_backend.persistence.repositories.model_price_repository import (
    ModelCostEstimate,
    PriceQuote,
)
from lens_backend.service.app_state import app_state
from lens_backend.service.payload_serialization import dump_log_json
from lens_backend.service.request_logger import RequestLogger
from lens_backend.service.request_support import elapsed_ms
from lens_backend.service.runtime_types import UpstreamResult
from lens_backend.service.streaming.capture import (
    StreamCapture,
    parse_ndjson_payloads,
    parse_sse_payloads,
)
from lens_backend.service.streaming.events import (
    join_stream_chunks,
    stream_capture_usage,
)
from lens_backend.service.streaming.restore import distill_stream_response_content
from lens_backend.service.streaming.usage import (
    _describe_stream_capture_issue,
    _is_pure_client_stream_disconnect,
    _is_stream_body_cut_short,
    extract_stream_usage,
)

logger = logging.getLogger(__name__)


async def safe_estimate_cost(
    quote: PriceQuote | None,
    input_tokens: int,
    output_tokens: int,
    cache_read_input_tokens: int = 0,
    cache_write_input_tokens: int = 0,
    image_count: int = 0,
    rate_multiplier: float | None = None,
    image_input_tokens: int = 0,
) -> ModelCostEstimate:
    try:
        return await app_state.model_price_repo.estimate_model_cost(
            quote,
            input_tokens,
            output_tokens,
            cache_read_input_tokens,
            cache_write_input_tokens,
            image_count,
            rate_multiplier,
            image_input_tokens,
        )
    except Exception:
        logger.exception("Failed to estimate model cost")
        return ModelCostEstimate()


@dataclass(frozen=True, slots=True, kw_only=True)
class StreamLogOutcome:
    lifecycle_status: RequestLogLifecycleStatus
    capture_issue: str | None
    status_code: int


def stream_log_outcome(
    result: UpstreamResult, capture: StreamCapture | None
) -> StreamLogOutcome:
    if capture is not None and capture.is_admin_cancelled:
        return StreamLogOutcome(
            lifecycle_status=RequestLogLifecycleStatus.CANCELLED,
            capture_issue=str(RequestCancelledError()),
            status_code=499,
        )
    capture_issue = _describe_stream_capture_issue(capture)
    return StreamLogOutcome(
        lifecycle_status=_stream_log_lifecycle_status(capture, capture_issue),
        capture_issue=capture_issue,
        status_code=_stream_log_status_code(result, capture, capture_issue),
    )


async def record_stream_request_log(
    *,
    log_ctx: RequestLogger,
    channel: ChannelConfig,
    result: UpstreamResult,
    attempts: list[dict[str, Any]],
    outcome: StreamLogOutcome,
) -> None:
    capture = result.stream_capture
    if capture is not None and capture.first_token_update_task is not None:
        await capture.first_token_update_task
    raw_content = (
        join_stream_chunks(capture.response_content_chunks)
        if capture is not None and capture.capture_body
        else result.response_content
    )
    if capture is not None:
        capture.response_content_chunks.clear()
    response_protocol = channel.protocol
    response_raw_content = raw_content
    response_format = capture.event_format if capture is not None else None
    response_truncated = capture is not None and (
        capture.is_response_content_truncated
        or capture.is_client_response_content_truncated
    )
    client_response_content = (
        join_stream_chunks(capture.client_response_content_chunks)
        if capture is not None and capture.capture_body
        else None
    )
    if capture is not None:
        capture.client_response_content_chunks.clear()
    if capture is not None and client_response_content:
        response_protocol = log_ctx.protocol
        response_raw_content = client_response_content
        if log_ctx.protocol != channel.protocol:
            response_format = "sse"
        response_truncated = capture.is_client_response_content_truncated
    if capture is not None:
        parsed = stream_capture_usage(capture)
    elif raw_content:
        try:
            parsed = extract_stream_usage(channel.protocol, raw_content)
        except ValueError:
            parsed = stream_capture_usage(capture)
    else:
        parsed = stream_capture_usage(capture)
    body_incomplete = response_truncated or _is_stream_body_cut_short(capture)
    distilled_content = response_raw_content
    if response_raw_content and not body_incomplete:
        if (
            outcome.lifecycle_status == RequestLogLifecycleStatus.SUCCEEDED
            and response_format != "ndjson"
        ):
            try:
                distilled_content = distill_stream_response_content(
                    response_protocol, response_raw_content
                )
            except ValueError:
                distilled_content = response_raw_content
        if distilled_content == response_raw_content and not (
            capture is not None and capture.parse_errors
        ):
            payloads = (
                parse_ndjson_payloads(response_raw_content)
                if response_format == "ndjson"
                else parse_sse_payloads(response_raw_content)
            )
            if payloads:
                distilled_content = dump_log_json(payloads) or response_raw_content
    first_token_latency_ms = (
        capture.first_token_latency_ms
        if capture is not None
        else result.first_token_latency_ms
    )
    latency_ms = elapsed_ms(log_ctx.started_at)
    status_code = outcome.status_code
    attempt_logs = [dict(item) for item in attempts]
    if attempt_logs and attempt_logs[-1].get("success"):
        if capture is not None and capture.upstream_provider:
            attempt_logs[-1]["upstream_provider"] = capture.upstream_provider
        attempt_logs[-1]["duration_ms"] = latency_ms
        if outcome.capture_issue is not None:
            attempt_logs[-1]["success"] = False
            attempt_logs[-1]["error_message"] = outcome.capture_issue
            if status_code != result.status_code:
                attempt_logs[-1]["status_code"] = status_code
    cost = await safe_estimate_cost(
        log_ctx.billing.quote if log_ctx.billing else None,
        parsed["input_tokens"],
        parsed["output_tokens"],
        parsed["cache_read_input_tokens"],
        parsed["cache_write_input_tokens"],
        image_count=capture.image_count if capture is not None else 0,
        image_input_tokens=parsed["image_input_tokens"],
        rate_multiplier=log_ctx.rate_multiplier,
    )
    payload = RequestLogInput(
        protocol=log_ctx.protocol.value,
        requested_group_name=log_ctx.requested_group_name,
        resolved_group_name=log_ctx.resolved_group_name,
        pricing_group_id=log_ctx.billing.group_id if log_ctx.billing else None,
        pricing_group_name=log_ctx.billing.group_name if log_ctx.billing else None,
        pricing_model_key=log_ctx.billing.key if log_ctx.billing else None,
        upstream_model_name=parsed["resolved_model"] or result.upstream_model_name,
        channel_id=channel.id,
        channel_name=channel.name,
        gateway_key_id=log_ctx.gateway_key.id,
        user_agent=log_ctx.user_agent,
        lifecycle_status=outcome.lifecycle_status,
        status_code=status_code,
        success=outcome.lifecycle_status == RequestLogLifecycleStatus.SUCCEEDED,
        is_stream=True,
        first_token_latency_ms=first_token_latency_ms,
        latency_ms=latency_ms,
        input_tokens=parsed["input_tokens"],
        image_input_tokens=parsed["image_input_tokens"],
        cache_read_input_tokens=parsed["cache_read_input_tokens"],
        cache_write_input_tokens=parsed["cache_write_input_tokens"],
        output_tokens=parsed["output_tokens"],
        total_tokens=parsed["total_tokens"],
        input_cost_usd=cost.input_cost_usd,
        output_cost_usd=cost.output_cost_usd,
        total_cost_usd=cost.total_cost_usd,
        rate_multiplier=log_ctx.rate_multiplier,
        billing_mode=cost.billing_mode,
        billing_units=cost.billing_units,
        request_content=result.request_content,
        response_content=distilled_content,
        attempts=attempt_logs,
        error_message=outcome.capture_issue,
    )
    log_ctx.attach_privacy_metadata(payload)
    await app_state.request_log_store.commands.update_request_log(
        log_ctx.request_log_id, payload
    )


def _stream_log_lifecycle_status(
    capture: StreamCapture | None, capture_issue: str | None
) -> RequestLogLifecycleStatus:
    if _is_pure_client_stream_disconnect(capture):
        return RequestLogLifecycleStatus.CANCELLED
    if capture_issue is not None:
        return RequestLogLifecycleStatus.FAILED
    return RequestLogLifecycleStatus.SUCCEEDED


def _stream_log_status_code(
    result: UpstreamResult, capture: StreamCapture | None, capture_issue: str | None
) -> int:
    if capture_issue is None:
        return result.status_code
    if capture is not None and capture.error_status_code is not None:
        return capture.error_status_code
    return result.status_code
