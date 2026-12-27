from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from time import perf_counter

import anyio
import httpx
from fastapi import Response
from lens_gateway.converters import (
    convert_response,
    convert_stream_iterator,
    needs_protocol_conversion,
    repair_chat_tool_call_stream,
)
from lens_gateway.converters.unified import ToolDefinition
from lens_gateway.core.context_windows import is_context_window_exceeded_error
from lens_gateway.core.privacy_context import PrivacyContext
from lens_gateway.core.privacy_rules import PrivacyError
from lens_gateway.core.upstream_attribution import UpstreamAttribution
from lens_gateway.core.upstream_request import (
    UpstreamRequest,
    build_upstream_request,
    resolve_upstream_proxy_url,
)
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.protocols import ProtocolKind
from lens_gateway.models.upstream_rules import HeaderRule, UpstreamHeadersConfig
from lens_gateway.router.cooldown import (
    ErrorCategory,
    classify_error,
    parse_cooldown_seconds,
)
from lens_gateway.router.targets import RetryAction

from lens_backend.persistence.repositories.model_price_repository import PriceQuote
from lens_backend.service.app_state import app_state
from lens_backend.service.error_responses import stream_error_frame
from lens_backend.service.payload_serialization import (
    decode_content_bytes,
    decode_log_content_bytes,
    dump_log_json,
    json_body_bytes,
)
from lens_backend.service.request_support import (
    elapsed_ms,
    gateway_timeout_scope,
    request_body_too_large_message,
)
from lens_backend.service.runtime_types import (
    AttemptLog,
    GatewayTimeoutError,
    RequestDeadline,
    UpstreamRequestError,
    UpstreamResult,
)
from lens_backend.service.streaming.capture import StreamCapture, record_stream_error
from lens_backend.service.streaming.logging import safe_estimate_cost
from lens_backend.service.streaming.privacy import restore_privacy_stream
from lens_backend.service.streaming.restore import distill_stream_response_content
from lens_backend.service.streaming.transport import (
    FinalizingStreamingResponse,
    capture_converted_stream_iterator,
    is_ndjson_media_type,
    stream_upstream_iterator,
)
from lens_backend.service.streaming.usage import (
    extract_response_usage,
    extract_stream_usage,
)
from lens_backend.service.upstream_gateway_probe import (
    get_cached_gateway_probe,
    schedule_gateway_probe,
)
from lens_backend.service.upstream_support import (
    format_http_response_error,
    format_transport_error,
    passthrough_headers,
    resolve_http_client,
    summarize_html_error_detail,
)

_SSE_PREFIXES = (b"event:", b"data:", b":")


@dataclass(slots=True, kw_only=True)
class UpstreamResponseContext:
    channel: ChannelConfig
    body: dict[str, object]
    client_protocol: ProtocolKind | None
    quote: PriceQuote | None
    rate_multiplier: float | None
    request_content: str | None
    log_body_enabled: bool
    deadline: RequestDeadline
    tool_mapping: dict[str, ToolDefinition] = field(default_factory=dict)
    privacy: PrivacyContext | None = None


@dataclass(slots=True, kw_only=True)
class UpstreamExecutionRequest:
    upstream: UpstreamRequest
    body_bytes: bytes
    response_context: UpstreamResponseContext
    global_proxy_url: str | None
    attempt: AttemptLog
    record_connecting: Callable[[], Awaitable[None]]


def _image_count(body: dict[str, object], payload: object) -> int:
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, list):
        return len(data)
    value = body.get("n", 1)
    try:
        count = int(value)
    except OverflowError, TypeError, ValueError:
        return 1
    return count if count > 0 else 1


def _response_media_type(response: httpx.Response) -> str:
    content_type = response.headers.get("content-type") or ""
    return content_type.lower().partition(";")[0].strip()


def _looks_like_sse_body(content: bytes) -> bool:
    """Detect an SSE body from upstreams that mislabel their content-type."""
    return content[:64].lstrip().startswith(_SSE_PREFIXES)


class _PrefixedResponseStream(httpx.AsyncByteStream):
    def __init__(
        self,
        response: httpx.Response,
        iterator: AsyncGenerator[bytes],
        prefix: bytes,
    ) -> None:
        self.response = response
        self.iterator = iterator
        self.prefix = prefix

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.prefix
        async for chunk in self.iterator:
            yield chunk

    async def aclose(self) -> None:
        try:
            await self.iterator.aclose()
        finally:
            await self.response.aclose()


async def _sniff_stream_response(
    response: httpx.Response, deadline: RequestDeadline
) -> httpx.Response:
    iterator = response.aiter_bytes()
    prefix = b""
    async with gateway_timeout_scope(
        deadline.first_token_remaining_seconds(),
        timeout_message=deadline.timeout_message(kind="first_token"),
    ):
        async for chunk in iterator:
            prefix += chunk
            probe = prefix[:64].lstrip()
            if (
                _looks_like_sse_body(prefix)
                or len(prefix) >= 64
                or not any(marker.startswith(probe) for marker in _SSE_PREFIXES)
            ):
                break
    headers = httpx.Headers(response.headers)
    if _looks_like_sse_body(prefix):
        headers["content-type"] = "text/event-stream"
    # aiter_bytes yields decompressed content; replay must drop compression headers
    # and lengths from before decompression.
    headers.pop("content-encoding", None)
    headers.pop("content-length", None)
    return httpx.Response(
        response.status_code,
        stream=_PrefixedResponseStream(response, iterator, prefix),
        headers=headers,
        request=response.request,
    )


def _describe_upstream_body(response: httpx.Response, content: bytes) -> str:
    content_type = response.headers.get("content-type") or "unknown"
    label = (
        f"HTTP {response.status_code} "
        f"(content-type={content_type}, {len(content)} bytes)"
    )
    preview = (decode_content_bytes(content) or "").strip()
    if not preview:
        return label
    summary = summarize_html_error_detail(preview, content_type=content_type)
    return f"{label}: {summary[:200]}"


def _is_request_level_client_error(status_code: int) -> bool:
    return status_code in (400, 413, 422)


async def _read_response_body(
    response: httpx.Response, deadline: RequestDeadline
) -> bytes:
    async with gateway_timeout_scope(
        deadline.first_token_remaining_seconds(),
        timeout_message=deadline.timeout_message(kind="first_token"),
    ):
        return await response.aread()


def _invalid_upstream(detail: str, exc: ValueError) -> UpstreamRequestError:
    return UpstreamRequestError(
        status_code=502, detail=f"{detail}: {exc}", router_status_code=502
    )


async def _json_upstream_result(
    response: httpx.Response,
    *,
    context: UpstreamResponseContext,
    content: bytes,
    media_type: str | None,
    headers: dict[str, str],
    parsed: dict[str, object],
    attribution: UpstreamAttribution,
    image_count: int,
    response_content: str | None,
) -> UpstreamResult:
    cost = await safe_estimate_cost(
        context.quote,
        parsed["input_tokens"],
        parsed["output_tokens"],
        parsed["cache_read_input_tokens"],
        parsed["cache_write_input_tokens"],
        image_input_tokens=parsed["image_input_tokens"],
        image_count=image_count,
        rate_multiplier=context.rate_multiplier,
    )
    if context.privacy is not None and context.privacy.mapping:
        content = json_body_bytes(
            context.privacy.restore(
                json.loads(content), context.client_protocol or context.channel.protocol
            )
        )
        if context.log_body_enabled:
            response_content = decode_log_content_bytes(content)
        headers.pop("content-length", None)
    return UpstreamResult(
        response=Response(
            content=content,
            status_code=response.status_code,
            media_type=media_type,
            headers=headers,
        ),
        status_code=response.status_code,
        is_stream=False,
        upstream_model_name=parsed["resolved_model"],
        upstream_gateway=attribution.upstream_gateway,
        upstream_provider=attribution.upstream_provider,
        upstream_engine=attribution.upstream_engine,
        input_tokens=parsed["input_tokens"],
        image_input_tokens=parsed["image_input_tokens"],
        cache_read_input_tokens=parsed["cache_read_input_tokens"],
        cache_write_input_tokens=parsed["cache_write_input_tokens"],
        output_tokens=parsed["output_tokens"],
        total_tokens=parsed["total_tokens"],
        input_cost_usd=cost.input_cost_usd,
        output_cost_usd=cost.output_cost_usd,
        total_cost_usd=cost.total_cost_usd,
        billing_mode=cost.billing_mode,
        billing_units=cost.billing_units,
        request_content=context.request_content,
        response_content=response_content,
    )


async def _build_anthropic_sse_to_json_result(
    response: httpx.Response,
    context: UpstreamResponseContext,
    attribution: UpstreamAttribution,
    *,
    content: bytes | None = None,
) -> UpstreamResult:
    channel = context.channel
    client_protocol = context.client_protocol
    if content is None:
        content = await _read_response_body(response, context.deadline)
    raw_content = decode_content_bytes(content)
    try:
        parsed = extract_stream_usage(
            channel.protocol, raw_content, attribution=attribution
        )
    except ValueError as exc:
        raise _invalid_upstream("Invalid upstream usage", exc) from exc
    try:
        distilled_content = distill_stream_response_content(
            channel.protocol, raw_content
        )
    except ValueError as exc:
        raise _invalid_upstream("Invalid upstream response", exc) from exc
    response_headers = passthrough_headers(response.headers)
    media_type = response.headers.get("content-type")
    response_content = raw_content

    if distilled_content and distilled_content != raw_content:
        content = distilled_content.encode("utf-8")
        response_content = distilled_content
        media_type = "application/json"
        response_headers.pop("content-type", None)

    if (
        client_protocol is not None
        and client_protocol != ProtocolKind.ANTHROPIC
        and media_type == "application/json"
    ):
        try:
            content = convert_response(
                client_protocol,
                ProtocolKind.ANTHROPIC,
                content,
                "",
                tool_mapping=context.tool_mapping,
            )
        except ValueError as exc:
            raise _invalid_upstream("Invalid upstream response", exc) from exc
        response_content = decode_content_bytes(content)

    return await _json_upstream_result(
        response,
        content=content,
        media_type=media_type,
        headers=response_headers,
        parsed=parsed,
        attribution=attribution,
        context=context,
        image_count=0,
        response_content=(response_content if context.log_body_enabled else None),
    )


def _build_stream_result(
    response: httpx.Response,
    context: UpstreamResponseContext,
    stream_started_at: float,
    attribution: UpstreamAttribution,
) -> UpstreamResult:
    channel = context.channel
    client_protocol = context.client_protocol
    body = context.body
    chat_expected_choices = body.get("n", 1)
    if (
        isinstance(chat_expected_choices, bool)
        or not isinstance(chat_expected_choices, int)
        or chat_expected_choices < 1
    ):
        chat_expected_choices = 1
    capture = StreamCapture(
        capture_body=context.log_body_enabled,
        chat_expected_choices=chat_expected_choices,
        deadline=context.deadline,
        detection_rules=app_state.router.cooldown_detection_rules,
        response_headers=response.headers,
        attribution=attribution,
        event_format=(
            "ndjson" if is_ndjson_media_type(_response_media_type(response)) else None
        ),
    )
    raw_iter = stream_upstream_iterator(
        response,
        channel.protocol,
        capture,
        stream_started_at,
    )
    if (
        client_protocol == ProtocolKind.OPENAI_CHAT
        and channel.protocol == ProtocolKind.OPENAI_CHAT
    ):
        raw_iter = repair_chat_tool_call_stream(
            raw_iter,
            event_format="ndjson" if capture.event_format == "ndjson" else "sse",
        )

    needs_conversion = client_protocol is not None and needs_protocol_conversion(
        client_protocol, channel.protocol
    )
    restore_privacy = context.privacy is not None and bool(context.privacy.mapping)
    if needs_conversion:
        assert client_protocol is not None
        converted_iter = convert_stream_iterator(
            client_protocol,
            channel.protocol,
            raw_iter,
            body.get("model", ""),
            tool_mapping=context.tool_mapping,
        )
        stream_media = "text/event-stream"
    else:
        converted_iter = raw_iter
        stream_media = response.headers.get("content-type")

    ndjson = is_ndjson_media_type(stream_media)
    if restore_privacy:
        assert context.privacy is not None
        converted_iter = restore_privacy_stream(
            converted_iter,
            context.privacy,
            client_protocol or channel.protocol,
            capture,
            ndjson=ndjson,
        )
    if needs_conversion or restore_privacy:
        converted_iter = capture_converted_stream_iterator(converted_iter, capture)

    converted_iter = _stream_client_iterator(
        converted_iter, capture, client_protocol, channel.protocol, ndjson=ndjson
    )

    return UpstreamResult(
        response=FinalizingStreamingResponse(
            converted_iter,
            stream_capture=capture,
            upstream_response=response,
            status_code=response.status_code,
            media_type=stream_media,
            headers=passthrough_headers(response.headers),
            client_protocol=client_protocol or channel.protocol,
        ),
        is_stream=True,
        status_code=response.status_code,
        first_token_latency_ms=capture.first_token_latency_ms,
        upstream_model_name=body.get("model"),
        request_content=context.request_content,
        stream_capture=capture,
    )


async def _stream_client_iterator(
    stream: AsyncIterator[bytes],
    capture: StreamCapture,
    client_protocol: ProtocolKind | None,
    upstream_protocol: ProtocolKind,
    *,
    ndjson: bool = False,
) -> AsyncIterator[bytes]:
    try:
        async for chunk in stream:
            yield chunk
        if not capture.protocol_completed and not capture.errors:
            raise ValueError(
                f"{upstream_protocol.value} stream ended before a terminal event"
            )
    except (ValueError, httpx.HTTPError, GatewayTimeoutError) as exc:
        if not capture.errors:
            record_stream_error(
                capture,
                f"stream failed: {type(exc).__name__}: {exc}",
                status_code=502,
            )
        if client_protocol is not None and not capture.is_client_stream_completed:
            yield stream_error_frame(
                protocol=client_protocol,
                message=capture.errors[-1] if capture.errors else str(exc),
                error_type="privacy_error"
                if isinstance(exc, PrivacyError)
                else "upstream_error",
                ndjson=ndjson,
            )
        return
    except Exception as exc:
        if not capture.errors:
            record_stream_error(
                capture,
                f"stream failed: {type(exc).__name__}: {exc}",
                status_code=502,
            )
        raise
    else:
        capture.is_client_stream_completed = True


async def _build_json_result(
    response: httpx.Response,
    content: bytes,
    context: UpstreamResponseContext,
    attribution: UpstreamAttribution,
) -> UpstreamResult:
    channel = context.channel
    client_protocol = context.client_protocol
    body = context.body
    try:
        payload: object = json.loads(content)
    except ValueError as exc:
        raise UpstreamRequestError(
            status_code=502,
            detail=(
                f"Invalid upstream response body: {_describe_upstream_body(response, content)}"
            ),
            router_status_code=502,
        ) from exc
    attribution.observe_payload(payload)
    try:
        parsed = extract_response_usage(
            channel.protocol, payload, fallback_model=body.get("model")
        )
    except ValueError as exc:
        raise _invalid_upstream("Invalid upstream usage", exc) from exc
    if client_protocol is not None and needs_protocol_conversion(
        client_protocol, channel.protocol
    ):
        try:
            content = convert_response(
                client_protocol,
                channel.protocol,
                content,
                body.get("model", ""),
                tool_mapping=context.tool_mapping,
            )
        except ValueError as exc:
            raise _invalid_upstream("Invalid upstream response", exc) from exc

    response_content = (
        decode_log_content_bytes(content) if context.log_body_enabled else None
    )
    return await _json_upstream_result(
        response,
        content=content,
        media_type=response.headers.get("content-type"),
        headers=passthrough_headers(response.headers),
        parsed=parsed,
        attribution=attribution,
        context=context,
        image_count=(
            _image_count(body, payload)
            if channel.protocol == ProtocolKind.OPENAI_IMAGE
            else 0
        ),
        response_content=response_content,
    )


def prepare_upstream_request(
    channel: ChannelConfig,
    body: dict[str, object],
    *,
    credential_id: str | None,
    user_agent: str | None,
    forwarded_headers: Mapping[str, str] | None,
    upstream_headers_config: UpstreamHeadersConfig | None,
    model_group_headers: list[HeaderRule] | None,
    protocol_conversion: bool,
    log_body_enabled: bool,
    max_request_body_bytes: int,
    path_suffix: str | None = None,
    multipart_files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
) -> tuple[UpstreamRequest, bytes, str | None]:
    upstream = build_upstream_request(
        channel,
        body,
        credential_id=credential_id,
        user_agent=user_agent,
        forwarded_headers=forwarded_headers,
        upstream_headers_config=upstream_headers_config,
        model_group_headers=model_group_headers,
        protocol_conversion=protocol_conversion,
        path_suffix=path_suffix,
    )
    if multipart_files is not None:
        if channel.protocol == ProtocolKind.JEV:
            multipart_request = httpx.Request(
                "POST",
                upstream.url,
                files=[
                    (
                        "request",
                        (None, json_body_bytes(upstream.json_body), "application/json"),
                    ),
                    *multipart_files,
                ],
            )
        else:
            multipart_request = httpx.Request(
                "POST",
                upstream.url,
                data=upstream.json_body,
                files=multipart_files,
            )
        body_bytes = multipart_request.read()
        upstream.headers["content-type"] = multipart_request.headers["content-type"]
    else:
        body_bytes = json_body_bytes(upstream.json_body)
    request_content = dump_log_json(upstream.json_body) if log_body_enabled else None
    too_large_message = request_body_too_large_message(
        len(body_bytes), max_request_body_bytes
    )
    if too_large_message is not None:
        raise UpstreamRequestError(
            status_code=413,
            detail=too_large_message,
            router_status_code=None,
            error_type="request_too_large",
            skip_route_failure=True,
            stop_fallback=True,
            request_content=request_content,
        )
    return upstream, body_bytes, request_content


async def _send_channel_request(
    client: httpx.AsyncClient,
    request: UpstreamExecutionRequest,
) -> tuple[httpx.Response, float]:
    context = request.response_context
    timeout_message = context.deadline.timeout_message(kind="first_token")
    if context.deadline.is_first_token_expired():
        raise GatewayTimeoutError(timeout_message)
    send_started = False
    request.attempt.upstream_started = True
    try:
        with anyio.CancelScope(shield=True):
            await request.record_connecting()
        await anyio.lowlevel.checkpoint_if_cancelled()
        async with gateway_timeout_scope(
            context.deadline.first_token_remaining_seconds(),
            timeout_message=timeout_message,
        ):
            stream_started_at = perf_counter()
            send_started = True
            response = await _send_upstream(
                client,
                request.upstream,
                stream=bool(context.body.get("stream")),
                body_bytes=request.body_bytes,
            )
        return response, stream_started_at
    finally:
        request.attempt.upstream_started = send_started


async def _build_channel_result(
    response: httpx.Response,
    context: UpstreamResponseContext,
    stream_started_at: float,
    attribution: UpstreamAttribution,
) -> tuple[UpstreamResult, httpx.Response | None]:
    """Build a response result and return the response still owned by the caller."""
    channel = context.channel
    body = context.body
    original_response = response
    try:
        is_stream_request = bool(body.get("stream"))
        media_type = _response_media_type(response)
        is_event_stream = media_type == "text/event-stream"
        is_ndjson_stream = is_stream_request and is_ndjson_media_type(media_type)
        if is_stream_request and not is_event_stream and not is_ndjson_stream:
            response = await _sniff_stream_response(response, context.deadline)
            is_event_stream = _response_media_type(response) == "text/event-stream"
            if not is_event_stream:
                content = await _read_response_body(response, context.deadline)
                result = await _build_json_result(
                    response,
                    content,
                    context,
                    attribution,
                )
                result.first_token_latency_ms = elapsed_ms(stream_started_at)
                return result, response

        wants_anthropic_json = (
            not is_stream_request and channel.protocol == ProtocolKind.ANTHROPIC
        )
        buffered_content: bytes | None = None
        if wants_anthropic_json and not is_event_stream:
            # Some upstreams answer a non-stream request with SSE but label it JSON.
            buffered_content = await _read_response_body(response, context.deadline)
            is_event_stream = _looks_like_sse_body(buffered_content)
        if wants_anthropic_json and is_event_stream:
            result = await _build_anthropic_sse_to_json_result(
                response,
                content=buffered_content,
                context=context,
                attribution=attribution,
            )
            result.first_token_latency_ms = elapsed_ms(stream_started_at)
            return result, response
        if is_event_stream or is_ndjson_stream:
            result = _build_stream_result(
                response,
                context,
                stream_started_at,
                attribution,
            )
            return result, None
        if buffered_content is None:
            buffered_content = await _read_response_body(response, context.deadline)
        result = await _build_json_result(
            response,
            buffered_content,
            context,
            attribution,
        )
        result.first_token_latency_ms = elapsed_ms(stream_started_at)
        return result, response
    except BaseException:
        if response is not original_response:
            with anyio.CancelScope(shield=True):
                await response.aclose()
        raise


def _apply_gateway_fallback(
    attribution: UpstreamAttribution,
    channel: ChannelConfig,
    proxy_url: str | None,
    credential_id: str | None,
) -> None:
    if attribution.upstream_gateway is not None:
        return
    base_url = str(channel.base_url)
    cached_gateway = get_cached_gateway_probe(base_url, proxy_url)
    if cached_gateway is not None:
        attribution.set_gateway_fallback(cached_gateway, rank=25)
        return
    if credential_id:
        for item in channel.keys:
            if item.id == credential_id:
                if item.rate_source == "sub2api":
                    attribution.set_gateway_fallback("Sub2API", rank=15)
                elif item.rate_source == "newapi":
                    attribution.set_gateway_fallback("New-API", rank=15)
                break
    schedule_gateway_probe(base_url, proxy_url)


async def execute_upstream_request(
    request: UpstreamExecutionRequest,
) -> UpstreamResult:
    context = request.response_context
    proxy_url = resolve_upstream_proxy_url(context.channel, request.global_proxy_url)
    client = resolve_http_client(proxy_url)
    response: httpx.Response | None = None
    attribution = UpstreamAttribution()

    try:
        response, stream_started_at = await _send_channel_request(
            client,
            request,
        )
        actual_host = response.url.host or context.channel.base_url.host or ""
        attribution.observe_endpoint(response.headers, actual_host)
        _apply_gateway_fallback(
            attribution, context.channel, proxy_url, request.attempt.credential_id
        )
        response.raise_for_status()
        result, response = await _build_channel_result(
            response,
            context,
            stream_started_at,
            attribution,
        )
        return result
    except httpx.HTTPStatusError as exc:
        response = exc.response
        status_code = response.status_code
        detail = f"HTTP {status_code}"
        body_read_detail = ""
        if not response.is_stream_consumed:
            try:
                await _read_response_body(response, context.deadline)
            except (httpx.HTTPError, GatewayTimeoutError) as read_error:
                body_read_detail = (
                    f" (response body read failed: {type(read_error).__name__})"
                )
            else:
                detail = format_http_response_error(response)
        else:
            detail = format_http_response_error(response)
        if not body_read_detail and response.content:
            try:
                error_payload: object = response.json()
            except ValueError:
                error_payload = None
            if error_payload is not None:
                attribution.observe_payload(error_payload)
        retry_after_seconds = (
            parse_cooldown_seconds(response.headers.get("retry-after"))
            if status_code in (429, 503)
            else None
        )
        stop_fallback = (
            _is_request_level_client_error(status_code)
            or (context.channel.protocol == ProtocolKind.JEV and status_code == 415)
        ) and not (is_context_window_exceeded_error(detail))
        classification = classify_error(
            status_code,
            detail,
            app_state.router.cooldown_detection_rules,
            response.headers,
        )
        raise UpstreamRequestError(
            status_code=status_code,
            detail=f"{detail}{body_read_detail}",
            router_status_code=status_code,
            router_error_category=classification.category if classification else None,
            router_error_scope=classification.scope if classification else "model",
            router_retry_action=(
                RetryAction(classification.action)
                if classification is not None and classification.action is not None
                else None
            ),
            router_cooldown_seconds=(
                retry_after_seconds
                if retry_after_seconds is not None
                else classification.cooldown_seconds
                if classification
                else None
            ),
            stop_fallback=stop_fallback,
        ) from exc
    except httpx.HTTPError as exc:
        raise UpstreamRequestError(
            status_code=502,
            detail=format_transport_error(exc, request.upstream.url),
            router_status_code=None,
            router_error_category=ErrorCategory.NETWORK,
        ) from exc
    except GatewayTimeoutError as exc:
        raise UpstreamRequestError(
            status_code=504,
            detail=str(exc),
            router_status_code=None,
            router_error_category=ErrorCategory.TIMEOUT,
            error_type="gateway_timeout",
        ) from exc
    finally:
        _apply_gateway_fallback(
            attribution, context.channel, proxy_url, request.attempt.credential_id
        )
        if attribution.upstream_gateway is not None:
            request.attempt.upstream_gateway = attribution.upstream_gateway
        if attribution.upstream_provider is not None:
            request.attempt.upstream_provider = attribution.upstream_provider
        if attribution.upstream_engine is not None:
            request.attempt.upstream_engine = attribution.upstream_engine
        if response is not None:
            with anyio.CancelScope(shield=True):
                await response.aclose()


async def _send_upstream(
    client: httpx.AsyncClient,
    upstream: UpstreamRequest,
    *,
    stream: bool,
    body_bytes: bytes,
) -> httpx.Response:
    if stream:
        request = client.build_request(
            upstream.method,
            upstream.url,
            headers=upstream.headers,
            content=body_bytes,
        )
        return await client.send(request, stream=True)
    return await client.request(
        upstream.method,
        upstream.url,
        headers=upstream.headers,
        content=body_bytes,
    )
