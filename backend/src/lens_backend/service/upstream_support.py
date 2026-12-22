from __future__ import annotations

import json
import re
from collections.abc import Mapping
from contextlib import suppress
from functools import lru_cache
from html.parser import HTMLParser
from typing import Any

import httpx

from lens_backend import __version__
from lens_backend.service.app_context import app_state

GENERIC_USER_AGENT_TOKENS = (
    "python-httpx",
    "python/httpx",
    "python-requests",
    "python/requests",
    "python/http",
    "aiohttp",
    "httpcore",
    "urllib",
)

_DIRECT_HOSTS = {
    "api.openai.com": "OpenAI",
    "api.anthropic.com": "Anthropic",
    "generativelanguage.googleapis.com": "Google AI Studio",
    "api.deepseek.com": "DeepSeek",
    "api.siliconflow.cn": "SiliconFlow",
    "api.typesafe.ai": "TypeSafe AI",
    "api.us.typesafe.ai": "TypeSafe AI",
}


def provider_name(value: object) -> str | None:
    if isinstance(value, str):
        name = value.strip()
        if 0 < len(name) <= 120 and name.isprintable():
            return name
    return None


def response_provider(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return None
    for envelope in (payload, payload.get("response"), payload.get("message")):
        if isinstance(envelope, dict):
            name = provider_name(envelope.get("provider"))
            if name:
                return name
    return None


def endpoint_provider(headers: Mapping[str, str], host: str) -> str | None:
    for key in ("x-openrouter-provider", "x-litellm-provider"):
        name = provider_name(headers.get(key))
        if name:
            return name
    if (
        "x-amzn-bedrock-service-tier" in headers
        or "x-amzn-bedrock-performanceconfig-latency" in headers
    ):
        return "AWS Bedrock"
    if re.fullmatch(
        r"bedrock-(?:runtime|mantle)\.[a-z0-9-]+\.(?:amazonaws\.com(?:\.cn)?|api\.aws)",
        host,
    ):
        return "AWS Bedrock"
    if host.partition(".")[0] == "vllm":
        return "vLLM"
    return _DIRECT_HOSTS.get(host)


def passthrough_headers(headers: httpx.Headers) -> dict[str, str]:
    allowed = {}
    for key in (
        "content-type",
        "cache-control",
        "request-id",
        "x-request-id",
        "anthropic-request-id",
        "x-goog-request-id",
        "x-codex-turn-state",
    ):
        if key in headers:
            allowed[key] = headers[key]
    return allowed


def format_channel_error(detail: Any) -> str:
    detail_text = str(detail).strip() if detail is not None else ""
    if not detail_text:
        detail_text = "Unknown error"
    return summarize_html_error_detail(detail_text)


class _HtmlTitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_title = False
        self._title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)

    def title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self._title_parts)).strip()


def format_http_response_error(response: httpx.Response) -> str:
    detail = response.text or f"HTTP {response.status_code}"
    with suppress(ValueError, RecursionError):
        detail = json.dumps(json.loads(detail), ensure_ascii=False)
    return summarize_html_error_detail(
        detail,
        status_code=response.status_code,
        content_type=response.headers.get("content-type"),
    )


def summarize_html_error_detail(
    detail: str,
    *,
    status_code: int | None = None,
    content_type: str | None = None,
) -> str:
    detail_text = detail.strip()
    if not detail_text:
        return f"HTTP {status_code}" if status_code is not None else "Unknown error"
    if not _looks_like_html(detail_text, content_type):
        return detail_text

    title = _extract_html_title(detail_text)
    if title:
        if status_code is not None:
            return f"HTTP {status_code}: {title}"
        return f"HTML error response: {title}"
    if status_code is not None:
        return f"HTTP {status_code}: HTML error response"
    return "HTML error response"


def _looks_like_html(detail: str, content_type: str | None = None) -> bool:
    if content_type and "html" in content_type.lower():
        return True
    lowered = detail[:1000].lower()
    return "<html" in lowered or "<!doctype html" in lowered or "<title" in lowered


def _extract_html_title(detail: str) -> str:
    parser = _HtmlTitleParser()
    parser.feed(detail)
    parser.close()
    return parser.title()[:200]


def format_transport_error(exc: httpx.HTTPError, fallback_url: str) -> str:
    error_type = exc.__class__.__name__
    request = exc.request if hasattr(exc, "request") else None
    target_url = (
        str(request.url) if request and hasattr(request, "url") else fallback_url
    )
    try:
        target_label = str(httpx.URL(target_url).copy_with(query=None))
    except httpx.InvalidURL:
        target_label = target_url
    detail_text = str(exc).strip()
    if detail_text:
        return f"Transport error ({error_type}) while requesting {target_label}: {detail_text}"
    return f"Transport error ({error_type}) while requesting {target_label}"


@lru_cache(maxsize=1)
def default_lens_user_agent() -> str:
    return f"Lens/{__version__}"


def sanitize_user_agent(value: str | None) -> str:
    clean_value = (value or "").strip()
    if not clean_value:
        return ""
    return "".join(
        char for char in clean_value if ord(char) >= 32 and ord(char) != 127
    )[:300].strip()


def effective_user_agent_from_headers(headers: Mapping[str, str], fallback: str) -> str:
    for name, value in headers.items():
        if name.lower() == "user-agent":
            return sanitize_user_agent(value)
    return fallback


def is_generic_user_agent(value: str) -> bool:
    lower_value = value.strip().lower()
    if not lower_value:
        return True
    return any(token in lower_value for token in GENERIC_USER_AGENT_TOKENS)


def resolve_http_client(proxy_url: str | None) -> httpx.AsyncClient:
    return app_state.get_http_client(proxy_url)
