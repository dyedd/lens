from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urlsplit

import httpx
from lens_gateway.core.upstream_attribution import (
    detect_gateway_from_probe,
    is_known_direct_provider_host,
    is_known_gateway_host,
)

from lens_backend.service.upstream_support import (
    default_lens_user_agent,
    resolve_http_client,
)

logger = logging.getLogger(__name__)

_PROBE_PATHS: tuple[str, ...] = (
    "/api/v1/settings/public",
    "/api/status",
    "/health",
    "/health/liveliness",
)
_PROBE_TIMEOUT_SECONDS = 3.0
_MAX_PROBE_BODY_BYTES = 64 * 1024
_HIT_TTL_SECONDS = 6 * 3600.0
_MISS_TTL_SECONDS = 10 * 60.0


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    gateway: str | None
    expires_at: float


_CACHE: dict[tuple[str, str | None], _CacheEntry] = {}
_IN_FLIGHT: set[tuple[str, str | None]] = set()
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


def _extract_origin(url: str) -> tuple[str, str] | None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    return f"{parsed.scheme}://{parsed.netloc}", parsed.hostname


def get_cached_gateway_probe(base_url: str, proxy_url: str | None) -> str | None:
    origin_info = _extract_origin(base_url)
    if origin_info is None:
        return None
    origin, _ = origin_info
    entry = _CACHE.get((origin, proxy_url))
    if entry is None:
        return None
    if monotonic() >= entry.expires_at:
        _CACHE.pop((origin, proxy_url), None)
        return None
    return entry.gateway


def should_probe_gateway(base_url: str, proxy_url: str | None) -> bool:
    origin_info = _extract_origin(base_url)
    if origin_info is None:
        return False
    origin, host = origin_info
    if is_known_direct_provider_host(host) or is_known_gateway_host(host):
        return False
    key = (origin, proxy_url)
    if key in _IN_FLIGHT:
        return False
    entry = _CACHE.get(key)
    if entry is not None and monotonic() < entry.expires_at:
        return False
    return True


def schedule_gateway_probe(base_url: str, proxy_url: str | None) -> None:
    if not should_probe_gateway(base_url, proxy_url):
        return
    origin_info = _extract_origin(base_url)
    if origin_info is None:
        return
    origin, _ = origin_info
    key = (origin, proxy_url)
    _IN_FLIGHT.add(key)
    task = asyncio.create_task(_run_probe_task(origin, proxy_url))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def _run_probe_task(origin: str, proxy_url: str | None) -> None:
    key = (origin, proxy_url)
    try:
        gateway = await probe_gateway_type(origin, proxy_url)
        ttl = _HIT_TTL_SECONDS if gateway is not None else _MISS_TTL_SECONDS
        _CACHE[key] = _CacheEntry(gateway=gateway, expires_at=monotonic() + ttl)
    except Exception:
        logger.debug("Gateway probe failed for %s", origin, exc_info=True)
        _CACHE[key] = _CacheEntry(
            gateway=None, expires_at=monotonic() + _MISS_TTL_SECONDS
        )
    finally:
        _IN_FLIGHT.discard(key)


async def _read_bounded_body(response: httpx.Response) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        chunks.append(chunk)
        total += len(chunk)
        if total >= _MAX_PROBE_BODY_BYTES:
            break
    return b"".join(chunks)[:_MAX_PROBE_BODY_BYTES]


def _parse_probe_payload(content: bytes) -> object:
    if not content:
        return None
    text = content.decode("utf-8", errors="ignore").strip()
    if not text:
        return None
    if text[0] in {"{", "["}:
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


async def probe_gateway_type(base_url: str, proxy_url: str | None) -> str | None:
    """Send unauthenticated, same-origin probes to identify common relay gateways."""
    origin_info = _extract_origin(base_url)
    if origin_info is None:
        return None
    origin, host = origin_info
    if is_known_direct_provider_host(host) or is_known_gateway_host(host):
        return None
    client = resolve_http_client(proxy_url)
    headers = {
        "user-agent": default_lens_user_agent(),
        "accept": "application/json, text/plain",
    }

    for path in _PROBE_PATHS:
        target_url = f"{origin}{path}"
        try:
            request = client.build_request(
                "GET",
                target_url,
                headers=headers,
                timeout=_PROBE_TIMEOUT_SECONDS,
            )
            response = await client.send(
                request,
                stream=True,
                follow_redirects=False,
            )
        except httpx.HTTPError:
            continue
        try:
            content = (
                await _read_bounded_body(response)
                if 200 <= response.status_code < 300
                else b""
            )
            detected = detect_gateway_from_probe(
                path,
                response.status_code,
                response.headers,
                _parse_probe_payload(content),
            )
            if detected is not None:
                return detected
        finally:
            await response.aclose()
    return None
