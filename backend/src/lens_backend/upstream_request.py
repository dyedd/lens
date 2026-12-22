from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import HTTPException
from lens_gateway.core.model_name_parser import parse_model_name
from lens_gateway.core.upstream_rules import (
    RuleContext,
    RuleLayer,
    apply_header_rules,
    merge_headers,
    request_rule_context,
    set_header,
)
from lens_gateway.core.urls import append_url_path, canonicalize_base_url
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.protocols import ChannelProxyMode, ProtocolKind
from lens_gateway.models.upstream_rules import HeaderRule, UpstreamHeadersConfig


@dataclass(frozen=True, slots=True)
class UpstreamRequest:
    method: str
    url: str
    headers: dict[str, str]
    json_body: dict[str, Any]


_PROTOCOL_PATHS = {
    ProtocolKind.OPENAI_CHAT: "chat/completions",
    ProtocolKind.OPENAI_RESPONSES: "responses",
    ProtocolKind.OPENAI_EMBEDDING: "embeddings",
    ProtocolKind.OPENAI_IMAGE: "images/generations",
    ProtocolKind.RERANK: "rerank",
    ProtocolKind.ANTHROPIC: "messages",
    ProtocolKind.JEV: "systemone",
}

_OPENAI_COMPATIBLE_PROTOCOLS = frozenset(
    {
        ProtocolKind.OPENAI_CHAT,
        ProtocolKind.OPENAI_RESPONSES,
        ProtocolKind.OPENAI_EMBEDDING,
        ProtocolKind.OPENAI_IMAGE,
        ProtocolKind.RERANK,
    }
)
_GLM_HOSTS = frozenset({"open.bigmodel.cn", "api.z.ai"})
_GLM_OPENAI_VERSIONED_PATHS = frozenset({"/api/paas/v4", "/api/coding/paas/v4"})
ANTHROPIC_VERSION = "2023-06-01"
_CLIENT_FORWARD_HEADERS = frozenset(
    {"accept", "accept-language", "x-request-id", "x-client-request-id"}
)
_ANTHROPIC_FORWARD_HEADERS = frozenset(
    {
        "x-app",
        "x-app-name",
        "x-app-ver",
        "x-client-app",
        "x-environment-runner-version",
    }
)
_ANTHROPIC_FORWARD_HEADER_PREFIXES = (
    "anthropic-",
    "x-anthropic-",
    "x-claude-code-",
    "x-claude-remote-",
    "x-stainless-",
)
_OPENAI_FORWARD_HEADERS = frozenset(
    {
        "originator",
        "version",
        "openai-beta",
        "session_id",
        "session-id",
        "conversation_id",
        "conversation-id",
        "thread_id",
        "thread-id",
    }
)


def build_upstream_request(
    channel: ChannelConfig,
    body: dict[str, Any],
    credential_id: str | None = None,
    user_agent: str | None = None,
    forwarded_headers: Mapping[str, str] | None = None,
    upstream_headers_config: UpstreamHeadersConfig | None = None,
    model_group_headers: list[HeaderRule] | None = None,
    protocol_conversion: bool = False,
    path_suffix: str | None = None,
) -> UpstreamRequest:
    api_key = resolve_channel_api_key(channel, credential_id=credential_id)
    context_model_name = str(body.get("model") or "")

    if channel.protocol == ProtocolKind.GEMINI:
        model_name = parse_model_name(context_model_name).base_model.removeprefix(
            "models/"
        )
        context_model_name = model_name
        if not model_name:
            raise HTTPException(status_code=400, detail="Gemini request requires model")

        payload = dict(body)
        payload.pop("model", None)
        is_stream = payload.pop("stream", False) is True
        method = "streamGenerateContent" if is_stream else "generateContent"
        url = append_url_path(
            _protocol_base_url(channel),
            f"models/{quote(model_name, safe='')}:{method}",
            query_params={"alt": "sse"} if is_stream else None,
        )
        default_headers = {
            **build_upstream_auth_headers(channel, api_key),
            "content-type": "application/json",
            "accept": "application/json",
        }
    else:
        suffix = path_suffix or _PROTOCOL_PATHS.get(channel.protocol)
        if suffix is None:
            raise HTTPException(
                status_code=500, detail=f"Unsupported protocol={channel.protocol.value}"
            )
        default_headers = {
            **build_upstream_auth_headers(channel, api_key),
            "content-type": "application/json",
            "accept": "application/json",
        }
        url = append_url_path(_protocol_base_url(channel), suffix)
        payload = dict(body)

    if forwarded_headers:
        default_headers.update(
            _forward_client_headers(forwarded_headers, channel.protocol)
        )
    if (
        protocol_conversion
        and channel.protocol != ProtocolKind.GEMINI
        and payload.get("stream") is True
    ):
        default_headers["accept"] = "text/event-stream"
    context = request_rule_context(
        url, model_name=context_model_name, protocol=channel.protocol
    )
    headers = build_upstream_headers(
        default_headers,
        channel.headers,
        user_agent=user_agent,
        upstream_headers_config=upstream_headers_config,
        model_group_headers=model_group_headers,
        context=context,
    )
    return UpstreamRequest(method="POST", url=url, headers=headers, json_body=payload)


def _forward_client_headers(
    headers: Mapping[str, str], protocol: ProtocolKind
) -> dict[str, str]:
    if protocol == ProtocolKind.JEV:
        return {
            name.lower(): "true"
            for name, value in headers.items()
            if name.lower()
            in {"typesafe-danger-zone-images", "typesafe-danger-zone-long-context"}
            and value.strip().lower() == "true"
        }
    if protocol == ProtocolKind.ANTHROPIC:
        allowed = _ANTHROPIC_FORWARD_HEADERS
        prefixes = _ANTHROPIC_FORWARD_HEADER_PREFIXES
    elif protocol in {ProtocolKind.OPENAI_CHAT, ProtocolKind.OPENAI_RESPONSES}:
        allowed = _OPENAI_FORWARD_HEADERS
        prefixes = ("x-codex-", "x-openai-")
    else:
        return {}
    connection_headers = {
        token.strip().lower()
        for name, value in headers.items()
        if name.lower() == "connection"
        for token in value.split(",")
    }
    forwarded: dict[str, str] = {}
    for name, value in headers.items():
        name = name.lower()
        if name in connection_headers or not (
            name in _CLIENT_FORWARD_HEADERS
            or name in allowed
            or name.startswith(prefixes)
        ):
            continue
        if value.strip():
            forwarded[name] = value.strip()
    return forwarded


def build_upstream_auth_headers(channel: ChannelConfig, api_key: str) -> dict[str, str]:
    if channel.protocol == ProtocolKind.GEMINI:
        return {"x-goog-api-key": api_key}
    if channel.protocol == ProtocolKind.ANTHROPIC:
        return {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION}
    return {"authorization": f"Bearer {api_key}"}


def build_upstream_headers(
    default_headers: dict[str, str],
    channel_headers: list[HeaderRule],
    user_agent: str | None = None,
    upstream_headers_config: UpstreamHeadersConfig | None = None,
    model_group_headers: list[HeaderRule] | None = None,
    *,
    path: str = "",
    model_name: str = "",
    context: RuleContext | None = None,
) -> dict[str, str]:
    """Apply default, global, channel, and model-group header rules."""
    if context is None:
        context = RuleContext(path=path, model_name=model_name, protocol="")
    headers: dict[str, str] = {}
    merge_headers(headers, default_headers)
    if user_agent and not any(
        rule.name.lower() == "user-agent"
        and rule.action in {"override", "append", "remove"}
        for rule in channel_headers
    ):
        set_header(headers, "user-agent", user_agent)
    global_rules = upstream_headers_config.rules if upstream_headers_config else ()
    return apply_header_rules(
        headers,
        [
            RuleLayer("global", headers=global_rules),
            RuleLayer("channel", headers=channel_headers),
            RuleLayer("model group", headers=model_group_headers or []),
        ],
        context=context,
    )


def _protocol_base_url(channel: ChannelConfig) -> str:
    root = canonicalize_base_url(str(channel.base_url))
    parsed = urlsplit(root)

    if channel.protocol == ProtocolKind.RERANK and parsed.path.rstrip("/").endswith(
        "/v2"
    ):
        return root

    if (
        channel.protocol in _OPENAI_COMPATIBLE_PROTOCOLS
        and (parsed.hostname or "") in _GLM_HOSTS
        and parsed.path.rstrip("/") in _GLM_OPENAI_VERSIONED_PATHS
    ):
        return root

    if channel.protocol in _OPENAI_COMPATIBLE_PROTOCOLS or channel.protocol in {
        ProtocolKind.ANTHROPIC,
        ProtocolKind.JEV,
    }:
        return append_url_path(root, "v1")
    if channel.protocol == ProtocolKind.GEMINI:
        return append_url_path(root, "v1beta")
    return root


def resolve_channel_api_key(
    channel: ChannelConfig, credential_id: str | None = None
) -> str:
    if credential_id:
        for item in channel.keys:
            if item.id == credential_id and item.key.strip():
                return item.key.strip()
        raise HTTPException(
            status_code=503,
            detail=f"Credential {credential_id} is not available for channel {channel.name}",
        )

    for item in channel.keys:
        if item.key.strip():
            return item.key.strip()
    raise HTTPException(
        status_code=503,
        detail=f"No enabled credentials available for channel {channel.name}",
    )


def resolve_proxy_url(
    proxy_mode: ChannelProxyMode,
    channel_proxy: str,
    global_proxy_url: str | None = None,
) -> str | None:
    if proxy_mode == ChannelProxyMode.DIRECT:
        return None
    if proxy_mode == ChannelProxyMode.CUSTOM:
        return channel_proxy.strip() or None
    global_proxy = (global_proxy_url or "").strip()
    return global_proxy or None


def resolve_upstream_proxy_url(
    channel: ChannelConfig, global_proxy_url: str | None = None
) -> str | None:
    return resolve_proxy_url(
        channel.proxy_mode, channel.channel_proxy, global_proxy_url
    )


def resolve_channel_model_list_url(channel: ChannelConfig, api_key: str) -> str:
    """Build the model-list endpoint URL, sized to fetch one full page."""
    query_params = {
        ProtocolKind.ANTHROPIC: {"limit": "1000"},
        ProtocolKind.GEMINI: {"key": api_key, "pageSize": "1000"},
    }.get(channel.protocol)
    if channel.model_list_url is not None:
        list_url = canonicalize_base_url(str(channel.model_list_url))
        if urlsplit(list_url).path.strip("/"):
            return append_url_path(list_url, query_params=query_params)
    root = _protocol_base_url(channel)
    return append_url_path(root, "models", query_params=query_params)
