from __future__ import annotations

import asyncio
import json
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from typing import Any

import httpx
import lens_backend.service.proxy.proxy_upstream as proxy_upstream
import pytest
from conftest import gateway_headers, json_response, valid_site_payload
from fastapi.testclient import TestClient
from lens_backend.service.proxy import proxy_flow
from lens_backend.service.streaming.capture import parse_sse_payloads
from lens_backend.service.streaming.restore import distill_stream_response_content
from lens_backend.upstream_request import UpstreamRequest
from lens_gateway.models.protocols import ProtocolKind
from lens_gateway.router import cooldown, gateway, routing
from lens_gateway.router import health as health_router
from lens_gateway.router.cooldown import parse_cooldown_seconds


@pytest.mark.parametrize(
    "value",
    [
        float("inf"),
        float("-inf"),
        float("nan"),
        10**400,
        "inf",
        "-inf",
        "nan",
        "1e309",
    ],
)
def test_cooldown_parser_rejects_nonfinite_values(value: object) -> None:
    assert parse_cooldown_seconds(value) is None


def test_anthropic_stream_restores_content_in_index_order() -> None:
    events = [
        {
            "type": "message_start",
            "message": {
                "id": "msg-1",
                "type": "message",
                "role": "assistant",
                "model": "test-model",
                "content": [],
            },
        },
        {
            "type": "content_block_start",
            "index": 2,
            "content_block": {"type": "text", "text": "world"},
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": "hello"},
        },
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {"type": "text_delta", "text": "!"},
        },
    ]
    raw_content = "".join(f"data: {json.dumps(event)}\n\n" for event in events)

    distilled_content = distill_stream_response_content(
        ProtocolKind.ANTHROPIC, raw_content
    )

    assert distilled_content is not None
    restored = json.loads(distilled_content)
    assert restored["content"] == [
        {"type": "text", "text": "hello"},
        {"type": "text", "text": "world!"},
    ]


def test_sse_parser_rejects_integers_beyond_python_digit_limit() -> None:
    errors: list[str] = []
    raw_content = f'data: {{"index": {"9" * 5000}}}\n\n'

    assert parse_sse_payloads(raw_content, errors=errors) == []
    assert errors == ["invalid SSE JSON value"]


@pytest.mark.parametrize("protocol", ["openai_chat", "openai_responses", "anthropic"])
def test_proxy_preserves_client_identity_and_uses_upstream_credentials(
    client,
    admin_headers,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
    protocol,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    identity_headers = {
        "accept": "application/json, text/event-stream",
        "x-client-request-id": "client-request",
    }
    if protocol == "anthropic":
        identity_headers.update(
            {
                "user-agent": "claude-cli/2.1.90 (external, cli)",
                "anthropic-version": "2023-06-01",
                "anthropic-beta": "claude-code-20250219",
                "x-app": "cli",
                "x-stainless-lang": "js",
                "x-stainless-helper-method": "stream",
                "x-claude-code-session-id": "claude-session",
            }
        )
        path = "/v1/messages"
        body = {
            "messages": [{"role": "user", "content": "hello"}],
            "system": [
                {
                    "type": "text",
                    "text": "You are Claude Code, Anthropic's official CLI for Claude.",
                }
            ],
            "metadata": {
                "user_id": '{"device_id":"device","account_uuid":"","session_id":"session"}'
            },
            "max_tokens": 64,
        }
        payload = {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": "hello"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    else:
        identity_headers.update(
            {
                "user-agent": "codex_cli_rs/0.159.0",
                "originator": "codex_cli_rs",
                "version": "0.159.0",
                "openai-beta": "responses=experimental",
                "session_id": "codex-session",
                "conversation_id": "codex-conversation",
                "x-codex-window-id": "codex-window",
                "x-codex-turn-state": "codex-turn",
                "x-openai-responses-lite": "true",
            }
        )
        if protocol == "openai_responses":
            path = "/v1/responses"
            body = {
                "input": "hello",
                "store": False,
                "client_metadata": {"x-codex-window-id": "codex-window"},
            }
            payload = {
                "id": "resp_test",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "hello"}],
                    }
                ],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        else:
            path = "/v1/chat/completions"
            body = {"messages": [{"role": "user", "content": "hello"}]}
            payload = {
                "choices": [{"message": {"role": "assistant", "content": "hello"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }

    site = valid_site_payload(protocols=[protocol], model_name="native-model")
    site["headers"] = [
        {"name": "Accept-Language", "action": "override", "value": "zh-CN"}
    ]
    create_site(site)
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": f"pc-1_{protocol}",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            }
        ],
    )
    sent = []

    async def send(_client, upstream, *, stream, body_bytes):
        headers = httpx.Headers(upstream.headers)
        assert all(
            headers.get(name) == value for name, value in identity_headers.items()
        )
        assert headers["accept-language"] == "zh-CN"
        assert headers["content-type"] == "application/json"
        assert (
            not {
                "cookie",
                "host",
                "connection",
                "x-unrelated",
                "x-goog-api-key",
                "x-codex-hop",
                "x-claude-code-hop",
            }
            & headers.keys()
        )
        if protocol == "anthropic":
            assert headers["x-api-key"] == "upstream-secret"
            assert "authorization" not in headers
        else:
            assert headers["authorization"] == "Bearer upstream-secret"
            assert "x-api-key" not in headers
        sent.append(json.loads(body_bytes))
        return httpx.Response(
            200,
            json=payload,
            headers={
                "request-id": "upstream-request",
                "x-codex-turn-state": "next-turn",
            },
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        path,
        headers={
            **gateway_headers(create_gateway_key()),
            **identity_headers,
            "accept-language": "en-US",
            "x-api-key": "client-secret",
            "x-goog-api-key": "client-secret",
            "cookie": "session=private",
            "x-unrelated": "private",
            "connection": "x-codex-hop, x-claude-code-hop",
            "x-codex-hop": "private",
            "x-claude-code-hop": "private",
        },
        json={"model": "public-model", **body},
    )

    assert response.status_code == 200, response.text
    assert sent == [{"model": "native-model", **body}]
    assert response.headers["request-id"] == "upstream-request"
    assert response.headers["x-codex-turn-state"] == "next-turn"


@pytest.mark.parametrize(
    ("failure", "status"), [("interrupted", 502), ("timeout", 504)]
)
def test_failed_stream_closes_upstream_and_finalizes_logs(
    client,
    admin_headers,
    monkeypatch,
    create_site_group_and_key,
    failure,
    status,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, _, key = create_site_group_and_key()
    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "stream_idle_timeout_seconds", "value": "0.1"}]},
    )
    assert settings.status_code == 200, settings.text

    class BrokenStream(httpx.AsyncByteStream):
        is_closed = False

        async def __aiter__(self):
            yield b'data: {"choices":[{"index":0,"delta":{"content":"hello"}}]}\n\n'
            if failure == "timeout":
                await asyncio.Event().wait()
            raise httpx.ReadError("upstream connection interrupted")

        async def aclose(self):
            self.is_closed = True

    upstream_stream = BrokenStream()

    async def send(_client, upstream, *, stream, body_bytes):
        return httpx.Response(
            200,
            stream=upstream_stream,
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "stream": True,
            "messages": [{"role": "user", "content": "hello"}],
        },
    )
    assert response.status_code == 200, response.text
    assert '"error"' in response.text
    assert upstream_stream.is_closed
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    log = client.get(
        f"/api/admin/request-logs/{logs[0]['id']}", headers=admin_headers
    ).json()
    assert log["lifecycle_status"] == "failed"
    assert log["status_code"] == status
    assert log["attempts"][-1]["success"] is False


@pytest.mark.parametrize(
    ("content_type", "client_protocol", "compressed"),
    [
        ("text/event-stream", "openai_chat", False),
        ("application/json", "openai_chat", False),
        ("text/html", "openai_chat", False),
        (None, "openai_chat", False),
        ("application/json", "openai_responses", True),
    ],
)
def test_stream_with_wrong_content_type_delivers_output_within_first_token_budget(
    client,
    admin_headers,
    monkeypatch,
    create_site_group_and_key,
    content_type,
    client_protocol,
    compressed,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, _, key = create_site_group_and_key()
    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "items": [
                {"key": "first_token_timeout_seconds", "value": "1"},
                {"key": "stream_idle_timeout_seconds", "value": "5"},
            ]
        },
    )
    assert settings.status_code == 200, settings.text

    class SlowStream(httpx.AsyncByteStream):
        is_closed = False

        async def __aiter__(self):
            compressor = zlib.compressobj(wbits=31) if compressed else None
            chunks = [
                b": ping\n\n" if compressed else b"da",
                (b"data: " if compressed else b"ta: ")
                + b'{"choices":[{"index":0,"delta":{"content":"hello"}}]}\n\n',
                b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n',
                b"data: [DONE]\n\n",
            ]
            for index, chunk in enumerate(chunks):
                if index == 2:
                    await asyncio.sleep(1.2)
                yield (
                    compressor.compress(chunk) + compressor.flush(zlib.Z_SYNC_FLUSH)
                    if compressor
                    else chunk
                )
            if compressor:
                yield compressor.flush()

        async def aclose(self):
            self.is_closed = True

    upstream_stream = SlowStream()

    async def send(_client, upstream, *, stream, body_bytes):
        headers = {"content-type": content_type} if content_type else {}
        if compressed:
            headers["content-encoding"] = "gzip"
        return httpx.Response(
            200,
            stream=upstream_stream,
            headers=headers,
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    is_responses = client_protocol == "openai_responses"
    response = client.post(
        "/v1/responses" if is_responses else "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "stream": True,
            **(
                {"input": "hello"}
                if is_responses
                else {"messages": [{"role": "user", "content": "hello"}]}
            ),
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "hello" in response.text
    assert ("response.completed" if is_responses else "data: [DONE]") in response.text
    assert '"error"' not in response.text
    assert upstream_stream.is_closed
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    assert logs[0]["success"] is True


def test_upstream_error_body_respects_first_token_budget(
    client, admin_headers, monkeypatch, create_site_group_and_key
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, _, key = create_site_group_and_key()
    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "first_token_timeout_seconds", "value": "1"}]},
    )
    assert settings.status_code == 200, settings.text

    class SlowErrorStream(httpx.AsyncByteStream):
        is_closed = False
        body_finished = False

        async def __aiter__(self):
            yield b"<html><title>504 Gateway Timeout</title>"
            await asyncio.sleep(1.2)
            self.body_finished = True
            yield b"</html>"

        async def aclose(self):
            self.is_closed = True

    upstream_stream = SlowErrorStream()

    async def send(_client, upstream, *, stream, body_bytes):
        return httpx.Response(
            504,
            stream=upstream_stream,
            headers={"content-type": "text/html"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "stream": True,
            "messages": [{"role": "user", "content": "hello"}],
        },
    )
    assert response.status_code == 504, response.text
    assert upstream_stream.is_closed
    assert upstream_stream.body_finished is False
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    assert logs[0]["lifecycle_status"] == "failed"
    log = client.get(
        f"/api/admin/request-logs/{logs[0]['id']}", headers=admin_headers
    ).json()
    attempt = log["attempts"][-1]
    assert attempt["status_code"] == 504
    assert "GatewayTimeoutError" in attempt["error_message"]


@pytest.mark.parametrize(
    ("upstream_status_code", "gateway_status_code"),
    [(429, 429), (503, 503), (500, 502)],
)
def test_nonfinite_retry_after_preserves_gateway_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    create_site_group_and_key: Callable[
        [], tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
    ],
    upstream_status_code: int,
    gateway_status_code: int,
) -> None:
    _, _, gateway_key = create_site_group_and_key()

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        return httpx.Response(
            upstream_status_code,
            headers={"Retry-After": "inf"},
            json={"error": {"message": "upstream unavailable"}},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(
        "lens_backend.service.proxy.proxy_upstream._send_upstream", send
    )
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(gateway_key),
        json={"model": "gpt-4o", "messages": [{"role": "user", "content": "hello"}]},
    )
    assert response.status_code == gateway_status_code, response.text
    assert "upstream unavailable" in response.json()["error"]["message"]
    assert "retry-after" not in response.headers


def test_proxy_log_failure_preserves_unexpected_proxy_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    create_site_group_and_key: Callable[
        [], tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
    ],
) -> None:
    from sqlalchemy.exc import OperationalError

    _, _, key = create_site_group_and_key()

    async def fail_route(_context, fallback_group_id=None):
        raise RuntimeError("upstream preparation failed")

    async def fail_log(self, **_kwargs):
        raise OperationalError(
            "update request log", {}, RuntimeError("database is locked")
        )

    monkeypatch.setattr(proxy_flow, "_resolve_proxy_route", fail_route)
    monkeypatch.setattr(
        "lens_backend.service.request_logger.RequestLogger.record_failure", fail_log
    )

    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={"model": "gpt-4o", "messages": [{"role": "user", "content": "hi"}]},
    )

    assert response.status_code == 500
    assert response.json()["error"]["message"] == "Internal server error"


def test_upstream_retry_after_and_single_recovery_probe(
    client, admin_headers, monkeypatch, create_site_group_and_key
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, _, key = create_site_group_and_key()
    clock = 1_000.0
    for module in (cooldown, gateway, health_router, routing):
        monkeypatch.setattr(module, "monotonic", lambda: clock)
    probe_started = Event()
    release_probe = Event()
    calls = 0

    async def send(_client, upstream, *, stream, body_bytes):
        nonlocal calls
        calls += 1
        request = httpx.Request("POST", upstream.url)
        if calls == 1:
            return httpx.Response(
                503,
                headers={"Retry-After": "1"},
                json={"error": {"message": "upstream maintenance"}},
                request=request,
            )
        if calls == 2:
            probe_started.set()
            assert await asyncio.to_thread(release_probe.wait, 10)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
            request=request,
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    headers = gateway_headers(key)
    body = {"model": "gpt-4o", "messages": [{"role": "user", "content": "hello"}]}
    first = client.post("/v1/chat/completions", headers=headers, json=body)
    assert first.status_code == 503, first.text
    routes = client.get("/api/admin/routes", headers=admin_headers).json()
    assert routes["health"][0]["last_cooldown_seconds"] == 1
    waiting = client.post("/v1/chat/completions", headers=headers, json=body)
    assert waiting.status_code == 503, waiting.text
    assert int(waiting.headers["Retry-After"]) > 0
    assert calls == 1

    clock += 1.05
    with ThreadPoolExecutor(max_workers=1) as executor:
        probe = executor.submit(
            client.post, "/v1/chat/completions", headers=headers, json=body
        )
        try:
            assert probe_started.wait(5)
            concurrent = client.post("/v1/chat/completions", headers=headers, json=body)
            assert concurrent.status_code == 503, concurrent.text
            assert int(concurrent.headers["Retry-After"]) > 0
            health = client.get("/api/admin/routes", headers=admin_headers).json()[
                "health"
            ][0]
            assert health["available"] is False
            assert calls == 2
        finally:
            release_probe.set()
        assert probe.result(timeout=5).status_code == 200
    recovered = client.post("/v1/chat/completions", headers=headers, json=body)
    assert recovered.status_code == 200, recovered.text
    assert calls == 3


def test_cooldown_retry_uses_the_new_upstream_wait(
    client, admin_headers, monkeypatch, create_site_group_and_key
) -> None:
    _, _, key = create_site_group_and_key()
    clock = 1_000.0
    for module in (cooldown, gateway, health_router, routing):
        monkeypatch.setattr(module, "monotonic", lambda: clock)
    calls = 0
    waits: list[float] = []

    async def advance_clock(seconds: float) -> None:
        nonlocal clock
        waits.append(seconds)
        clock += seconds

    async def send(_client, upstream, *, stream, body_bytes):
        nonlocal calls
        calls += 1
        return httpx.Response(
            503,
            headers={"Retry-After": "1" if calls == 1 else "60"},
            json={"error": {"message": "upstream maintenance"}},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    monkeypatch.setattr(
        proxy_flow,
        "asyncio",
        SimpleNamespace(gather=asyncio.gather, sleep=advance_clock),
    )
    body = {"model": "gpt-4o", "messages": [{"role": "user", "content": "hello"}]}
    first = client.post("/v1/chat/completions", headers=gateway_headers(key), json=body)
    assert first.status_code == 503, first.text
    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "failover_cooled_wait_seconds", "value": "1"}]},
    )
    assert settings.status_code == 200, settings.text

    retry = client.post("/v1/chat/completions", headers=gateway_headers(key), json=body)

    assert retry.status_code == 503, retry.text
    assert calls == 2
    assert waits == [1.0]
    assert retry.headers["Retry-After"] == "60"


def test_chat_stream_accepts_empty_tool_deltas(
    client, admin_headers, monkeypatch, create_site_group_and_key
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, _, key = create_site_group_and_key()
    chunks = [
        {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0}]}}]},
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_empty_delta",
                                "type": "function",
                                "function": {"name": "lookup", "arguments": "{}"},
                            }
                        ]
                    },
                }
            ]
        },
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
    ]
    content = (
        "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
        + "data: [DONE]\n\n"
    )

    async def send(_client, upstream, *, stream, body_bytes):
        return httpx.Response(
            200,
            content=content,
            headers={"Content-Type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "stream": True,
            "messages": [{"role": "user", "content": "hello"}],
        },
    )
    assert response.status_code == 200, response.text
    assert '"name": "lookup"' in response.text
    assert "[DONE]" in response.text
    assert '"error"' not in response.text
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    assert logs[0]["success"] is True
    assert logs[0]["lifecycle_status"] == "succeeded"


def test_upstream_header_change_clears_cooldown(
    client, admin_headers, monkeypatch, create_site_group_and_key
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, _, key = create_site_group_and_key()
    calls = []

    async def send(_client, upstream, *, stream, body_bytes):
        calls.append(upstream.headers)
        request = httpx.Request("POST", upstream.url)
        if len(calls) == 1:
            return httpx.Response(
                503,
                headers={"Retry-After": "60"},
                json={"error": {"message": "upstream maintenance"}},
                request=request,
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
            request=request,
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    headers = gateway_headers(key)
    body = {"model": "gpt-4o", "messages": [{"role": "user", "content": "hello"}]}
    assert (
        client.post("/v1/chat/completions", headers=headers, json=body).status_code
        == 503
    )
    assert (
        client.post("/v1/chat/completions", headers=headers, json=body).status_code
        == 503
    )
    assert len(calls) == 1

    saved = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "items": [
                {
                    "key": "upstream_headers_config",
                    "value": json.dumps(
                        {
                            "rules": [
                                {
                                    "name": "x-route",
                                    "action": "override",
                                    "value": "repaired",
                                }
                            ]
                        }
                    ),
                }
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    recovered = client.post("/v1/chat/completions", headers=headers, json=body)
    assert recovered.status_code == 200, recovered.text
    assert len(calls) == 2
    assert calls[-1]["x-route"] == "repaired"


def test_context_window_routing_keeps_executable_endpoints(
    client, monkeypatch, create_site, create_model_group, create_gateway_key
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    members = []
    for suffix, protocol, size in [
        ("small", "openai_chat", 1000),
        ("large", "anthropic", 100000),
    ]:
        site = valid_site_payload(
            name=suffix,
            base_id=f"base-{suffix}",
            credential_id=f"cred-{suffix}",
            protocol_config_id=f"pc-{suffix}",
            protocols=[protocol],
        )
        site["base_urls"][0]["kind"] = "default" if suffix == "small" else "anthropic"
        site["protocols"][0]["models"][0]["context_window"] = size
        create_site(site)
        members.append(
            {
                "channel_id": f"pc-{suffix}_{protocol}",
                "credential_id": f"cred-{suffix}",
                "model_name": "gpt-4o",
                "enabled": True,
            }
        )
    create_model_group(name="context-group", items=members)
    sent = []

    async def send(_client, upstream, *, stream, body_bytes):
        sent.append(upstream.url)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(create_gateway_key()),
        json={
            "model": "context-group",
            "messages": [{"role": "user", "content": "long prompt " * 2000}],
        },
    )
    assert response.status_code == 200, response.text
    assert sent == ["https://upstream.example/v1/chat/completions"]


@pytest.mark.parametrize(("status_code", "stream"), [(400, False), (504, True)])
def test_upstream_error_uses_fallback(
    client,
    admin_headers,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
    status_code,
    stream,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    members = []
    for suffix in ("first", "second"):
        create_site(
            valid_site_payload(
                name=suffix,
                base_id=f"base-{suffix}",
                credential_id=f"cred-{suffix}",
                protocol_config_id=f"pc-{suffix}",
            )
        )
        members.append(
            {
                "channel_id": f"pc-{suffix}_openai_chat",
                "credential_id": f"cred-{suffix}",
                "model_name": "gpt-4o",
                "enabled": True,
            }
        )
    create_model_group(name="context-group", items=members)
    calls = 0

    async def send(_client, upstream, *, stream, body_bytes):
        nonlocal calls
        calls += 1
        request = httpx.Request("POST", upstream.url)
        if calls == 1:
            return httpx.Response(
                status_code,
                content=(
                    json.dumps({"error": {"message": "上下文超过最大长度"}})
                    if status_code == 400
                    else "<html><title>504 Gateway Timeout</title></html>"
                ),
                headers={
                    "Content-Type": "application/json"
                    if status_code == 400
                    else "text/html"
                },
                request=request,
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
            request=request,
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(create_gateway_key()),
        json={
            "model": "context-group",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": stream,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["choices"][0]["message"]["content"] == "ok"
    assert calls == 2
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    log = client.get(
        f"/api/admin/request-logs/{logs[0]['id']}", headers=admin_headers
    ).json()
    assert log["success"] is True
    assert [attempt["status_code"] for attempt in log["attempts"]] == [status_code, 200]


@pytest.mark.parametrize(
    ("request_part", "expected_status"),
    [
        pytest.param(
            {
                "inlineData": {
                    "mimeType": "image/png",
                    "data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j0XkAAAAASUVORK5CYII=",
                }
            },
            200,
            id="inline-data",
        ),
        pytest.param(
            {
                "inline_data": {
                    "mime_type": "image/png",
                    "data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j0XkAAAAASUVORK5CYII=",
                }
            },
            200,
            id="inline-data-protojson",
        ),
        pytest.param(
            {
                "fileData": {
                    "mimeType": "image/png",
                    "fileUri": "https://files.example.test/image.png",
                }
            },
            200,
            id="file-data",
        ),
        pytest.param(
            {
                "file_data": {
                    "mime_type": "image/png",
                    "file_uri": "https://files.example.test/image.png",
                }
            },
            200,
            id="file-data-protojson",
        ),
        pytest.param(
            {
                "functionResponse": {
                    "name": "inspect",
                    "response": {"result": "file returned"},
                    "parts": [
                        {
                            "fileData": {
                                "mimeType": "application/pdf",
                                "fileUri": "https://files.example.test/report.pdf",
                            }
                        }
                    ],
                }
            },
            200,
            id="tool-result-media",
        ),
        pytest.param(
            {
                "function_response": {
                    "name": "inspect",
                    "response": {"result": "file returned"},
                    "parts": [
                        {
                            "file_data": {
                                "mime_type": "application/pdf",
                                "file_uri": "https://files.example.test/report.pdf",
                            }
                        }
                    ],
                }
            },
            200,
            id="tool-result-media-protojson",
        ),
        pytest.param({"text": "Inspect this"}, 502, id="tool-schema-properties"),
    ],
)
def test_gemini_fallback_group_requires_media(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    request_part: dict[str, Any],
    expected_status: int,
) -> None:
    groups = {}
    for model_name in ("gemini-primary", "gemini-fallback"):
        create_site(
            valid_site_payload(
                name=model_name,
                base_id=f"base-{model_name}",
                credential_id=f"key-{model_name}",
                protocol_config_id=f"pc-{model_name}",
                protocols=[ProtocolKind.GEMINI.value],
                model_name=model_name,
            )
        )
        groups[model_name] = create_model_group(
            name=model_name,
            items=[
                {
                    "channel_id": f"pc-{model_name}_gemini",
                    "credential_id": f"key-{model_name}",
                    "model_name": model_name,
                    "enabled": True,
                }
            ],
        )["id"]
    updated = client.put(
        f"/api/admin/model-groups/{groups['gemini-primary']}",
        headers=admin_headers,
        json={"fallback_group_ids": [groups["gemini-fallback"]]},
    )
    assert updated.status_code == 200, updated.text

    sent_paths: list[str] = []
    request_body = {
        "contents": [{"role": "user", "parts": [request_part]}],
        "tools": [
            {
                "functionDeclarations": [
                    {
                        "name": "inspect",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "inlineData": {"type": "STRING"},
                                "fileData": {"type": "STRING"},
                                "image": {"type": "STRING"},
                            },
                        },
                    }
                ]
            }
        ],
    }

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        request = httpx.Request("POST", upstream.url)
        sent_paths.append(request.url.path)
        assert json.loads(body_bytes)["contents"] == request_body["contents"]
        if request.url.path.endswith("/gemini-primary:generateContent"):
            return httpx.Response(
                500, json={"error": {"message": "primary failed"}}, request=request
            )
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}]},
            request=request,
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1beta/models/gemini-primary:generateContent",
        headers=gateway_headers(create_gateway_key()),
        json=request_body,
    )

    assert response.status_code == expected_status, response.text
    expected_paths = ["/v1beta/models/gemini-primary:generateContent"]
    if expected_status == 200:
        assert response.json()["candidates"][0]["content"]["parts"] == [{"text": "ok"}]
        expected_paths.append("/v1beta/models/gemini-fallback:generateContent")
    assert sent_paths == expected_paths


def test_proxy_routes_accept_supported_request_shapes(
    client,
    monkeypatch,
    create_gateway_key,
) -> None:
    key = create_gateway_key()
    calls: list[dict[str, Any]] = []

    async def fake_proxy(
        protocol: ProtocolKind,
        body: dict[str, Any],
        gateway_key: Any,
        user_agent: str | None,
        forwarded_headers: dict[str, str] | None = None,
        *,
        path_suffix: str = "",
        multipart_files: list[Any] | None = None,
    ):
        calls.append(
            {
                "protocol": protocol.value,
                "body": body,
                "gateway_key_id": gateway_key.id,
                "user_agent": user_agent,
                "path_suffix": path_suffix,
                "multipart_files": multipart_files or [],
            }
        )
        return json_response({"ok": True, "protocol": protocol.value})

    import lens_backend.service.proxy_routes as proxy_routes

    monkeypatch.setattr(proxy_routes, "proxy_protocol", fake_proxy)
    headers = {**gateway_headers(key), "User-Agent": "lens-tests"}
    cases = [
        ("/v1/chat/completions", {"model": "gpt-4o"}, "openai_chat"),
        ("/v1/responses", {"model": "gpt-4o", "input": "hello"}, "openai_responses"),
        ("/v1/embeddings", {"model": "text-embedding-3-small"}, "openai_embedding"),
        (
            "/v1/images/generations",
            {"model": "gpt-image-1", "prompt": "test"},
            "openai_image",
        ),
        ("/v1/rerank", {"model": "reranker"}, "rerank"),
        ("/v1/messages", {"model": "claude-3", "messages": []}, "anthropic"),
        (
            "/v1beta/models/gemini-2.5-flash:generateContent",
            {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]},
            "gemini",
        ),
    ]

    for path, body, expected_protocol in cases:
        response = client.post(path, headers=headers, json=body)

        assert response.status_code == 200, response.text
        assert response.json()["protocol"] == expected_protocol
        expected_body = (
            {**body, "model": "gemini-2.5-flash", "stream": False}
            if expected_protocol == "gemini"
            else body
        )
        assert calls[-1]["body"] == expected_body
        assert calls[-1]["gateway_key_id"] == key["id"]
        assert calls[-1]["user_agent"] == "lens-tests"


def test_gemini_stream_logs_output_across_incomplete_frames(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
) -> None:
    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "relay_log_body_enabled", "value": "true"}]},
    )
    assert settings.status_code == 200, settings.text
    model_name = "gemini-2.5-flash"
    create_site(valid_site_payload(protocols=["gemini"], model_name=model_name))
    create_model_group(
        name="public-gemini",
        items=[
            {
                "channel_id": "pc-1_gemini",
                "credential_id": "cred-1",
                "model_name": model_name,
                "enabled": True,
            }
        ],
    )
    events = [
        {
            "candidates": [{"content": {"parts": [{"text": "hello"}]}}],
            "usageMetadata": {"promptTokenCount": 11},
        },
        {"candidates": None, "usageMetadata": None},
        {"candidates": [{"content": {"parts": None}}]},
        {
            "candidates": [
                {"content": {"parts": [{"text": " world"}]}, "finishReason": "STOP"}
            ]
        },
    ]

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes | None,
    ) -> httpx.Response:
        return httpx.Response(
            200,
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1beta/models/public-gemini:streamGenerateContent?alt=sse",
        headers=gateway_headers(create_gateway_key()),
        json={"contents": [{"role": "user", "parts": [{"text": "hello"}]}]},
    )
    assert response.status_code == 200, response.text
    assert " world" in response.text
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    log = client.get(
        f"/api/admin/request-logs/{logs[0]['id']}", headers=admin_headers
    ).json()
    assert log["lifecycle_status"] == "succeeded"
    restored = json.loads(log["response_content"])
    assert restored["candidates"][0]["content"]["parts"] == [
        {"text": "hello"},
        {"text": " world"},
    ]
    assert restored["usageMetadata"] == {"promptTokenCount": 11}


@pytest.mark.parametrize(
    ("protocol", "base_url", "usage", "input_tokens"),
    [
        (
            "openai_embedding",
            "https://upstream.example/v1",
            {"usage": {"prompt_tokens": 12, "total_tokens": 12}},
            12,
        ),
        ("rerank", "https://upstream.example/v1", {"usage": {"total_tokens": 12}}, 12),
        (
            "rerank",
            "https://upstream.example/v2",
            {"meta": {"billed_units": {"input_tokens": 12}}},
            12,
        ),
        (
            "openai_embedding",
            "https://upstream.example/v1",
            {"usage": {"total_tokens": 12}},
            12,
        ),
        (
            "rerank",
            "https://upstream.example/v1",
            {"meta": {"billed_units": {"search_units": 1}}},
            0,
        ),
    ],
    ids=[
        "embedding",
        "embedding-total-usage",
        "jina-rerank",
        "cohere-v2-rerank",
        "cohere-search-units",
    ],
)
def test_native_embedding_and_rerank_forward_payload_and_record_usage(
    client,
    admin_headers,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
    protocol,
    base_url,
    usage,
    input_tokens,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    site = valid_site_payload(protocols=[protocol], model_name="native-model")
    site["base_urls"][0]["url"] = base_url
    create_site(site)
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": f"pc-1_{protocol}",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            }
        ],
    )
    if protocol == "openai_embedding":
        path = "/v1/embeddings"
        body = {
            "input": ["hello", "world"],
            "encoding_format": "base64",
            "dimensions": 2,
        }
        payload = {
            "object": "list",
            "model": "native-model",
            "data": [{"object": "embedding", "index": 0, "embedding": "AACAPwAAAEA="}],
            **usage,
        }
    else:
        path = "/v1/rerank"
        body = {"query": "hello", "documents": ["world", "hello"], "top_n": 1}
        payload = {"results": [{"index": 1, "relevance_score": 0.95}], **usage}
    sent = []

    async def send(_client, upstream, *, stream, body_bytes):
        assert stream is False
        assert upstream.url == f"{base_url}/{path.rsplit('/', 1)[-1]}"
        assert upstream.headers["authorization"] == "Bearer upstream-secret"
        sent.append(json.loads(body_bytes))
        return httpx.Response(
            200, json=payload, request=httpx.Request("POST", upstream.url)
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    response = client.post(
        path,
        headers=gateway_headers(key),
        json={"model": "public-model", "stream": True, **body},
    )

    assert response.status_code == 200, response.text
    assert response.json() == payload
    assert sent == [{"model": "native-model", **body}]
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    assert logs[0]["success"] is True
    assert (
        logs[0]["input_tokens"],
        logs[0]["output_tokens"],
        logs[0]["total_tokens"],
    ) == (input_tokens, 0, input_tokens)


def test_native_jev_systemone_forwards_json_and_records_usage(
    client,
    admin_headers,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "relay_log_body_enabled", "value": "true"}]},
    )
    assert settings.status_code == 200, settings.text
    create_site(valid_site_payload(protocols=["jev"], model_name="jev-latest"))
    create_model_group(
        name="jev-group",
        items=[
            {
                "channel_id": "pc-1_jev",
                "credential_id": "cred-1",
                "model_name": "jev-latest",
                "enabled": True,
            }
        ],
    )
    price = client.put(
        "/api/admin/model-prices/jev-group",
        headers=admin_headers,
        json={
            "model_key": "jev-group",
            "input_price_per_million": 0.042,
            "output_price_per_million": 0.0,
        },
    )
    assert price.status_code == 200, price.text
    payload = {
        "model": "jev-1.16.0",
        "answers": {
            "billing": {"type": "noul", "noul": 0.98},
            "team": {
                "type": "choice",
                "choice": "billing",
                "confidence": 0.9,
                "probabilities": {"billing": 0.9, "technical": 0.1},
            },
        },
        "usage": {"input_tokens": 1200, "output_tokens": 300},
    }
    sent: list[dict[str, Any]] = []

    async def send(_client, upstream, *, stream, body_bytes):
        assert stream is False
        assert upstream.url == "https://upstream.example/v1/systemone"
        assert upstream.headers["authorization"] == "Bearer upstream-secret"
        assert upstream.headers["typesafe-danger-zone-images"] == "true"
        assert upstream.headers["typesafe-danger-zone-long-context"] == "true"
        assert "x-other-header" not in upstream.headers
        sent.append(json.loads(body_bytes))
        return httpx.Response(
            200, json=payload, request=httpx.Request("POST", upstream.url)
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    body = {
        "model": "jev-group",
        "state": {"ticket": "I was charged twice."},
        "questions": {
            "billing": {
                "type": "noul",
                "instructions": "Is this about billing?",
            }
        },
        "assets": {
            "photo": {
                "type": "image",
                "format": "png",
                "data_base64": "A" * 400,
            }
        },
    }
    response = client.post(
        "/v1/systemone",
        headers={
            **gateway_headers(key),
            "TypeSafe-Danger-Zone-Images": "true",
            "TypeSafe-Danger-Zone-Long-Context": "true",
            "X-Other-Header": "skip",
        },
        json=body,
    )

    assert response.status_code == 200, response.text
    assert response.json() == payload
    assert sent == [{**body, "model": "jev-latest"}]
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    assert logs[0]["protocol"] == "jev"
    assert logs[0]["success"] is True
    assert logs[0]["upstream_model_name"] == "jev-1.16.0"
    assert (
        logs[0]["input_tokens"],
        logs[0]["output_tokens"],
        logs[0]["total_tokens"],
    ) == (1200, 300, 1500)
    expected_cost = 1200 / 1_000_000 * 0.042
    assert logs[0]["input_cost_usd"] == pytest.approx(expected_cost, abs=1e-9)
    assert logs[0]["output_cost_usd"] == 0.0
    assert logs[0]["total_cost_usd"] == pytest.approx(expected_cost, abs=1e-9)
    detail = client.get(
        f"/api/admin/request-logs/{logs[0]['id']}", headers=admin_headers
    ).json()
    assert detail["request_content"] is not None
    assert "A" * 400 not in detail["request_content"]
    assert "<base64 omitted" in detail["request_content"]


def test_native_jev_systemone_forwards_multipart_and_hides_image_bytes(
    client,
    admin_headers,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
) -> None:
    from email.parser import BytesParser
    from email.policy import default

    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "relay_log_body_enabled", "value": "true"}]},
    )
    assert settings.status_code == 200, settings.text
    create_site(valid_site_payload(protocols=["jev"], model_name="jev-latest"))
    create_model_group(
        name="jev-group",
        items=[
            {
                "channel_id": "pc-1_jev",
                "credential_id": "cred-1",
                "model_name": "jev-latest",
                "enabled": True,
            }
        ],
    )
    image_bytes = b"\x89PNG\r\n\x1a\nfake-image"
    body = {
        "model": "jev-group",
        "state": "Look at the image.",
        "questions": {
            "where": {
                "type": "box",
                "instructions": "Locate the red rectangle.",
            }
        },
        "assets": {"photo": {"type": "image", "format": "png", "part": "photo"}},
    }
    payload = {
        "model": "jev-1.16.0",
        "answers": {
            "where": {
                "type": "box",
                "box": {"top": 0.1, "bottom": 0.2, "left": 0.3, "right": 0.4},
                "confidence": None,
            }
        },
        "usage": {"input_tokens": 285, "output_tokens": 20},
    }

    async def send(_client, upstream, *, stream, body_bytes):
        assert stream is False
        assert upstream.url == "https://upstream.example/v1/systemone"
        assert upstream.headers["authorization"] == "Bearer upstream-secret"
        assert upstream.headers["typesafe-danger-zone-images"] == "true"
        message = BytesParser(policy=default).parsebytes(
            f"Content-Type: {upstream.headers['content-type']}\r\n\r\n".encode()
            + body_bytes
        )
        parts = list(message.iter_parts())
        assert len(parts) == 2
        request_part = parts[0]
        assert request_part.get_param("name", header="content-disposition") == "request"
        assert request_part.get_content_type() == "application/json"
        assert json.loads(request_part.get_content()) == {
            **body,
            "model": "jev-latest",
        }
        image_part = parts[1]
        assert image_part.get_param("name", header="content-disposition") == "photo"
        assert image_part.get_filename() == "pixel.png"
        assert image_part.get_content_type() == "image/png"
        assert image_part.get_payload(decode=True) == image_bytes
        return httpx.Response(
            200, json=payload, request=httpx.Request("POST", upstream.url)
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    response = client.post(
        "/v1/systemone",
        headers={
            **gateway_headers(key),
            "TypeSafe-Danger-Zone-Images": "true",
        },
        files=[
            ("request", (None, json.dumps(body).encode(), "application/json")),
            ("photo", ("pixel.png", image_bytes, "image/png")),
        ],
    )

    assert response.status_code == 200, response.text
    assert response.json() == payload
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    detail = client.get(
        f"/api/admin/request-logs/{logs[0]['id']}", headers=admin_headers
    ).json()
    assert detail["request_content"] is not None
    assert "fake-image" not in detail["request_content"]
    assert "pixel.png" not in detail["request_content"]


def test_native_jev_systemone_forwards_only_true_danger_zone_headers(
    client,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    create_site(valid_site_payload(protocols=["jev"], model_name="jev-latest"))
    create_model_group(
        name="jev-group",
        items=[
            {
                "channel_id": "pc-1_jev",
                "credential_id": "cred-1",
                "model_name": "jev-latest",
                "enabled": True,
            }
        ],
    )
    received_headers: dict[str, str] = {}

    async def send(_client, upstream, *, stream, body_bytes):
        assert stream is False
        received_headers.update(upstream.headers)
        return httpx.Response(
            200,
            json={
                "model": "jev-1.16.0",
                "answers": {"answer": {"type": "noul", "noul": 0.5}},
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/systemone",
        headers={
            **gateway_headers(create_gateway_key()),
            "TypeSafe-Danger-Zone-Images": "false",
            "TypeSafe-Danger-Zone-Long-Context": "TRUE",
            "TypeSafe-Danger-Zone-Other": "true",
        },
        json={
            "model": "jev-group",
            "state": "hello",
            "questions": {"answer": {"type": "noul"}},
        },
    )

    assert response.status_code == 200, response.text
    assert "typesafe-danger-zone-images" not in received_headers
    assert received_headers["typesafe-danger-zone-long-context"] == "true"
    assert "typesafe-danger-zone-other" not in received_headers


def test_native_jev_systemone_rejects_streaming_and_invalid_multipart(
    client,
    admin_headers,
    monkeypatch,
    create_gateway_key,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    async def unexpected_send(*args, **kwargs):
        raise AssertionError("invalid Jev requests must not reach upstream")

    monkeypatch.setattr(proxy_upstream, "_send_upstream", unexpected_send)
    key = create_gateway_key()
    streamed = client.post(
        "/v1/systemone",
        headers=gateway_headers(key),
        json={
            "model": "jev-group",
            "state": "hello",
            "questions": {"answer": {"type": "noul"}},
            "stream": True,
        },
    )
    assert streamed.status_code == 400
    assert "streaming" in streamed.json()["error"]["message"]

    missing_request = client.post(
        "/v1/systemone",
        headers=gateway_headers(key),
        files=[("photo", ("pixel.png", b"PNG", "image/png"))],
    )
    assert missing_request.status_code == 400
    assert "JSON request part" in missing_request.json()["error"]["message"]

    mismatched_assets = client.post(
        "/v1/systemone",
        headers=gateway_headers(key),
        files=[
            (
                "request",
                (
                    None,
                    json.dumps(
                        {
                            "model": "jev-group",
                            "state": "hello",
                            "questions": {"answer": {"type": "noul"}},
                            "assets": {"photo": {"type": "image", "part": "other"}},
                        }
                    ).encode(),
                    "application/json",
                ),
            ),
            ("photo", ("pixel.png", b"PNG", "image/png")),
        ],
    )
    assert mismatched_assets.status_code == 400
    assert "one-to-one" in mismatched_assets.json()["error"]["message"]


def test_image_request_with_infinite_count_uses_default_count(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    create_site(
        valid_site_payload(protocols=["openai_image"], model_name="image-model")
    )
    create_model_group(
        name="image-group",
        items=[
            {
                "channel_id": "pc-1_openai_image",
                "credential_id": "cred-1",
                "model_name": "image-model",
                "enabled": True,
            }
        ],
    )
    received: dict[str, Any] = {}

    async def send(
        _client: httpx.AsyncClient,
        upstream: Any,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        assert stream is False
        received.update(json.loads(body_bytes))
        return httpx.Response(
            200,
            json={"created": 1},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/images/generations",
        headers={
            **gateway_headers(create_gateway_key()),
            "Content-Type": "application/json",
        },
        content=b'{"model":"image-group","prompt":"test","n":1e999}',
    )

    assert response.status_code == 200, response.text
    assert received == {"model": "image-model", "prompt": "test", "n": float("inf")}


@pytest.mark.parametrize(
    ("protocol", "path", "body", "first_event"),
    [
        (
            "openai_image",
            "/v1/images/generations",
            {"prompt": "hello"},
            {
                "type": "image_generation.partial_image",
                "b64_json": "YWJj",
                "partial_image_index": 0,
            },
        ),
        (
            "openai_responses",
            "/v1/responses",
            {"input": "hello"},
            {
                "type": "response.output_text.delta",
                "delta": "hello",
                "output_index": 0,
                "content_index": 0,
            },
        ),
    ],
)
def test_native_openai_stream_errors_are_logged_as_failed(
    client,
    admin_headers,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
    protocol,
    path,
    body,
    first_event,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "items": [
                {"key": "circuit_breaker_threshold", "value": "1"},
                {
                    "key": "cooldown_detection_rules",
                    "value": json.dumps(
                        {
                            "rules": [
                                {
                                    "name": "stream provider limit",
                                    "status_code": 200,
                                    "body_regex": "rate_limit_exceeded",
                                    "scope": "channel",
                                    "action": "retry_channel",
                                    "category": "not_found",
                                    "cooldown_seconds": 41,
                                }
                            ]
                        }
                    ),
                },
            ]
        },
    )
    assert settings.status_code == 200, settings.text
    create_site(valid_site_payload(protocols=[protocol], model_name="native-model"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": f"pc-1_{protocol}",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            }
        ],
    )
    error = {
        "type": "error",
        "code": "rate_limit_exceeded",
        "message": "rate limit exceeded",
    }
    content = "".join(
        f"data: {json.dumps(event)}\n\n" for event in [first_event, error]
    )

    async def send(_client, upstream, *, stream, body_bytes):
        return httpx.Response(
            200,
            content=content,
            headers={"content-type": "text/event-stream", "Retry-After": "67"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    response = client.post(
        path,
        headers=gateway_headers(key),
        json={"model": "public-model", "stream": True, **body},
    )
    assert response.status_code == 200, response.text
    assert "rate limit exceeded" in response.text
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    assert logs[0]["success"] is False
    assert "rate limit exceeded" in logs[0]["error_message"]
    routes = client.get("/api/admin/routes", headers=admin_headers)
    assert routes.status_code == 200, routes.text
    health = routes.json()["health"][0]
    assert health["last_error_category"] == "not_found"
    assert health["last_cooldown_seconds"] == 67
    assert all(item["available"] for item in health["credential_health"])
    assert any(item["model_name"] is None for item in health["model_health"])
