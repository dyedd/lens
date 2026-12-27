from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

_MAX_NAME_LENGTH = 120

_DIRECT_HOSTS: dict[str, str] = {
    "api.openai.com": "OpenAI",
    "api.anthropic.com": "Anthropic",
    "generativelanguage.googleapis.com": "Google AI Studio",
    "api.deepseek.com": "DeepSeek",
    "api.siliconflow.cn": "SiliconFlow",
    "api.typesafe.ai": "TypeSafe AI",
    "api.us.typesafe.ai": "TypeSafe AI",
    "api.groq.com": "Groq",
    "api.cerebras.ai": "Cerebras",
    "api.fireworks.ai": "Fireworks AI",
}

_GATEWAY_HOSTS: dict[str, str] = {
    "openrouter.ai": "OpenRouter",
    "gateway.ai.cloudflare.com": "Cloudflare AI Gateway",
    "api.portkey.ai": "Portkey",
    "ai-gateway.vercel.sh": "Vercel AI Gateway",
}

_BEDROCK_HOST_RE = re.compile(
    r"bedrock-(?:runtime|runtime-fips|mantle)\.[a-z0-9-]+\.(?:amazonaws\.com(?:\.cn)?|api\.aws)"
)
_VERTEX_HOST_RE = re.compile(r"(?:[a-z0-9-]+-)?aiplatform\.googleapis\.com")


def _clean_name(value: object) -> str | None:
    if isinstance(value, str):
        name = value.strip()
        if 0 < len(name) <= _MAX_NAME_LENGTH and name.isprintable():
            return name
    return None


def _normalize_host(host: str) -> str:
    return host.strip().lower().rstrip(".")


def _lowercase_headers(headers: Mapping[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in headers.items():
        lower_key = key.lower()
        if lower_key not in normalized:
            normalized[lower_key] = value
    return normalized


def _has_nonempty_header(headers: Mapping[str, str], key: str) -> bool:
    value = headers.get(key)
    return isinstance(value, str) and bool(value.strip())


def _has_nonempty_header_prefix(headers: Mapping[str, str], prefix: str) -> bool:
    return any(
        key.startswith(prefix) and isinstance(value, str) and bool(value.strip())
        for key, value in headers.items()
    )


def _endpoint_host_provider(host: str) -> str | None:
    if not host:
        return None
    if _BEDROCK_HOST_RE.fullmatch(host):
        return "AWS Bedrock"
    if host.endswith(".openai.azure.com") or host.endswith(".openai.azure.cn"):
        return "Azure OpenAI"
    if host.endswith(".services.ai.azure.com") or host.endswith(".models.ai.azure.com"):
        return "Microsoft Foundry"
    if _VERTEX_HOST_RE.fullmatch(host):
        return "Vertex AI"
    return _DIRECT_HOSTS.get(host)


def _extract_error_provider(payload: Mapping[str, object]) -> str | None:
    error_candidates: list[Mapping[str, object]] = []
    top_error = payload.get("error")
    if isinstance(top_error, Mapping):
        error_candidates.append(top_error)
    response_obj = payload.get("response")
    if isinstance(response_obj, Mapping):
        response_error = response_obj.get("error")
        if isinstance(response_error, Mapping):
            error_candidates.append(response_error)
    if payload.get("type") == "error":
        error_candidates.append(payload)

    for error_obj in error_candidates:
        metadata = error_obj.get("metadata")
        if isinstance(metadata, Mapping):
            name = _clean_name(metadata.get("provider_name"))
            if name:
                return name
        name = _clean_name(error_obj.get("provider"))
        if name:
            return name
    return None


def _has_bedrock_payload_fields(envelope: Mapping[str, object]) -> bool:
    return (
        "amazon-bedrock-guardrailAction" in envelope
        or "amazon-bedrock-trace" in envelope
    )


def _has_groq_payload_id(payload: Mapping[str, object]) -> bool:
    groq = payload.get("x_groq")
    if not isinstance(groq, Mapping):
        return False
    return _clean_name(groq.get("id")) is not None


def _detect_vllm_fingerprint(envelope: Mapping[str, object]) -> bool:
    fingerprint = envelope.get("system_fingerprint")
    return isinstance(fingerprint, str) and fingerprint.strip().startswith("vllm-")


_SUB2API_STRONG_KEYS = frozenset(
    {
        "run_mode",
        "hide_ccs_import_button",
        "ccs_openai_default_model",
    }
)
_SUB2API_COMMON_KEYS = frozenset(
    {
        "site_name",
        "site_logo",
        "site_title_suffix",
        "registration_enabled",
        "version",
    }
)


def is_known_direct_provider_host(host: str) -> bool:
    normalized_host = _normalize_host(host)
    return _endpoint_host_provider(normalized_host) is not None


def is_known_gateway_host(host: str) -> bool:
    normalized_host = _normalize_host(host)
    return normalized_host in _GATEWAY_HOSTS


def detect_gateway_from_probe(
    path: str,
    status_code: int,
    headers: Mapping[str, str],
    payload: object = None,
) -> str | None:
    if not (200 <= status_code < 300):
        return None
    normalized_headers = _lowercase_headers(headers)
    if _has_nonempty_header(normalized_headers, "x-new-api-version"):
        return "New-API"
    if _has_nonempty_header(normalized_headers, "x-sub2api-boot-id"):
        return "Sub2API"
    if _has_nonempty_header_prefix(normalized_headers, "x-litellm-"):
        return "LiteLLM"

    normalized_path = path.rstrip("/") or "/"
    if normalized_path == "/health":
        if _has_nonempty_header(normalized_headers, "x-oneapi-request-id"):
            return "One-API family"
        return None

    if normalized_path == "/health/liveliness":
        if isinstance(payload, str) and payload.strip() == "I'm alive!":
            return "LiteLLM"
        return None

    if normalized_path == "/api/v1/settings/public":
        if isinstance(payload, Mapping) and payload.get("code") in {0, 200}:
            data = payload.get("data")
            if isinstance(data, Mapping):
                site_name = data.get("site_name")
                if isinstance(site_name, str) and "sub2api" in site_name.lower():
                    return "Sub2API"
                if any(key in data for key in _SUB2API_STRONG_KEYS):
                    return "Sub2API"
                if (
                    payload.get("code") == 0
                    and sum(1 for key in _SUB2API_COMMON_KEYS if key in data) >= 2
                ):
                    return "Sub2API"
        return None

    if normalized_path == "/api/status":
        if isinstance(payload, Mapping) and payload.get("success") is True:
            data = payload.get("data")
            if isinstance(data, Mapping):
                system_name = (
                    data.get("system_name").lower()
                    if isinstance(data.get("system_name"), str)
                    else ""
                )
                if (
                    "new api" in system_name
                    or "new-api" in system_name
                    or "enable_drawing" in data
                    or "enable_task" in data
                ):
                    return "New-API"
                if "one api" in system_name or "one-api" in system_name:
                    return "One-API"
                if "quota_per_unit" in data or (
                    "start_time" in data and "version" in data and "system_name" in data
                ):
                    return "One-API family"
        return None

    return None


@dataclass(slots=True)
class UpstreamAttribution:
    upstream_gateway: str | None = None
    upstream_provider: str | None = None
    upstream_engine: str | None = None
    _gateway_rank: int = 0
    _provider_rank: int = 0
    _engine_rank: int = 0

    def _set_gateway(self, value: str | None, rank: int) -> None:
        cleaned = _clean_name(value)
        if cleaned and rank > self._gateway_rank:
            self.upstream_gateway = cleaned
            self._gateway_rank = rank

    def set_gateway_fallback(self, value: str | None, *, rank: int = 25) -> None:
        self._set_gateway(value, rank)

    def _set_provider(self, value: str | None, rank: int) -> None:
        cleaned = _clean_name(value)
        if cleaned and rank > self._provider_rank:
            self.upstream_provider = cleaned
            self._provider_rank = rank

    def _set_engine(self, value: str | None, rank: int) -> None:
        cleaned = _clean_name(value)
        if cleaned and rank > self._engine_rank:
            self.upstream_engine = cleaned
            self._engine_rank = rank

    def _set_explicit_provider_or_engine(self, value: str | None, rank: int) -> None:
        cleaned = _clean_name(value)
        if not cleaned:
            return
        if cleaned.lower() == "vllm":
            self._set_engine("vLLM", rank)
            return
        self._set_provider(cleaned, rank)

    def observe_endpoint(self, headers: Mapping[str, str], host: str) -> None:
        normalized_headers = _lowercase_headers(headers)
        normalized_host = _normalize_host(host)

        # Gateway layer: strong headers first, then host fallback
        if _has_nonempty_header(normalized_headers, "x-new-api-version"):
            self._set_gateway("New-API", 45)
        elif (
            _has_nonempty_header(normalized_headers, "x-litellm-model-id")
            or _has_nonempty_header(normalized_headers, "x-litellm-call-id")
            or _has_nonempty_header(normalized_headers, "x-litellm-provider")
        ):
            self._set_gateway("LiteLLM", 40)
        elif _has_nonempty_header(normalized_headers, "x-openrouter-provider"):
            self._set_gateway("OpenRouter", 40)
        elif _has_nonempty_header(normalized_headers, "x-portkey-trace-id"):
            self._set_gateway("Portkey", 40)
        elif (
            _has_nonempty_header(normalized_headers, "cf-aig-log-id")
            or _has_nonempty_header(normalized_headers, "cf-aig-request-id")
            or _has_nonempty_header(normalized_headers, "cf-aig-event-id")
        ):
            self._set_gateway("Cloudflare AI Gateway", 40)
        elif _has_nonempty_header(normalized_headers, "x-oneapi-request-id"):
            self._set_gateway("One-API family", 30)

        gateway_host = _GATEWAY_HOSTS.get(normalized_host)
        if gateway_host:
            self._set_gateway(gateway_host, 20)

        # Provider layer: explicit gateway-forwarded provider headers
        for header_key in (
            "x-openrouter-provider",
            "x-litellm-provider",
            "x-portkey-provider",
        ):
            name = _clean_name(normalized_headers.get(header_key))
            if name:
                self._set_explicit_provider_or_engine(name, 45)
                break

        # Provider layer: strong exclusive headers
        if _has_nonempty_header(
            normalized_headers, "x-amzn-bedrock-service-tier"
        ) or _has_nonempty_header(
            normalized_headers, "x-amzn-bedrock-performanceconfig-latency"
        ):
            self._set_provider("AWS Bedrock", 40)
        elif _has_nonempty_header_prefix(normalized_headers, "anthropic-ratelimit-"):
            self._set_provider("Anthropic", 30)

        # Provider layer: host fallback
        host_provider = _endpoint_host_provider(normalized_host)
        if host_provider:
            self._set_provider(host_provider, 20)

        # Engine layer: host fallback
        if normalized_host.partition(".")[0] == "vllm":
            self._set_engine("vLLM", 20)

    def observe_payload(self, payload: object) -> None:
        if not isinstance(payload, Mapping):
            return

        envelopes: list[Mapping[str, object]] = [payload]
        for key in ("response", "message"):
            nested = payload.get(key)
            if isinstance(nested, Mapping):
                envelopes.append(nested)

        # Explicit provider field (highest priority)
        for envelope in envelopes:
            name = _clean_name(envelope.get("provider"))
            if name:
                self._set_explicit_provider_or_engine(name, 50)
                break

        # Structured error provider metadata (never reads generic payload metadata)
        error_provider = _extract_error_provider(payload)
        if error_provider:
            self._set_explicit_provider_or_engine(error_provider, 50)

        # Strong structured provider signals
        if any(_has_bedrock_payload_fields(envelope) for envelope in envelopes):
            self._set_provider("AWS Bedrock", 40)
        if _has_groq_payload_id(payload):
            self._set_provider("Groq", 40)

        # Strong engine fingerprint
        if any(_detect_vllm_fingerprint(envelope) for envelope in envelopes):
            self._set_engine("vLLM", 40)

    def snapshot_into_dict(self, target: dict[str, object]) -> None:
        if self.upstream_gateway is not None:
            target["upstream_gateway"] = self.upstream_gateway
        if self.upstream_provider is not None:
            target["upstream_provider"] = self.upstream_provider
        if self.upstream_engine is not None:
            target["upstream_engine"] = self.upstream_engine
