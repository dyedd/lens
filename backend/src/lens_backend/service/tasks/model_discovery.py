from __future__ import annotations

import httpx
from fastapi import HTTPException
from lens_gateway.core.errors import (
    LensError,
    ModelCatalogIncompleteError,
    ModelDiscoveryError,
)
from lens_gateway.core.model_catalog import (
    UpstreamModel,
    UpstreamModelList,
    parse_model_list,
)
from lens_gateway.core.model_names import (
    ModelPatternKind,
    classify_model_pattern,
    filter_model_names,
)
from lens_gateway.core.model_protocols import (
    ENDPOINT_KIND_PROTOCOLS,
    NON_CHAT_PROTOCOL_ORDER,
    non_chat_model_protocol,
)
from lens_gateway.core.upstream_request import (
    build_upstream_auth_headers,
    build_upstream_headers,
    resolve_channel_api_key,
    resolve_channel_model_list_url,
    resolve_upstream_proxy_url,
)
from lens_gateway.core.upstream_rules import request_rule_context
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.protocols import ProtocolKind
from lens_gateway.models.upstream_rules import UpstreamHeadersConfig

from lens_backend.models.site_model_test import ProtocolSource
from lens_backend.models.sites import SiteBaseUrlKind
from lens_backend.service.app_context import app_state
from lens_backend.service.upstream_support import (
    default_lens_user_agent,
    format_http_response_error,
    resolve_http_client,
)

LISTING_PROTOCOLS = (
    ProtocolKind.OPENAI_CHAT,
    ProtocolKind.ANTHROPIC,
    ProtocolKind.GEMINI,
)
NATIVE_LISTING_PROTOCOLS = frozenset({ProtocolKind.ANTHROPIC, ProtocolKind.GEMINI})
MAX_MODEL_LIST_PAGES = 100


def model_list_protocols(
    model: UpstreamModel,
    listing_protocol: ProtocolKind,
    endpoint_kind: SiteBaseUrlKind,
) -> tuple[tuple[ProtocolKind, ...], ProtocolSource]:
    pinned = ENDPOINT_KIND_PROTOCOLS.get(endpoint_kind)
    if pinned is not None:
        return (pinned,), "endpoint"
    specialized = tuple(
        protocol for protocol in NON_CHAT_PROTOCOL_ORDER if protocol in model.protocols
    )
    if specialized:
        return specialized, "catalog"
    if inferred := non_chat_model_protocol(model.name):
        return (inferred,), "name"
    if model.protocols:
        return model.protocols, "catalog"
    if listing_protocol == ProtocolKind.JEV:
        return (ProtocolKind.JEV,), "catalog"
    if listing_protocol in NATIVE_LISTING_PROTOCOLS:
        return (listing_protocol,), "catalog"
    return (ProtocolKind.OPENAI_RESPONSES,), "default"


async def fetch_upstream_model_list(
    channel: ChannelConfig, protocols: tuple[ProtocolKind, ...] | None = None
) -> UpstreamModelList:
    """List models with the first listing protocol the upstream accepts."""
    if protocols is None:
        pinned = ENDPOINT_KIND_PROTOCOLS.get(channel.endpoint_kind)
        if pinned == ProtocolKind.JEV:
            protocols = (ProtocolKind.JEV,)
        elif pinned in NATIVE_LISTING_PROTOCOLS:
            protocols = (pinned, ProtocolKind.OPENAI_CHAT)
        elif pinned is not None:
            protocols = (ProtocolKind.OPENAI_CHAT,)
        else:
            protocols = LISTING_PROTOCOLS
    errors: list[ModelDiscoveryError] = []
    for protocol in protocols:
        try:
            models = await fetch_upstream_models(
                channel.model_copy(update={"protocol": protocol})
            )
        except ModelCatalogIncompleteError:
            raise
        except ModelDiscoveryError as exc:
            if exc.is_transport_error or exc.status_code == 429:
                raise
            errors.append(exc)
            continue
        return UpstreamModelList(protocol=protocol, models=models)
    if len(errors) == 1:
        raise errors[0]
    if not errors:
        raise ModelDiscoveryError("No model listing protocol is available")
    raise ModelDiscoveryError(
        status_code=errors[0].status_code,
        message="; ".join(
            f"{protocol.value}: {exc.public_message}"
            for protocol, exc in zip(protocols, errors, strict=True)
        ),
    ) from errors[-1]


async def fetch_model_rule_list(
    channel: ChannelConfig,
    pattern: str,
    protocols: tuple[ProtocolKind, ...] | None = None,
) -> UpstreamModelList:
    rules = [line.strip() for line in pattern.splitlines() if line.strip()]
    literal_names = {
        rule
        for rule in rules
        if classify_model_pattern(rule) is ModelPatternKind.LITERAL
    }
    filters = [rule for rule in rules if rule not in literal_names]
    catalog = (
        await fetch_upstream_model_list(channel, protocols)
        if filters
        else UpstreamModelList(protocol=channel.protocol, models=[])
    )
    upstream_names = {model.name for model in catalog.models}
    kept_names = set().union(
        *(filter_model_names(upstream_names, rule) for rule in rules)
    )
    models = {model.name: model for model in catalog.models if model.name in kept_names}
    folded_names = {name.casefold() for name in models}
    for name in sorted(literal_names):
        if name.casefold() not in folded_names:
            models[name] = UpstreamModel(name=name)
            folded_names.add(name.casefold())
    return UpstreamModelList(protocol=catalog.protocol, models=list(models.values()))


async def fetch_upstream_models(channel: ChannelConfig) -> list[UpstreamModel]:
    runtime = await app_state.settings_repo.get_runtime_settings()
    proxy_url = resolve_upstream_proxy_url(channel, runtime["proxy_url"])
    client = resolve_http_client(proxy_url)
    models: dict[str, UpstreamModel] = {}
    seen_cursors: set[tuple[str, str]] = set()
    has_page = False

    try:
        request = _model_list_request(channel, runtime["upstream_headers_config"])
        for _ in range(MAX_MODEL_LIST_PAGES):
            response = await client.request(**request, timeout=30)
            response.raise_for_status()
            payload = response.json()
            for model in parse_model_list(payload, protocol=channel.protocol):
                models.setdefault(model.name, model)
            has_page = True

            next_page_token = payload.get("nextPageToken")
            if next_page_token is not None:
                if not isinstance(next_page_token, str):
                    raise ValueError("Model list nextPageToken must be a string")
                if not next_page_token.strip():
                    return list(models.values())
                cursor = next_page_token
                param = "pageToken"
            else:
                has_more = payload.get("has_more", False)
                if has_more is None:
                    has_more = False
                if not isinstance(has_more, bool):
                    raise ValueError("Model list has_more must be a boolean")
                if not has_more:
                    return list(models.values())
                cursor = payload.get("last_id")
                if not isinstance(cursor, str) or not cursor.strip():
                    raise ValueError("Model list pagination is missing last_id")
                param = (
                    "after_id"
                    if channel.protocol == ProtocolKind.ANTHROPIC
                    else "after"
                )
            if (param, cursor) in seen_cursors:
                raise ValueError("Model list pagination repeated a cursor")
            seen_cursors.add((param, cursor))
            request["url"] = httpx.URL(request["url"]).copy_set_param(param, cursor)
        raise ValueError("Model list pagination exceeded the page limit")
    except (httpx.HTTPError, HTTPException, LensError, ValueError) as exc:
        error_type = ModelCatalogIncompleteError if has_page else ModelDiscoveryError
        if isinstance(exc, HTTPException):
            raise error_type(str(exc.detail), status_code=exc.status_code) from exc
        if isinstance(exc, LensError):
            raise error_type(exc.public_message, status_code=exc.status_code) from exc
        if isinstance(exc, httpx.HTTPStatusError):
            raise error_type(
                format_http_response_error(exc.response),
                status_code=exc.response.status_code,
            ) from exc
        if isinstance(exc, httpx.HTTPError):
            raise error_type(
                f"Transport error: {exc}",
                is_transport_error=True,
            ) from exc
        raise error_type(str(exc), status_code=400) from exc


def _model_list_request(
    channel: ChannelConfig, upstream_headers_config: UpstreamHeadersConfig | None = None
) -> dict[str, object]:
    api_key = resolve_channel_api_key(channel)
    url = resolve_channel_model_list_url(channel, api_key)
    headers = build_upstream_headers(
        build_upstream_auth_headers(channel, api_key),
        list(channel.headers),
        user_agent=default_lens_user_agent(),
        upstream_headers_config=upstream_headers_config,
        context=request_rule_context(url, model_name="", protocol=channel.protocol),
    )
    return {"method": "GET", "url": url, "headers": headers}
