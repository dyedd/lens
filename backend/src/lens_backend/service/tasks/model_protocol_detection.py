"""Detect supported upstream protocols by combining catalog metadata and active probes."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from fastapi import Request
from lens_gateway.core.errors import ModelCatalogIncompleteError, ModelDiscoveryError
from lens_gateway.core.model_protocols import (
    ENDPOINT_KIND_PROTOCOLS,
    NON_CHAT_PROTOCOL_ORDER,
    chat_probe_order,
    non_chat_model_protocol,
)
from lens_gateway.core.protocol_reachability import CHAT_PROTOCOLS
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.protocols import ProtocolKind

from lens_backend.models.site_model_test import (
    ModelTestMode,
    ProtocolDetectionStatus,
    SiteModelProtocolDetectionRequest,
    SiteModelProtocolDetectionResult,
    SiteModelTestRequest,
    SiteModelTestResult,
)
from lens_backend.service.tasks.model_discovery import (
    NATIVE_LISTING_PROTOCOLS,
    fetch_upstream_model_list,
)
from lens_backend.service.tasks.site_model_probe import (
    run_site_model_probe,
    run_until_request_disconnect,
)

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_SECONDS = 12.0
CONSECUTIVE_TIMEOUT_ABORT_LIMIT = 2
CLIENT_DISCONNECTED_REASON = "Client disconnected"
# site_model_probe maps wrong-protocol 200 JSON to 502 with this prefix rather than transport failure.
INVALID_UPSTREAM_RESPONSE_PREFIX = "Invalid upstream response:"

CIRCUIT_BREAKER_DEFAULTS: dict[int, str] = {
    429: "Upstream rate limited (429)",
    502: "Upstream transport error",
    504: "Upstream request timed out",
}
MODEL_UNAVAILABLE_MARKERS = (
    "model_not_found",
    "model not found",
    "does not exist",
    "no available channel",
    "invalid model",
    "unknown model",
    "unsupported model",
    "model is not supported",
    "is not found for api version",
    "is not supported for generatecontent",
    "无可用渠道",
    "模型不存在",
)
ACL_DENIED_MARKERS = (
    "not allowed",
    "not permitted",
    "not authorized to access",
    "cannot access",
    "only available for",
    "无权",
    "不允许",
)
CLI_RETRY_MARKERS: dict[ProtocolKind, tuple[ModelTestMode, tuple[str, ...]]] = {
    ProtocolKind.ANTHROPIC: ("claude", ("claude code",)),
    ProtocolKind.OPENAI_RESPONSES: (
        "codex",
        (
            "codex",
            "stream must be set to true",
            "store must be set to false",
        ),
    ),
}


@dataclass(kw_only=True)
class BatchProbeState:
    unsupported_endpoints: set[ProtocolKind] = field(default_factory=set)
    consecutive_timeouts: int = 0
    has_verified_auth: bool = False
    abort_reason: str | None = None


async def detect_site_model_protocols(
    payload: SiteModelProtocolDetectionRequest,
    request: Request | None = None,
) -> list[SiteModelProtocolDetectionResult]:
    """Detect supported upstream protocols for each requested model in order."""
    pinned_protocol = ENDPOINT_KIND_PROTOCOLS.get(payload.endpoint_kind)
    if pinned_protocol is not None:
        return [
            _detection_result(model_name, [pinned_protocol])
            for model_name in payload.model_names
        ]

    results_by_model = {
        model_name: _detection_result(model_name, [protocol])
        for model_name in payload.model_names
        if (protocol := non_chat_model_protocol(model_name)) is not None
    }
    pending_chat_models = [
        model_name
        for model_name in payload.model_names
        if model_name not in results_by_model
    ]
    if not pending_chat_models:
        return [results_by_model[model_name] for model_name in payload.model_names]

    declared_by_model: dict[str, tuple[ProtocolKind, ...]] = {}
    native_listing: ProtocolKind | None = None
    batch_state = BatchProbeState()
    if payload.supports_model_listing:
        declared_by_model, native_listing = await _fetch_catalog_hints(
            payload, request, batch_state
        )

    for model_name in pending_chat_models:
        if batch_state.abort_reason is None and await _client_disconnected(request):
            batch_state.abort_reason = CLIENT_DISCONNECTED_REASON
        if batch_state.abort_reason is not None:
            results_by_model[model_name] = _detection_result(
                model_name, status="aborted", reason=batch_state.abort_reason
            )
            continue
        declared_protocols = declared_by_model.get(model_name.casefold(), ())
        non_chat_declared = [
            protocol
            for protocol in NON_CHAT_PROTOCOL_ORDER
            if protocol in declared_protocols
        ]
        if non_chat_declared:
            results_by_model[model_name] = _detection_result(
                model_name, non_chat_declared
            )
            continue
        declared_chat = tuple(
            protocol for protocol in declared_protocols if protocol in CHAT_PROTOCOLS
        )
        results_by_model[model_name] = await _probe_chat_model(
            payload,
            model_name,
            declared_chat=declared_chat,
            native_listing=native_listing,
            batch_state=batch_state,
            request=request,
        )

    return [results_by_model[model_name] for model_name in payload.model_names]


async def _fetch_catalog_hints(
    payload: SiteModelProtocolDetectionRequest,
    request: Request | None,
    batch_state: BatchProbeState,
) -> tuple[dict[str, tuple[ProtocolKind, ...]], ProtocolKind | None]:
    explicit_list_url = payload.model_list_url or (
        payload.base_url if payload.endpoint_kind == "models" else None
    )
    credential = payload.credential
    listing_channel = ChannelConfig(
        id="protocol-detection",
        name=credential.name or "protocol-detection",
        protocol=ProtocolKind.OPENAI_CHAT,
        base_url=explicit_list_url or payload.base_url,
        endpoint_kind=(
            "models" if explicit_list_url is not None else payload.endpoint_kind
        ),
        model_list_url=explicit_list_url,
        api_key=credential.api_key,
        headers=payload.headers,
        keys=[
            {
                "id": credential.id,
                "key": credential.api_key,
                "remark": credential.name,
            }
        ],
        proxy_mode=payload.proxy_mode,
        channel_proxy=payload.channel_proxy,
    )
    try:
        model_list = await run_until_request_disconnect(
            fetch_upstream_model_list(listing_channel),
            request,
            timeout_seconds=PROBE_TIMEOUT_SECONDS,
        )
    except (ModelDiscoveryError, ModelCatalogIncompleteError, TimeoutError) as exc:
        logger.debug(
            "Skipping model listing during protocol detection: %s",
            exc or type(exc).__name__,
        )
        return {}, None
    if model_list is None:
        batch_state.abort_reason = CLIENT_DISCONNECTED_REASON
        return {}, None

    return (
        {
            model.name.casefold(): model.protocols
            for model in model_list.models
            if model.protocols
        },
        (
            model_list.protocol
            if explicit_list_url is None
            and model_list.protocol in NATIVE_LISTING_PROTOCOLS
            else None
        ),
    )


async def _probe_chat_model(
    payload: SiteModelProtocolDetectionRequest,
    model_name: str,
    *,
    declared_chat: tuple[ProtocolKind, ...],
    native_listing: ProtocolKind | None,
    batch_state: BatchProbeState,
    request: Request | None,
) -> SiteModelProtocolDetectionResult:
    normalized_model = model_name.strip().lower()
    # Official Anthropic 404s omit "not found" and report "model: <name>".
    model_unavailable_markers = (
        *MODEL_UNAVAILABLE_MARKERS,
        f"model: {normalized_model}",
    )
    detected_protocols: list[ProtocolKind] = []
    tried_count = 0
    auth_failure_count = 0
    model_unavailable_reason = ""
    auth_reason = ""
    primary_reason = ""
    fallback_reason = ""

    for protocol in chat_probe_order(
        model_name, declared=declared_chat, native_listing=native_listing
    ):
        if detected_protocols and protocol not in declared_chat:
            break
        if protocol in batch_state.unsupported_endpoints:
            continue
        tried_count += 1
        probe_result, used_cli_retry = await _probe_protocol(
            payload,
            model_name,
            protocol,
            request,
            normalized_model=normalized_model,
            model_unavailable_markers=model_unavailable_markers,
        )
        if await _client_disconnected(request, probe_result):
            batch_state.abort_reason = CLIENT_DISCONNECTED_REASON
            return _detection_result(
                model_name, status="aborted", reason=CLIENT_DISCONNECTED_REASON
            )
        if probe_result.success:
            batch_state.consecutive_timeouts = 0
            batch_state.has_verified_auth = True
            detected_protocols.append(protocol)
            if protocol not in declared_chat:
                return _detection_result(model_name, detected_protocols)
            continue

        status_code = probe_result.status_code
        error_message = probe_result.error_message
        breaker_default = (
            None
            if status_code == 502
            and error_message.startswith(INVALID_UPSTREAM_RESPONSE_PREFIX)
            else CIRCUIT_BREAKER_DEFAULTS.get(status_code or 0)
        )
        if breaker_default is not None:
            reason = error_message or breaker_default
            if status_code == 504:
                batch_state.consecutive_timeouts += 1
                if batch_state.consecutive_timeouts < CONSECUTIVE_TIMEOUT_ABORT_LIMIT:
                    return _detection_result(
                        model_name, status="inconclusive", reason=reason
                    )
            batch_state.abort_reason = reason
            return _detection_result(model_name, status="aborted", reason=reason)

        normalized_error = error_message.lower()
        if any(marker in normalized_error for marker in model_unavailable_markers):
            model_unavailable_reason = model_unavailable_reason or error_message
        elif status_code in {404, 405, 501}:
            batch_state.unsupported_endpoints.add(protocol)
            fallback_reason = fallback_reason or error_message
        else:
            if status_code == 401 or (
                status_code == 403
                and not used_cli_retry
                and not any(marker in normalized_error for marker in ACL_DENIED_MARKERS)
            ):
                auth_failure_count += 1
                auth_reason = auth_reason or error_message
            else:
                primary_reason = primary_reason or error_message

    batch_state.consecutive_timeouts = 0
    if detected_protocols:
        return _detection_result(model_name, detected_protocols)
    if (
        tried_count > 0
        and auth_failure_count == tried_count
        and not batch_state.has_verified_auth
    ):
        reason = auth_reason or "Upstream rejected credentials"
        batch_state.abort_reason = reason
        return _detection_result(model_name, status="aborted", reason=reason)

    return _detection_result(
        model_name,
        status="inconclusive",
        reason=(
            model_unavailable_reason
            or primary_reason
            or auth_reason
            or fallback_reason
            or (
                "All candidate protocol endpoints are unsupported on this address"
                if tried_count == 0
                else "No supported protocol matched"
            )
        ),
    )


async def _probe_protocol(
    payload: SiteModelProtocolDetectionRequest,
    model_name: str,
    protocol: ProtocolKind,
    request: Request | None,
    *,
    normalized_model: str,
    model_unavailable_markers: tuple[str, ...],
) -> tuple[SiteModelTestResult, bool]:
    async def send_probe(test_mode: ModelTestMode) -> SiteModelTestResult:
        return await run_site_model_probe(
            SiteModelTestRequest(
                protocol=protocol,
                base_url_id=payload.base_url_id,
                base_url=payload.base_url,
                headers=payload.headers,
                proxy_mode=payload.proxy_mode,
                channel_proxy=payload.channel_proxy,
                param_override=payload.param_override,
                credential=payload.credential,
                model_name=model_name,
                test_mode=test_mode,
            ),
            request,
            timeout_seconds=PROBE_TIMEOUT_SECONDS,
        )

    probe_result = await send_probe("direct")
    cli_retry = CLI_RETRY_MARKERS.get(protocol)
    if (
        probe_result.success
        or cli_retry is None
        or probe_result.status_code not in {400, 403}
    ):
        return probe_result, False
    normalized_error = probe_result.error_message.lower()
    error_without_model = normalized_error.replace(normalized_model, "")
    if (
        any(marker in normalized_error for marker in model_unavailable_markers)
        or not any(marker in error_without_model for marker in cli_retry[1])
        or await _client_disconnected(request, probe_result)
    ):
        return probe_result, False
    return await send_probe(cli_retry[0]), True


def _detection_result(
    model_name: str,
    protocols: list[ProtocolKind] | None = None,
    *,
    status: ProtocolDetectionStatus = "detected",
    reason: str = "",
) -> SiteModelProtocolDetectionResult:
    return SiteModelProtocolDetectionResult(
        model_name=model_name,
        protocols=protocols or [],
        status=status,
        reason=reason,
    )


async def _client_disconnected(
    request: Request | None, probe_result: SiteModelTestResult | None = None
) -> bool:
    return (
        probe_result is not None
        and not probe_result.success
        and probe_result.status_code is None
        and not probe_result.error_message
    ) or (request is not None and await request.is_disconnected())
