from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from uuid import UUID

import httpx
import lens_backend.service.tasks.model_discovery as model_discovery
import lens_backend.service.tasks.model_protocol_detection as model_protocol_detection
import lens_backend.service.tasks.site_model_probe as site_model_probe
import pytest
from conftest import assert_error, run_async
from fastapi import Request
from fastapi.testclient import TestClient
from lens_backend.models.settings import SettingItem
from lens_backend.models.site_model_test import (
    SiteModelProtocolDetectionRequest,
    SiteModelTestResult,
)
from lens_backend.persistence.settings_keys import SETTING_FIRST_TOKEN_TIMEOUT_SECONDS
from lens_backend.service.tasks.litellm_sync_tasks import (
    _fetch_litellm_payload as _original_fetch_litellm_payload,
)
from lens_gateway.models.protocols import ProtocolKind


@pytest.fixture(autouse=True)
def offline_model_metadata(monkeypatch):
    import lens_backend.service.tasks.litellm_sync_tasks as metadata

    async def fetch(_proxy):
        return {
            "text-embedding-3-small": {"mode": "embedding"},
            "claude-sonnet-4-5": {"mode": "chat", "litellm_provider": "anthropic"},
            "gpt-5-codex": {"mode": "responses"},
        }

    monkeypatch.setattr(metadata, "_fetch_litellm_payload", fetch)


def _model_test_payload(protocol: ProtocolKind) -> dict[str, Any]:
    return {
        "protocol": protocol.value,
        "base_url": "https://upstream.example/v1",
        "credential": {
            "id": "cred-a",
            "name": "primary",
            "api_key": "upstream-secret",
        },
        "model_name": "test-model",
    }


def test_fetch_site_models_uses_selected_credentials(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    import lens_backend.service.tasks.model_discovery as model_discovery

    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        credential = request.headers["authorization"].removeprefix("Bearer ")
        seen.append(credential)
        assert request.url.path == "/v1/models"
        assert all(
            timeout is not None and timeout > 0
            for timeout in request.extensions["timeout"].values()
        )
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "shared-model"},
                    {"id": f"only-{credential}"},
                    {"id": "gpt-5-codex", "supported_endpoint_types": ["openai"]},
                    {"id": "claude-sonnet-4-5"},
                    {"id": "gemini-2.5-pro"},
                ]
            },
        )

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=None)
    monkeypatch.setattr(model_discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        response = client.post(
            "/api/admin/site-model-discoveries",
            headers=admin_headers,
            json={
                "base_url": "https://upstream.example/v1",
                "credentials": [
                    {"id": f"cred-{key}", "name": key, "api_key": f"test-{key}"}
                    for key in ("a", "b", "unused")
                ],
                "credential_ids": ["cred-a", "cred-b"],
            },
        )
    finally:
        run_async(upstream.aclose())

    assert response.status_code == 200
    assert set(seen) == {"test-a", "test-b"}
    assert {
        (item["credential_id"], item["model_name"]) for item in response.json()
    } == {
        ("cred-a", "shared-model"),
        ("cred-b", "shared-model"),
        ("cred-a", "only-test-a"),
        ("cred-b", "only-test-b"),
        *(
            (credential, name)
            for credential in ("cred-a", "cred-b")
            for name in ("gpt-5-codex", "claude-sonnet-4-5", "gemini-2.5-pro")
        ),
    }
    assert {item["model_name"]: item["protocol"] for item in response.json()} == {
        "shared-model": "openai_responses",
        "only-test-a": "openai_responses",
        "only-test-b": "openai_responses",
        "gpt-5-codex": "openai_chat",
        "claude-sonnet-4-5": "openai_responses",
        "gemini-2.5-pro": "openai_responses",
    }


@pytest.mark.parametrize(
    ("protocol", "path", "expected_params", "expected_headers", "upstream_body"),
    [
        pytest.param(
            "anthropic",
            "/v1/models",
            {"limit": "1000"},
            {"x-api-key": "upstream-secret", "anthropic-version": "2023-06-01"},
            {
                "data": [
                    {"id": "model-a", "max_input_tokens": 200_000},
                    {"id": "model-b"},
                ]
            },
            id="anthropic",
        ),
        pytest.param(
            "gemini",
            "/v1beta/models",
            {"key": "upstream-secret", "pageSize": "1000"},
            {"x-goog-api-key": "upstream-secret"},
            {
                "models": [
                    {"name": "models/model-a", "inputTokenLimit": 200_000},
                    {
                        "name": "models/model-b",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/embedding-only",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                ]
            },
            id="gemini",
        ),
    ],
)
def test_fetch_site_models_uses_protocol_native_model_list(
    client,
    admin_headers,
    monkeypatch,
    protocol,
    path,
    expected_params,
    expected_headers,
    upstream_body,
) -> None:
    import lens_backend.service.tasks.model_discovery as model_discovery

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=upstream_body)

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        model_discovery, "resolve_http_client", lambda _proxy: upstream_client
    )

    response = client.post(
        "/api/admin/site-model-discoveries",
        headers=admin_headers,
        json={
            "base_url": "https://upstream.example",
            "protocol": protocol,
            "credentials": [
                {"id": "cred-a", "name": "primary", "api_key": "upstream-secret"}
            ],
            "credential_ids": ["cred-a"],
        },
    )

    assert response.status_code == 200, response.text
    assert {item["model_name"]: item["context_window"] for item in response.json()} == {
        "model-a": None,
        "model-b": None,
    }
    request = captured[0]
    assert request.url.path == path
    assert dict(request.url.params) == expected_params
    assert "authorization" not in request.headers
    for name, value in expected_headers.items():
        assert request.headers[name] == value


def test_fetch_site_models_falls_back_to_a_native_model_list(
    client, admin_headers, monkeypatch
) -> None:
    import lens_backend.service.tasks.model_discovery as model_discovery

    def handler(request: httpx.Request) -> httpx.Response:
        if "authorization" in request.headers:
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        return httpx.Response(200, json={"data": [{"id": "claude-sonnet-4-5"}]})

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        model_discovery, "resolve_http_client", lambda _proxy: upstream_client
    )

    response = client.post(
        "/api/admin/site-model-discoveries",
        headers=admin_headers,
        json={
            "base_url": "https://upstream.example",
            "credentials": [{"id": "cred-a", "name": "primary", "api_key": "sk-test"}],
            "credential_ids": ["cred-a"],
        },
    )

    assert response.status_code == 200, response.text
    assert [(item["model_name"], item["protocol"]) for item in response.json()] == [
        ("claude-sonnet-4-5", "anthropic")
    ]


@pytest.mark.parametrize("protocol", ["openai_chat", "anthropic", "gemini"])
@pytest.mark.parametrize(
    "outcome", ["complete", "page-failure", "repeated-cursor", "missing-cursor"]
)
def test_model_sync_reads_all_catalog_pages_before_replacing_models(
    client, admin_headers, monkeypatch, protocol, outcome
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload(
        models=[_model(name, protocol=protocol) for name in ("model-last", "retired")],
    )
    payload["credentials"] = payload["credentials"][:1]
    payload["base_urls"][0].update(
        url="https://catalog.example",
        kind="default" if protocol == "openai_chat" else protocol,
    )
    payload["protocols"][0]["protocols"] = [protocol]
    _create_sync_site(client, admin_headers, payload)
    requests: list[httpx.Request] = []
    cursor_param = {
        "openai_chat": "after",
        "anthropic": "after_id",
        "gemini": "pageToken",
    }[protocol]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        is_next = cursor_param in request.url.params
        if is_next and outcome == "page-failure":
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        if is_next:
            assert request.url.params[cursor_param] == "next-page"
        names = ["model-first", "model-last"] if is_next else ["model-first"]
        more = not is_next or outcome == "repeated-cursor"
        if protocol == "gemini":
            body = {"models": [{"name": f"models/{name}"} for name in names]}
            if more:
                body["nextPageToken"] = (
                    123 if outcome == "missing-cursor" else "next-page"
                )
        else:
            body = {"data": [{"id": name} for name in names], "has_more": more}
            if more and outcome != "missing-cursor":
                body["last_id"] = "next-page"
        return httpx.Response(200, json=body)

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        result = _run_model_sync(client, admin_headers)
        assert len(requests) == (1 if outcome == "missing-cursor" else 2)
        if protocol == "anthropic":
            assert all(request.url.params["limit"] == "1000" for request in requests)
            assert all(
                request.headers["x-api-key"] == "secret-a" for request in requests
            )
        elif protocol == "gemini":
            assert all(request.url.params["pageSize"] == "1000" for request in requests)
            assert all(request.url.params["key"] == "secret-a" for request in requests)
        else:
            assert all(
                request.headers["authorization"] == "Bearer secret-a"
                for request in requests
            )
        if outcome == "complete":
            assert result["items"][0]["missing"] == ["retired"]
            assert _stored_models(client, admin_headers) == {
                ("cred-a", "model-last"),
            }
            preview = client.post(
                "/api/admin/site-model-discoveries",
                headers=admin_headers,
                json={
                    "base_url": "https://catalog.example",
                    "protocol": protocol,
                    "credentials": payload["credentials"],
                    "credential_ids": ["cred-a"],
                },
            )
            assert preview.status_code == 200, preview.text
            assert sorted(item["model_name"] for item in preview.json()) == [
                "model-first",
                "model-last",
            ]
        else:
            assert result["items"][0]["status"] == "failed"
            assert _stored_models(client, admin_headers) == {
                ("cred-a", "model-last"),
                ("cred-a", "retired"),
            }
            assert result["groups"]["removed"] == []
    finally:
        run_async(upstream.aclose())


def _protocol_detection_payload(
    model_names: list[str], **overrides: Any
) -> dict[str, Any]:
    return {
        "base_url": "https://upstream.example/v1",
        "endpoint_kind": "default",
        "supports_model_listing": True,
        "credential": {
            "id": "cred-a",
            "name": "primary",
            "api_key": "upstream-secret",
        },
        "model_names": model_names,
        **overrides,
    }


def _detected_entry(model_name: str, *protocols: str) -> dict[str, Any]:
    return {
        "model_name": model_name,
        "protocols": list(protocols),
        "status": "detected",
        "reason": "",
    }


def _json_error(status_code: int, message: str = "Not Found") -> httpx.Response:
    return httpx.Response(status_code, json={"error": {"message": message}})


def _chat_ok_response(path: str) -> httpx.Response:
    if path == "/v1/chat/completions":
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    if path == "/v1/messages":
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}]})
    if path.startswith("/v1beta/models/") and path.endswith(":generateContent"):
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"role": "model", "parts": [{"text": "ok"}]}}
                ]
            },
        )
    return _json_error(404)


def _post_protocol_detection(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]],
    model_names: list[str],
    **overrides: Any,
) -> httpx.Response:
    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(model_discovery, "resolve_http_client", lambda _proxy: upstream)
    monkeypatch.setattr(
        site_model_probe, "resolve_http_client", lambda _proxy: upstream
    )
    try:
        return client.post(
            "/api/admin/site-model-protocol-detections",
            headers=admin_headers,
            json=_protocol_detection_payload(model_names, **overrides),
        )
    finally:
        run_async(upstream.aclose())


def test_fetch_site_models_protocol_baseline(
    client, admin_headers, monkeypatch
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "native-gemini.example":
            if request.url.path == "/v1beta/models":
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {"name": "models/custom-flash"},
                            {"name": "models/text-embedding-004"},
                        ]
                    },
                )
            return httpx.Response(404, json={"error": "not found"})
        if host == "bad-gemini.example":
            if request.url.path == "/v1beta/models":
                return httpx.Response(200, json={"data": [{"id": "gpt-4o"}]})
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "gpt-5-codex", "supported_endpoint_types": ["openai"]},
                    {
                        "id": "deepseek-v4.1-flash",
                        "supported_endpoint_types": ["openai"],
                    },
                    {
                        "id": "dual-model",
                        "supported_endpoint_types": ["openai", "anthropic"],
                    },
                    {"id": "claude-sonnet-4-5"},
                    {"id": "deepseek-chat"},
                    {"id": "glm-5.3-flash"},
                    {"id": "qwen3"},
                    {"id": "kimi-k2"},
                    {"id": "gemini-2.5-pro"},
                    {"id": "text-embedding-3-small"},
                    {"id": "bge-reranker-v2-m3"},
                    {"id": "gpt-image-1"},
                ]
            },
        )

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(model_discovery, "resolve_http_client", lambda _proxy: upstream)
    credentials = [{"id": "cred-a", "name": "primary", "api_key": "sk-test"}]

    def discover(base_url: str) -> httpx.Response:
        return client.post(
            "/api/admin/site-model-discoveries",
            headers=admin_headers,
            json={
                "base_url": base_url,
                "credentials": credentials,
                "credential_ids": ["cred-a"],
            },
        )

    try:
        generic = discover("https://relay.example")
        assert generic.status_code == 200, generic.text
        protocols_by_model: dict[str, list[str]] = {}
        for item in generic.json():
            protocols_by_model.setdefault(item["model_name"], []).append(
                item["protocol"]
            )
        assert protocols_by_model == {
            "gpt-5-codex": ["openai_chat"],
            "deepseek-v4.1-flash": ["openai_chat"],
            "dual-model": ["openai_chat", "anthropic"],
            "claude-sonnet-4-5": ["openai_responses"],
            "deepseek-chat": ["openai_responses"],
            "glm-5.3-flash": ["openai_responses"],
            "qwen3": ["openai_responses"],
            "kimi-k2": ["openai_responses"],
            "gemini-2.5-pro": ["openai_responses"],
            "text-embedding-3-small": ["openai_embedding"],
            "bge-reranker-v2-m3": ["rerank"],
            "gpt-image-1": ["openai_image"],
        }

        native_gemini = discover("https://native-gemini.example")
        assert native_gemini.status_code == 200, native_gemini.text
        assert {
            (item["model_name"], item["protocol"]) for item in native_gemini.json()
        } == {
            ("custom-flash", "gemini"),
            ("text-embedding-004", "openai_embedding"),
        }

        assert discover("https://bad-gemini.example").status_code == 502
    finally:
        run_async(upstream.aclose())


def test_detect_site_model_protocols_zero_upstream_for_pinned_and_non_chat(
    client, admin_headers, monkeypatch
) -> None:
    sent: list[httpx.Request] = []

    async def unexpected_request(
        _client: httpx.AsyncClient, request: httpx.Request, **_kwargs: Any
    ) -> httpx.Response:
        sent.append(request)
        raise AssertionError(
            "Pinned endpoints and non-chat models must not probe upstream"
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", unexpected_request)

    pinned = client.post(
        "/api/admin/site-model-protocol-detections",
        headers=admin_headers,
        json=_protocol_detection_payload(
            ["gpt-5-codex", "claude-sonnet-4-5"],
            endpoint_kind="openai_chat",
        ),
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json() == [
        _detected_entry("gpt-5-codex", "openai_chat"),
        _detected_entry("claude-sonnet-4-5", "openai_chat"),
    ]

    non_chat = client.post(
        "/api/admin/site-model-protocol-detections",
        headers=admin_headers,
        json=_protocol_detection_payload(
            ["text-embedding-3-small", "bge-reranker-v2-m3", "gpt-image-1"]
        ),
    )
    assert non_chat.status_code == 200, non_chat.text
    assert non_chat.json() == [
        _detected_entry("text-embedding-3-small", "openai_embedding"),
        _detected_entry("bge-reranker-v2-m3", "rerank"),
        _detected_entry("gpt-image-1", "openai_image"),
    ]

    disallowed_credential = client.post(
        "/api/admin/site-model-protocol-detections",
        headers=admin_headers,
        json=_protocol_detection_payload(
            ["gpt-4o"],
            base_url_id="main",
            credential={
                "id": "cred-a",
                "name": "scoped",
                "api_key": "upstream-secret",
                "base_url_ids": ["other"],
            },
        ),
    )
    assert disallowed_credential.status_code == 422

    too_many = client.post(
        "/api/admin/site-model-protocol-detections",
        headers=admin_headers,
        json=_protocol_detection_payload([f"model-{index}" for index in range(51)]),
    )
    assert too_many.status_code == 422
    assert sent == []


def test_detect_site_model_protocols_caches_unsupported_endpoints_on_openai_relay(
    client, admin_headers, monkeypatch
) -> None:
    calls: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        model_name = (
            json.loads(request.content).get("model") if request.content else None
        )
        calls.append((request.method, request.url.path, model_name))
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "claude-sonnet-4-5"},
                        {"id": "claude-opus-4-6"},
                    ]
                },
            )
        if request.url.path == "/v1/chat/completions":
            return _chat_ok_response(request.url.path)
        return _json_error(404)

    response = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        handler,
        ["claude-sonnet-4-5", "claude-opus-4-6"],
    )
    assert response.status_code == 200, response.text
    assert response.json() == [
        _detected_entry("claude-sonnet-4-5", "openai_chat"),
        _detected_entry("claude-opus-4-6", "openai_chat"),
    ]
    assert calls == [
        ("GET", "/v1/models", None),
        ("POST", "/v1/messages", "claude-sonnet-4-5"),
        ("POST", "/v1/responses", "claude-sonnet-4-5"),
        ("POST", "/v1/chat/completions", "claude-sonnet-4-5"),
        ("POST", "/v1/chat/completions", "claude-opus-4-6"),
    ]


def test_detect_site_model_protocols_supports_anthropic_and_cli_only_relays(
    client, admin_headers, monkeypatch
) -> None:
    class StreamBody(httpx.AsyncByteStream):
        def __init__(self, event: dict[str, Any]) -> None:
            self._event = event

        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield f"data: {json.dumps(self._event)}\n\ndata: [DONE]\n\n".encode()

    def sse_response(event: dict[str, Any]) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=StreamBody(event),
        )

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        body = json.loads(request.content) if request.content else {}
        if host == "anthropic-only.example" and request.url.path == "/v1/messages":
            return _chat_ok_response(request.url.path)
        if host == "claude-cli.example" and request.url.path == "/v1/messages":
            if not request.headers.get("user-agent", "").startswith("claude-cli/"):
                return _json_error(
                    400, "This endpoint is only available for Claude Code"
                )
            return sse_response(
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "ok"},
                }
            )
        if host == "codex-cli.example" and request.url.path == "/v1/responses":
            if body.get("stream") is not True:
                return _json_error(400, "stream must be set to true")
            return sse_response({"type": "response.output_text.delta", "delta": "ok"})
        if host == "openai-auth-header.example":
            if request.url.path == "/v1/messages":
                return _json_error(401, "Missing bearer token")
            if request.url.path == "/v1/chat/completions":
                return _chat_ok_response(request.url.path)
        return _json_error(404)

    for base_url, model_name, expected_protocol in (
        ("https://anthropic-only.example/v1", "deepseek-chat", "anthropic"),
        ("https://claude-cli.example/v1", "claude-sonnet-4-5", "anthropic"),
        ("https://codex-cli.example/v1", "gpt-5-codex", "openai_responses"),
        ("https://openai-auth-header.example/v1", "claude-sonnet-4-5", "openai_chat"),
    ):
        response = _post_protocol_detection(
            client,
            admin_headers,
            monkeypatch,
            handler,
            [model_name],
            base_url=base_url,
            supports_model_listing=False,
        )
        assert response.status_code == 200, response.text
        assert response.json() == [_detected_entry(model_name, expected_protocol)]


def test_detect_site_model_protocols_verifies_declared_multi_protocol(
    client, admin_headers, monkeypatch
) -> None:
    probed_paths: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "dual-model",
                            "supported_endpoint_types": [
                                "openai",
                                "anthropic",
                                "openai-response",
                            ],
                        },
                        {
                            "id": "stale-declared",
                            "supported_endpoint_types": ["gemini"],
                        },
                        {
                            "id": "custom-vector-v1",
                            "supported_endpoint_types": ["embeddings"],
                        },
                    ]
                },
            )
        model_name = json.loads(request.content).get("model", "")
        probed_paths.append((request.url.path, model_name))
        if request.url.path == "/v1/chat/completions" or (
            request.url.path == "/v1/messages" and model_name == "dual-model"
        ):
            return _chat_ok_response(request.url.path)
        return _json_error(404)

    response = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        handler,
        ["dual-model", "stale-declared", "custom-vector-v1"],
    )
    assert response.status_code == 200, response.text
    assert response.json() == [
        _detected_entry("dual-model", "openai_chat", "anthropic"),
        _detected_entry("stale-declared", "openai_chat"),
        _detected_entry("custom-vector-v1", "openai_embedding"),
    ]
    assert all(model_name != "custom-vector-v1" for _, model_name in probed_paths)


def test_detect_site_model_protocols_circuit_breakers_and_verdicts(
    client, admin_headers, monkeypatch
) -> None:
    # 1. Rate-limit (429) aborts the triggering and remaining models with zero additional requests.
    rate_limit_calls: list[str] = []

    def rate_limit_handler(request: httpx.Request) -> httpx.Response:
        rate_limit_calls.append(request.url.path)
        return _json_error(429, "Too many requests")

    limited = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        rate_limit_handler,
        ["model-a", "model-b"],
        supports_model_listing=False,
    )
    assert limited.status_code == 200, limited.text
    limited_items = limited.json()
    assert limited_items[0]["status"] == "aborted"
    assert limited_items[0]["protocols"] == []
    assert "Too many requests" in limited_items[0]["reason"]
    assert limited_items[1]["status"] == "aborted"
    assert limited_items[1]["protocols"] == []
    assert rate_limit_calls == ["/v1/responses"]

    # 2. All-protocol 401 aborts the triggering and remaining models.
    auth_calls: list[str] = []

    def auth_handler(request: httpx.Request) -> httpx.Response:
        auth_calls.append(request.url.path)
        return _json_error(401, "Invalid API key")

    rejected = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        auth_handler,
        ["model-a", "model-b"],
        supports_model_listing=False,
    )
    assert rejected.status_code == 200, rejected.text
    assert [item["status"] for item in rejected.json()] == ["aborted", "aborted"]
    assert len(auth_calls) == 4

    # 3. Transport failure (ConnectError -> 502) aborts the triggering and remaining models.
    transport_calls: list[str] = []

    def transport_handler(request: httpx.Request) -> httpx.Response:
        transport_calls.append(request.url.path)
        raise httpx.ConnectError("connection refused", request=request)

    disconnected = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        transport_handler,
        ["model-a", "model-b"],
        supports_model_listing=False,
    )
    assert disconnected.status_code == 200, disconnected.text
    assert [item["status"] for item in disconnected.json()] == ["aborted", "aborted"]
    assert transport_calls == ["/v1/responses"]

    # 4. First 504 stays inconclusive; second consecutive 504 aborts it and remaining models.
    timeout_calls: list[str] = []

    async def fake_timeout_probe(
        payload: Any, _request: Any, **_kwargs: Any
    ) -> SiteModelTestResult:
        timeout_calls.append(payload.model_name)
        return SiteModelTestResult(
            success=False,
            status_code=504,
            model_name=payload.model_name,
            credential_id=payload.credential.id,
            error_message="First-token timeout",
        )

    with monkeypatch.context() as patched:
        patched.setattr(
            model_protocol_detection, "run_site_model_probe", fake_timeout_probe
        )
        timed_out = client.post(
            "/api/admin/site-model-protocol-detections",
            headers=admin_headers,
            json=_protocol_detection_payload(
                ["slow-1", "slow-2", "slow-3"], supports_model_listing=False
            ),
        )
    assert timed_out.status_code == 200, timed_out.text
    assert [item["status"] for item in timed_out.json()] == [
        "inconclusive",
        "aborted",
        "aborted",
    ]
    assert timeout_calls == ["slow-1", "slow-2"]

    # 5. model_not_found does not poison unsupported_endpoints, and HTTP 200 wrong-protocol JSON continues probing.
    def mixed_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/messages":
            return _json_error(200, "wrong protocol")
        if request.url.path == "/v1/chat/completions":
            if json.loads(request.content)["model"] == "missing-model":
                return _json_error(404, "model_not_found: missing-model")
            return _chat_ok_response(request.url.path)
        return _json_error(404)

    mixed = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        mixed_handler,
        ["missing-model", "claude-sonnet-4-5"],
        supports_model_listing=False,
    )
    assert mixed.status_code == 200, mixed.text
    mixed_items = mixed.json()
    assert mixed_items[0]["model_name"] == "missing-model"
    assert mixed_items[0]["status"] == "inconclusive"
    assert mixed_items[0]["protocols"] == []
    assert "model_not_found" in mixed_items[0]["reason"]
    assert mixed_items[1] == _detected_entry("claude-sonnet-4-5", "openai_chat")


def test_detect_site_model_protocols_native_404_variants_do_not_poison_endpoints(
    client, admin_headers, monkeypatch
) -> None:
    """Official Gemini/Anthropic and Chinese-relay 404s keep native endpoints eligible."""

    def multi_protocol_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            return _json_error(
                404, "当前分组 default 下对于模型 ghost-model 无可用渠道"
            )
        if request.url.path == "/v1/messages":
            if json.loads(request.content)["model"] == "ghost-model":
                return httpx.Response(
                    404,
                    json={
                        "type": "error",
                        "error": {
                            "type": "not_found_error",
                            "message": "model: ghost-model",
                        },
                    },
                )
            return _chat_ok_response(request.url.path)
        if request.url.path == "/v1beta/models/ghost-model:generateContent":
            return httpx.Response(
                404,
                json={
                    "error": {
                        "code": 404,
                        "message": (
                            "models/ghost-model is not found for API version v1beta, "
                            "or is not supported for generateContent."
                        ),
                        "status": "NOT_FOUND",
                    }
                },
            )
        if request.url.path == "/v1beta/models/gemini-2.5-pro:generateContent":
            return _chat_ok_response(request.url.path)
        return _json_error(404)

    response = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        multi_protocol_handler,
        ["ghost-model", "claude-sonnet-4-5", "gemini-2.5-pro"],
        supports_model_listing=False,
    )
    assert response.status_code == 200, response.text
    items = response.json()
    assert items[0]["status"] == "inconclusive"
    assert items[0]["protocols"] == []
    assert items[1] == _detected_entry("claude-sonnet-4-5", "anthropic")
    assert items[2] == _detected_entry("gemini-2.5-pro", "gemini")

    # Generic reverse-proxy URL-echo 404 marks GEMINI unsupported across the batch.
    echo_paths: list[str] = []

    def echo_404_handler(request: httpx.Request) -> httpx.Response:
        echo_paths.append(request.url.path)
        if request.url.path.startswith("/v1beta/models/"):
            return httpx.Response(404, text=f"Cannot POST {request.url.path}")
        if request.url.path == "/v1/chat/completions":
            return _chat_ok_response(request.url.path)
        return _json_error(404)

    echoed = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        echo_404_handler,
        ["gemini-2.5-pro", "gemini-2.5-flash"],
        supports_model_listing=False,
    )
    assert echoed.status_code == 200, echoed.text
    assert [item["protocols"] for item in echoed.json()] == [
        ["openai_chat"],
        ["openai_chat"],
    ]
    assert echo_paths == [
        "/v1beta/models/gemini-2.5-pro:generateContent",
        "/v1/responses",
        "/v1/chat/completions",
        "/v1/chat/completions",
    ]


def test_detect_site_model_protocols_per_model_403_does_not_abort_batch(
    client, admin_headers, monkeypatch
) -> None:
    """Post-success 403 and first-model ACL 403 stay inconclusive without aborting."""

    # 1. After auth is verified, a bare 403 on the sole remaining endpoint does not abort.
    def post_success_403_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/chat/completions":
            return _json_error(404)
        model_name = json.loads(request.content)["model"]
        if model_name == "missing-a":
            return _json_error(404, "模型不存在")
        if model_name == "restricted-model":
            return _json_error(403, "Forbidden")
        return _chat_ok_response(request.url.path)

    post_success = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        post_success_403_handler,
        ["missing-a", "gpt-4o", "restricted-model", "gpt-4o-mini"],
        supports_model_listing=False,
    )
    assert post_success.status_code == 200, post_success.text
    post_items = post_success.json()
    assert [item["status"] for item in post_items] == [
        "inconclusive",
        "detected",
        "inconclusive",
        "detected",
    ]
    assert post_items[1]["protocols"] == ["openai_chat"]
    assert post_items[3]["protocols"] == ["openai_chat"]

    # 2. A first-model per-model ACL 403 does not trigger credential-rejected abort.
    def first_model_acl_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/chat/completions":
            return _json_error(401, "Unauthorized")
        if json.loads(request.content)["model"] == "restricted-first":
            return _json_error(
                403, "Token is not allowed to use model restricted-first"
            )
        return _chat_ok_response(request.url.path)

    first_acl = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        first_model_acl_handler,
        ["restricted-first", "allowed-second"],
        supports_model_listing=False,
    )
    assert first_acl.status_code == 200, first_acl.text
    acl_items = first_acl.json()
    assert acl_items[0]["status"] == "inconclusive"
    assert acl_items[0]["protocols"] == []
    assert "not allowed" in acl_items[0]["reason"]
    assert acl_items[1] == _detected_entry("allowed-second", "openai_chat")


def test_detect_site_model_protocols_multi_protocol_breaker_aborts_without_partial_result(
    client, admin_headers, monkeypatch
) -> None:
    """Breaker errors mid-verification of declared protocols never return partial detected protocols."""

    def rate_limit_second_protocol(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "dual-model",
                            "supported_endpoint_types": ["openai", "anthropic"],
                        }
                    ]
                },
            )
        if request.url.path == "/v1/chat/completions":
            return _chat_ok_response(request.url.path)
        if request.url.path == "/v1/messages":
            return _json_error(429, "Too many requests")
        return _json_error(404)

    limited = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        rate_limit_second_protocol,
        ["dual-model"],
    )
    assert limited.status_code == 200, limited.text
    limited_items = limited.json()
    assert len(limited_items) == 1
    assert limited_items[0]["model_name"] == "dual-model"
    assert limited_items[0]["status"] == "aborted"
    assert limited_items[0]["protocols"] == []
    assert "Too many requests" in limited_items[0]["reason"]

    timeout_probe_models: list[str] = []

    async def timeout_second_protocol_probe(
        payload: Any, _request: Any, **_kwargs: Any
    ) -> SiteModelTestResult:
        timeout_probe_models.append(f"{payload.model_name}:{payload.protocol.value}")
        if (
            payload.model_name == "dual-timeout"
            and payload.protocol == ProtocolKind.OPENAI_CHAT
        ):
            return SiteModelTestResult(
                success=True,
                status_code=200,
                model_name=payload.model_name,
                credential_id=payload.credential.id,
            )
        return SiteModelTestResult(
            success=False,
            status_code=504,
            model_name=payload.model_name,
            credential_id=payload.credential.id,
            error_message="First-token timeout",
        )

    async def fake_catalog(_channel: Any) -> model_discovery.UpstreamModelList:
        return model_discovery.UpstreamModelList(
            protocol=ProtocolKind.OPENAI_CHAT,
            models=[
                model_discovery.UpstreamModel(
                    name="dual-timeout",
                    protocols=(ProtocolKind.OPENAI_CHAT, ProtocolKind.ANTHROPIC),
                )
            ],
        )

    with monkeypatch.context() as patched:
        patched.setattr(
            model_protocol_detection, "fetch_upstream_model_list", fake_catalog
        )
        patched.setattr(
            model_protocol_detection,
            "run_site_model_probe",
            timeout_second_protocol_probe,
        )
        timed_out = client.post(
            "/api/admin/site-model-protocol-detections",
            headers=admin_headers,
            json=_protocol_detection_payload(["dual-timeout", "slow-2", "slow-3"]),
        )
    assert timed_out.status_code == 200, timed_out.text
    assert [(item["status"], item["protocols"]) for item in timed_out.json()] == [
        ("inconclusive", []),
        ("aborted", []),
        ("aborted", []),
    ]
    assert timeout_probe_models == [
        "dual-timeout:openai_chat",
        "dual-timeout:anthropic",
        "slow-2:openai_responses",
    ]


def test_detect_site_model_protocols_skips_bogus_codex_cli_retries(
    client, admin_headers, monkeypatch
) -> None:
    """Codex-named model errors and instructions-required errors do not trigger Codex CLI retries."""
    responses_calls: list[dict[str, Any]] = []

    def model_not_found_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/responses":
            responses_calls.append(json.loads(request.content))
            return _json_error(400, "model_not_found: gpt-5-codex")
        if request.url.path == "/v1/chat/completions":
            return _chat_ok_response(request.url.path)
        return _json_error(404)

    detected = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        model_not_found_handler,
        ["gpt-5-codex"],
        supports_model_listing=False,
    )
    assert detected.status_code == 200, detected.text
    assert detected.json() == [_detected_entry("gpt-5-codex", "openai_chat")]
    assert len(responses_calls) == 1

    instructions_calls: list[dict[str, Any]] = []

    def instructions_required_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/responses":
            instructions_calls.append(json.loads(request.content))
            return _json_error(400, "Instructions are required")
        if request.url.path == "/v1/chat/completions":
            return _chat_ok_response(request.url.path)
        return _json_error(404)

    instructions_result = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        instructions_required_handler,
        ["gpt-5-codex"],
        supports_model_listing=False,
    )
    assert instructions_result.status_code == 200, instructions_result.text
    assert instructions_result.json() == [_detected_entry("gpt-5-codex", "openai_chat")]
    assert len(instructions_calls) == 1

    auth_403_paths: list[str] = []

    def echoed_403_handler(request: httpx.Request) -> httpx.Response:
        auth_403_paths.append(request.url.path)
        return _json_error(403, "Invalid API key for gpt-5-codex")

    rejected = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        echoed_403_handler,
        ["gpt-5-codex", "gpt-4o"],
        supports_model_listing=False,
    )
    assert rejected.status_code == 200, rejected.text
    assert [item["status"] for item in rejected.json()] == ["aborted", "aborted"]
    assert len(auth_403_paths) == 4


def test_detect_site_model_protocols_cancels_and_caps_catalog_hint_fetch(
    client, admin_headers, monkeypatch
) -> None:
    """Catalog hint fetching honors PROBE_TIMEOUT_SECONDS and cancels immediately on disconnect."""

    async def slow_catalog_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            await asyncio.Event().wait()
        if request.url.path == "/v1/chat/completions":
            return _chat_ok_response(request.url.path)
        return _json_error(404)

    with monkeypatch.context() as patched:
        patched.setattr(model_protocol_detection, "PROBE_TIMEOUT_SECONDS", 0.02)
        timed_out_catalog = _post_protocol_detection(
            client,
            admin_headers,
            patched,
            slow_catalog_handler,
            ["gpt-4o"],
        )
    assert timed_out_catalog.status_code == 200, timed_out_catalog.text
    assert timed_out_catalog.json() == [_detected_entry("gpt-4o", "openai_chat")]

    async def run_disconnect_during_catalog() -> list[dict[str, Any]]:
        fetch_started = asyncio.Event()
        fetch_cancelled = asyncio.Event()

        async def blocking_catalog(_channel: Any) -> model_discovery.UpstreamModelList:
            fetch_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                fetch_cancelled.set()
                raise
            raise AssertionError("Unreachable")

        async def receive() -> dict[str, Any]:
            await fetch_started.wait()
            return {"type": "http.disconnect"}

        request = Request(
            {"type": "http", "method": "POST", "path": "/", "headers": []},
            receive=receive,
        )
        payload = SiteModelProtocolDetectionRequest.model_validate(
            _protocol_detection_payload(["custom-vector-v1", "gpt-4o"])
        )
        with monkeypatch.context() as patched:
            patched.setattr(
                model_protocol_detection,
                "fetch_upstream_model_list",
                blocking_catalog,
            )
            results = await model_protocol_detection.detect_site_model_protocols(
                payload, request
            )
        assert fetch_cancelled.is_set()
        return [item.model_dump() for item in results]

    disconnected_results = run_async(run_disconnect_during_catalog())
    assert [
        (item["model_name"], item["status"], item["protocols"], item["reason"])
        for item in disconnected_results
    ] == [
        ("custom-vector-v1", "aborted", [], "Client disconnected"),
        ("gpt-4o", "aborted", [], "Client disconnected"),
    ]

    async def run_disconnect_before_non_chat_declared() -> list[dict[str, Any]]:
        async def declared_non_chat_catalog(
            _channel: Any,
        ) -> model_discovery.UpstreamModelList:
            return model_discovery.UpstreamModelList(
                protocol=ProtocolKind.OPENAI_CHAT,
                models=[
                    model_discovery.UpstreamModel(
                        name="custom-vector-v1",
                        protocols=(ProtocolKind.OPENAI_EMBEDDING,),
                    )
                ],
            )

        receive_calls = 0

        async def receive() -> dict[str, Any]:
            nonlocal receive_calls
            receive_calls += 1
            if receive_calls >= 3:
                return {"type": "http.disconnect"}
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        request = Request(
            {"type": "http", "method": "POST", "path": "/", "headers": []},
            receive=receive,
        )
        payload = SiteModelProtocolDetectionRequest.model_validate(
            _protocol_detection_payload(["custom-vector-v1"])
        )
        with monkeypatch.context() as patched:
            patched.setattr(
                model_protocol_detection,
                "fetch_upstream_model_list",
                declared_non_chat_catalog,
            )
            results = await model_protocol_detection.detect_site_model_protocols(
                payload, request
            )
        assert receive_calls == 3
        return [item.model_dump() for item in results]

    aborted_non_chat = run_async(run_disconnect_before_non_chat_declared())
    assert aborted_non_chat == [
        {
            "model_name": "custom-vector-v1",
            "protocols": [],
            "status": "aborted",
            "reason": "Client disconnected",
        }
    ]


def test_fetch_site_models_reports_missing_credentials(client, admin_headers) -> None:
    response = client.post(
        "/api/admin/site-model-discoveries",
        headers=admin_headers,
        json={"base_url": "https://upstream.example/v1", "credential_ids": []},
    )

    assert_error(response, 400, "At least one credential is required")


def test_fetch_site_models_rejects_missing_credentials(client, admin_headers) -> None:
    response = client.post(
        "/api/admin/site-model-discoveries",
        headers=admin_headers,
        json={
            "base_url": "https://upstream.example/v1",
            "headers": [],
            "credentials": [
                {
                    "id": "cred-a",
                    "name": "primary",
                    "api_key": "upstream-secret",
                }
            ],
            "credential_ids": ["missing"],
        },
    )

    assert_error(response, 400, "Credential not found for model discovery")


def test_fetch_site_models_returns_bad_gateway_when_all_upstreams_fail(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    import lens_backend.service.tasks.model_discovery as model_discovery

    upstream = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(503, json={"error": "upstream unavailable"})
        )
    )
    monkeypatch.setattr(model_discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        response = client.post(
            "/api/admin/site-model-discoveries",
            headers=admin_headers,
            json={
                "base_url": "https://upstream.example/v1",
                "headers": [],
                "credentials": [
                    {"id": "cred-a", "name": "primary", "api_key": "upstream-secret"}
                ],
                "credential_ids": ["cred-a"],
            },
        )
    finally:
        run_async(upstream.aclose())

    assert_error(response, 502, "Model discovery failed")


@pytest.mark.parametrize(
    ("protocol", "suffix", "body_field", "upstream_payload", "output"),
    [
        (
            ProtocolKind.OPENAI_CHAT,
            "/v1/chat/completions",
            "messages",
            {"choices": [{"message": {"content": "pong"}}]},
            "pong",
        ),
        (
            ProtocolKind.OPENAI_RESPONSES,
            "/v1/responses",
            "input",
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "pong"}],
                    }
                ],
            },
            "pong",
        ),
        (
            ProtocolKind.OPENAI_EMBEDDING,
            "/v1/embeddings",
            "input",
            {"data": [{"embedding": [0.1, 0.2]}]},
            "<vector dim=2>",
        ),
        (
            ProtocolKind.OPENAI_IMAGE,
            "/v1/images/generations",
            "prompt",
            {"data": [{"b64_json": "YWJj"}]},
            "<image base64>",
        ),
        (
            ProtocolKind.RERANK,
            "/v1/rerank",
            "query",
            {
                "results": [
                    {"index": 0, "relevance_score": 0.95, "document": {"text": "ping"}}
                ]
            },
            "top score=0.9500; index=0; document=ping",
        ),
        (
            ProtocolKind.RERANK,
            "/v2/rerank",
            "query",
            {"results": [{"index": 0, "relevance_score": 0.95}]},
            "top score=0.9500; index=0",
        ),
        (
            ProtocolKind.ANTHROPIC,
            "/v1/messages",
            "messages",
            {"content": [{"type": "text", "text": "pong"}]},
            "pong",
        ),
        (
            ProtocolKind.GEMINI,
            "/v1beta/models/test-model:generateContent",
            "contents",
            {
                "candidates": [
                    {"content": {"role": "model", "parts": [{"text": "pong"}]}}
                ]
            },
            "pong",
        ),
    ],
)
def test_test_site_model_returns_probe_result(
    client,
    admin_headers,
    app_state,
    monkeypatch,
    protocol,
    suffix,
    body_field,
    upstream_payload,
    output,
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == suffix
        body = json.loads(request.content)
        assert body_field in body
        assert body.get("stream", False) is False
        if protocol == ProtocolKind.RERANK:
            assert body == {
                "model": "test-model",
                "query": "hi",
                "documents": ["hi"],
                "top_n": 1,
            }
        return httpx.Response(200, json=upstream_payload, request=request)

    import lens_backend.service.tasks.site_model_probe as probe

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(probe, "app_state", app_state)
    monkeypatch.setattr(probe, "resolve_http_client", lambda _proxy: upstream_client)
    payload = _model_test_payload(protocol)
    if suffix.startswith("/v2/"):
        payload["base_url"] = "https://upstream.example/v2"
    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json=payload,
        )
    finally:
        run_async(upstream_client.aclose())

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["output_text"] == output


def test_fetch_site_models_parses_jev_catalog(
    client, admin_headers, monkeypatch
) -> None:
    import lens_backend.service.tasks.model_discovery as model_discovery

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "jev-latest",
                        "description": "Latest Jev alias",
                        "release_date": "2026-09-15",
                    },
                    {
                        "name": "jev-preview",
                        "description": "Preview Jev alias",
                        "release_date": "2026-12-16",
                    },
                ]
            },
        )

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        model_discovery, "resolve_http_client", lambda _proxy: upstream_client
    )
    api_key = "upstream-secret"
    try:
        response = client.post(
            "/api/admin/site-model-discoveries",
            headers=admin_headers,
            json={
                "base_url": "https://api.typesafe.ai",
                "endpoint_kind": "jev",
                "credentials": [
                    {
                        "id": "cred-a",
                        "name": "primary",
                        "api_key": api_key,
                    }
                ],
                "credential_ids": ["cred-a"],
            },
        )
    finally:
        run_async(upstream_client.aclose())

    assert response.status_code == 200, response.text
    assert [
        (item["model_name"], item["protocol"], item["protocol_source"])
        for item in response.json()
    ] == [
        ("jev-latest", "jev", "endpoint"),
        ("jev-preview", "jev", "endpoint"),
    ]
    assert len(captured) == 1
    assert captured[0].url.path == "/v1/models"
    assert captured[0].headers["authorization"] == f"Bearer {api_key}"


def test_test_site_model_sends_minimal_jev_probe(
    client, admin_headers, monkeypatch
) -> None:
    import lens_backend.service.tasks.site_model_probe as probe

    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["authorization"] = request.headers["authorization"]
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "jev-1.16.0",
                "answers": {"answer": {"type": "noul", "noul": 0.9}},
                "usage": {"input_tokens": 10, "output_tokens": 2},
            },
            request=request,
        )

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(probe, "resolve_http_client", lambda _proxy: upstream_client)
    payload = _model_test_payload(ProtocolKind.JEV)
    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json=payload,
        )
    finally:
        run_async(upstream_client.aclose())

    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    assert response.json()["output_text"] == "answer: noul=0.9"
    assert captured["path"] == "/v1/systemone"
    assert captured["authorization"] == (f"Bearer {payload['credential']['api_key']}")
    assert captured["body"] == {
        "model": "test-model",
        "state": "hi",
        "questions": {
            "answer": {
                "type": "noul",
                "instructions": "Is this text a greeting?",
            }
        },
    }


def test_detect_site_model_protocols_recognizes_jev(
    client, admin_headers, monkeypatch
) -> None:
    async def unexpected_request(
        _client: httpx.AsyncClient, request: httpx.Request, **_kwargs: Any
    ) -> httpx.Response:
        raise AssertionError(f"Jev detection must not probe upstream: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", unexpected_request)
    pinned = client.post(
        "/api/admin/site-model-protocol-detections",
        headers=admin_headers,
        json=_protocol_detection_payload(["custom-model"], endpoint_kind="jev"),
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json() == [_detected_entry("custom-model", "jev")]

    inferred = client.post(
        "/api/admin/site-model-protocol-detections",
        headers=admin_headers,
        json=_protocol_detection_payload(["jev-latest"], supports_model_listing=False),
    )
    assert inferred.status_code == 200, inferred.text
    assert inferred.json() == [_detected_entry("jev-latest", "jev")]


def test_test_site_model_returns_sanitized_probe_debug(
    client, admin_headers, app_state, monkeypatch
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer upstream-secret"
        return httpx.Response(
            200,
            headers={"content-type": "application/json", "x-request-id": "probe-1"},
            json={"choices": [{"message": {"content": "pong"}}]},
            request=request,
        )

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    import lens_backend.service.tasks.site_model_probe as probe

    monkeypatch.setattr(probe, "app_state", app_state)
    monkeypatch.setattr(probe, "resolve_http_client", lambda _proxy: upstream_client)
    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json=_model_test_payload(ProtocolKind.OPENAI_CHAT),
        )
    finally:
        run_async(upstream_client.aclose())

    assert response.status_code == 200
    result = response.json()
    assert result["success"] is True
    assert result["debug"]["request"]["path"] == "/v1/chat/completions"
    assert result["debug"]["request"]["body"]["messages"] == [
        {"role": "user", "content": "hi"}
    ]
    assert result["debug"]["response"]["headers"]["x-request-id"] == "probe-1"
    assert "upstream-secret" not in response.text


@pytest.mark.parametrize(
    ("protocol", "test_mode", "event"),
    [
        (
            ProtocolKind.OPENAI_CHAT,
            "codex",
            {"choices": [{"index": 0, "delta": {"content": "hello"}}]},
        ),
        (
            ProtocolKind.OPENAI_RESPONSES,
            "codex",
            {"type": "response.output_text.delta", "delta": "hello"},
        ),
        (
            ProtocolKind.ANTHROPIC,
            "claude",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "hello"},
            },
        ),
    ],
)
def test_model_test_uses_client_identity_and_reads_stream(
    client, admin_headers, monkeypatch, protocol, test_mode, event
) -> None:
    class ProbeStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b": connected\n\n"
            await asyncio.sleep(0.02)
            yield f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n".encode()

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["temperature"] == 0.2
        assert request.headers["accept"] == "application/json, text/event-stream"
        assert request.headers["x-test"] == "configured"
        if test_mode == "codex":
            assert request.headers["user-agent"].startswith("codex_cli_rs/")
            assert request.headers["originator"] == "codex_cli_rs"
            assert (
                request.headers["user-agent"]
                == f"codex_cli_rs/{request.headers['version']}"
            )
            assert request.headers["openai-beta"] == "responses=experimental"
            assert UUID(request.headers["x-codex-window-id"])
            assert UUID(request.headers["session_id"])
            assert request.headers["authorization"] == "Bearer upstream-secret"
        else:
            assert request.headers["user-agent"].startswith("claude-cli/")
            assert request.headers["x-app"] == "cli"
            assert request.headers["x-stainless-lang"] == "js"
            assert "claude-code-20250219" in request.headers["anthropic-beta"].split(
                ","
            )
            assert request.headers["anthropic-version"] == "2023-06-01"
            assert body["system"] == [
                {
                    "type": "text",
                    "text": "You are Claude Code, Anthropic's official CLI for Claude.",
                }
            ]
            user_id = json.loads(body["metadata"]["user_id"])
            assert len(bytes.fromhex(user_id["device_id"])) == 32
            assert user_id["account_uuid"] == ""
            assert UUID(user_id["session_id"])
            assert request.headers["x-api-key"] == "upstream-secret"
        if protocol == ProtocolKind.OPENAI_RESPONSES:
            assert request.url.path == "/v1/responses"
            assert body["store"] is False
            assert body["input"][0]["content"] == [{"type": "input_text", "text": "hi"}]
        else:
            assert request.url.path == (
                "/v1/messages" if test_mode == "claude" else "/v1/chat/completions"
            )
            assert body["messages"] == [{"role": "user", "content": "hi"}]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=ProbeStream(),
        )

    import lens_backend.service.tasks.site_model_probe as probe

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(probe, "resolve_http_client", lambda _proxy: upstream)
    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json={
                **_model_test_payload(protocol),
                "test_mode": test_mode,
                "headers": [
                    {"name": "X-Test", "action": "override", "value": "configured"}
                ],
                "param_override": [
                    {"path": "temperature", "action": "set", "value": 0.2}
                ],
            },
        )
    finally:
        run_async(upstream.aclose())

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["success"] is True
    assert result["output_text"] == "hello"
    assert result["latency_ms"] >= 15
    headers = result["debug"]["request"]["headers"]
    if test_mode == "codex":
        assert UUID(headers["x-codex-window-id"])
        assert headers["openai-beta"] == "responses=experimental"
    else:
        assert "claude-code-20250219" in headers["anthropic-beta"].split(",")
    assert "upstream-secret" not in response.text


@pytest.mark.parametrize(
    ("protocol", "test_mode", "events", "error"),
    [
        (
            ProtocolKind.OPENAI_CHAT,
            "codex",
            [{"error": {"message": "overloaded"}}],
            "overloaded",
        ),
        (
            ProtocolKind.OPENAI_RESPONSES,
            "codex",
            [
                {"type": "response.output_text.delta", "delta": "partial"},
                {
                    "type": "response.failed",
                    "response": {"error": {"message": "overloaded"}},
                },
            ],
            "overloaded",
        ),
        (
            ProtocolKind.ANTHROPIC,
            "claude",
            [{"type": "error", "error": {"message": "overloaded"}}],
            "overloaded",
        ),
        (ProtocolKind.OPENAI_RESPONSES, "codex", [], "without model output"),
    ],
)
def test_model_test_reports_failed_or_empty_stream(
    client, admin_headers, monkeypatch, protocol, test_mode, events, error
) -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events)
            + "data: [DONE]\n\n",
        )

    import lens_backend.service.tasks.site_model_probe as probe

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(probe, "resolve_http_client", lambda _proxy: upstream)
    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json={**_model_test_payload(protocol), "test_mode": test_mode},
        )
    finally:
        run_async(upstream.aclose())

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["success"] is False
    assert result["status_code"] == 502
    assert error in result["error_message"]


@pytest.mark.parametrize(
    ("protocol", "events"),
    [
        (
            ProtocolKind.ANTHROPIC,
            [
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {},
                },
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "pong"},
                },
            ],
        ),
        (
            ProtocolKind.GEMINI,
            [
                {"candidates": [{"content": {"parts": None}}]},
                {"candidates": [{"content": {"parts": [{"text": "pong"}]}}]},
            ],
        ),
    ],
)
def test_model_test_keeps_output_after_incomplete_stream_items(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    protocol: ProtocolKind,
    events: list[dict[str, Any]],
) -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        content = (
            "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            + "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=content,
        )

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        site_model_probe, "resolve_http_client", lambda _proxy: upstream
    )
    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json=_model_test_payload(protocol),
        )
    finally:
        run_async(upstream.aclose())

    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    assert response.json()["output_text"] == "pong"


@pytest.mark.parametrize(
    ("protocol", "test_mode", "message"),
    [
        (ProtocolKind.ANTHROPIC, "codex", "Codex tests require OpenAI"),
        (ProtocolKind.OPENAI_CHAT, "claude", "Claude tests require Anthropic"),
    ],
)
def test_model_test_rejects_incompatible_client_protocol(
    client, admin_headers, protocol, test_mode, message
) -> None:
    response = client.post(
        "/api/admin/site-model-tests",
        headers=admin_headers,
        json={**_model_test_payload(protocol), "test_mode": test_mode},
    )
    assert_error(response, 400, message)


def test_test_gemini_probe_debug_hides_api_key(
    client, admin_headers, app_state, monkeypatch
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/v1beta/models/test-model:generateContent")
        assert request.headers["x-goog-api-key"] == "upstream-secret"
        return httpx.Response(
            200,
            json={
                "modelVersion": "test-model",
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": "OK"}]},
                        "finishReason": "STOP",
                    }
                ],
            },
            request=request,
        )

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    import lens_backend.service.tasks.site_model_probe as probe

    monkeypatch.setattr(probe, "app_state", app_state)
    monkeypatch.setattr(probe, "resolve_http_client", lambda _proxy: upstream_client)
    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json=_model_test_payload(ProtocolKind.GEMINI),
        )
    finally:
        run_async(upstream_client.aclose())

    assert response.status_code == 200
    assert (
        response.json()["debug"]["request"]["path"]
        == "/v1beta/models/test-model:generateContent"
    )
    assert "upstream-secret" not in response.text


def test_test_site_model_returns_timeout_result(
    client,
    admin_headers,
    app_state,
    monkeypatch,
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(60)
        return httpx.Response(200, json={}, request=request)

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    import lens_backend.service.tasks.site_model_probe as probe

    monkeypatch.setattr(probe, "app_state", app_state)
    monkeypatch.setattr(probe, "resolve_http_client", lambda _proxy: upstream_client)
    run_async(
        app_state.settings_repo.upsert_settings(
            [SettingItem(key=SETTING_FIRST_TOKEN_TIMEOUT_SECONDS, value="0.01")]
        )
    )

    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json=_model_test_payload(ProtocolKind.OPENAI_CHAT),
        )
    finally:
        run_async(upstream_client.aclose())

    assert response.status_code == 200
    assert response.json()["success"] is False
    assert response.json()["status_code"] == 504
    assert "timed out after 0.01s" in response.json()["error_message"]
    assert response.json()["debug"]["request"]["path"] == "/v1/chat/completions"


@pytest.mark.parametrize(
    ("protocol", "forbidden_fields"),
    [
        (ProtocolKind.OPENAI_EMBEDDING, ("stream",)),
        (ProtocolKind.OPENAI_IMAGE, ("stream",)),
        (ProtocolKind.RERANK, ("stream",)),
        (
            ProtocolKind.OPENAI_CHAT,
            ("max_tokens", "max_completion_tokens"),
        ),
    ],
)
def test_test_site_model_omits_unsupported_upstream_fields(
    client,
    admin_headers,
    monkeypatch,
    protocol: ProtocolKind,
    forbidden_fields: tuple[str, ...],
) -> None:
    captured_body: dict[str, Any] = {}

    async def fake_probe(**kwargs: Any) -> SiteModelTestResult:
        captured_body.update(kwargs["body"])
        return SiteModelTestResult(
            success=True,
            status_code=200,
            latency_ms=1,
            model_name=kwargs["model_name"],
            credential_id=kwargs["credential_id"],
        )

    import lens_backend.service.tasks.site_model_probe as probe

    monkeypatch.setattr(probe, "_call_site_model_probe_channel", fake_probe)

    response = client.post(
        "/api/admin/site-model-tests",
        headers=admin_headers,
        json=_model_test_payload(protocol),
    )

    assert response.status_code == 200
    assert all(field not in captured_body for field in forbidden_fields)


def test_test_site_model_rejects_non_object_success_payload(
    client,
    admin_headers,
    app_state,
    monkeypatch,
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[], request=request)

    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    import lens_backend.service.tasks.site_model_probe as probe

    monkeypatch.setattr(probe, "app_state", app_state)
    monkeypatch.setattr(probe, "resolve_http_client", lambda _proxy: upstream_client)
    try:
        response = client.post(
            "/api/admin/site-model-tests",
            headers=admin_headers,
            json=_model_test_payload(ProtocolKind.OPENAI_CHAT),
        )
    finally:
        run_async(upstream_client.aclose())

    assert response.status_code == 200
    assert response.json()["success"] is False
    assert response.json()["status_code"] == 502
    assert response.json()["error_message"] == (
        "Invalid upstream response: Expected JSON object"
    )


def _model(
    model_name: str,
    *,
    credential_id: str = "cred-a",
    **fields: Any,
) -> dict[str, Any]:
    return {
        "credential_id": credential_id,
        "model_name": model_name,
        "enabled": True,
        "protocol": "openai_chat",
        **fields,
    }


def _sync_site_payload(
    *,
    models: list[dict[str, Any]] | None = None,
    **site_fields: Any,
) -> dict[str, Any]:
    return {
        "name": "Multi-key Site",
        **site_fields,
        "base_urls": [{"id": "base-1", "url": "https://upstream.example/v1"}],
        "credentials": [
            {
                "id": "cred-a",
                "name": "key-a",
                "api_key": "secret-a",
            },
            {
                "id": "cred-b",
                "name": "key-b",
                "api_key": "secret-b",
            },
        ],
        "protocols": [
            {
                "id": "pc-1",
                "base_url_id": "base-1",
                "protocols": ["openai_chat"],
                "models": list(models or []),
            }
        ],
    }


def _create_sync_site(client, admin_headers, payload: dict[str, Any]) -> str:
    response = client.post("/api/admin/sites", headers=admin_headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _patch_upstream_models(monkeypatch, fetch: Any) -> None:
    import lens_backend.service.tasks.model_discovery as discovery
    from lens_backend.service.tasks.model_discovery import UpstreamModel

    async def fetch_models(channel: Any) -> list[UpstreamModel]:
        return [
            item if isinstance(item, UpstreamModel) else UpstreamModel(name=item)
            for item in await fetch(channel)
        ]

    monkeypatch.setattr(discovery, "fetch_upstream_models", fetch_models)


def _run_model_sync(client, admin_headers, **body: Any) -> dict[str, Any]:
    response = client.post(
        "/api/admin/channel-model-sync", headers=admin_headers, json=body
    )
    assert response.status_code == 200, response.text
    return response.json()


def _stored_models(client, admin_headers) -> set[tuple[str, str]]:
    site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    return {
        (model["credential_id"], model["model_name"])
        for model in site["protocols"][0]["models"]
    }


def test_model_sync_tracks_saved_models_and_keeps_cleared_lists_empty(
    client, admin_headers, monkeypatch
) -> None:
    payload = _sync_site_payload(models=[_model("gpt-kept"), _model("gpt-retired")])
    site_id = _create_sync_site(client, admin_headers, payload)
    fetched = []

    async def fetch(channel):
        fetched.append(channel.api_key)
        return ["gpt-kept", "gpt-new"]

    _patch_upstream_models(monkeypatch, fetch)
    result = _run_model_sync(client, admin_headers, site_ids=[site_id])
    assert _stored_models(client, admin_headers) == {("cred-a", "gpt-kept")}
    assert result["items"][0]["missing"] == ["gpt-retired"]
    assert fetched == ["secret-a"]

    payload["protocols"][0]["models"] = []
    fetched.clear()
    saved = client.put(
        f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
    )
    assert saved.status_code == 200, saved.text
    assert _stored_models(client, admin_headers) == set()
    for _ in range(2):
        result = _run_model_sync(client, admin_headers, site_ids=[site_id])
        assert all(item["status"] == "unchanged" for item in result["items"])
        assert _stored_models(client, admin_headers) == set()
    assert fetched == []


def test_model_context_defaults_and_manual_detection(
    client, admin_headers, monkeypatch
) -> None:
    import lens_backend.service.tasks.litellm_sync_tasks as metadata
    import lens_backend.service.tasks.model_discovery as discovery

    catalog = {
        "gpt-4o": {
            "mode": "chat",
            "max_input_tokens": 128_000,
            "input_cost_per_token": 0.000001,
        }
    }
    upstream = {
        "data": [
            {"id": "gpt-4o", "context_length": 200_000},
            {"id": "unknown-128k", "context_length": 32_000},
        ]
    }
    client_type = httpx.AsyncClient
    catalog_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == metadata.LITELLM_PRICE_URL:
            catalog_requests.append(request)
            return httpx.Response(200, json=catalog)
        return httpx.Response(200, json=upstream)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        metadata.httpx,
        "AsyncClient",
        lambda **_kwargs: client_type(transport=transport),
    )
    upstream_client = client_type(transport=transport)
    monkeypatch.setattr(
        discovery, "resolve_http_client", lambda _proxy: upstream_client
    )
    monkeypatch.setattr(
        metadata, "_fetch_litellm_payload", _original_fetch_litellm_payload
    )
    site_id = _create_sync_site(client, admin_headers, _sync_site_payload())

    def models():
        site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
        return {model["model_name"]: model for model in site["protocols"][0]["models"]}

    try:
        catalog_requests.clear()
        response = client.post(
            "/api/admin/site-model-discoveries",
            headers=admin_headers,
            json={
                "base_url": "https://upstream.example/v1",
                "credentials": [
                    {"id": "cred-a", "name": "test", "api_key": "test-key"}
                ],
                "credential_ids": ["cred-a"],
            },
        )
        assert response.status_code == 200, response.text
        assert {
            item["model_name"]: item["context_window"] for item in response.json()
        } == {"gpt-4o": None, "unknown-128k": None}
        assert not catalog_requests
        response = client.post(
            "/api/admin/model-context-detections",
            headers=admin_headers,
            json={"model_names": ["gpt-4o", "unknown-128k"]},
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"gpt-4o": 128_000, "unknown-128k": None}
        assert len(catalog_requests) == 1
        saved = client.put(
            f"/api/admin/sites/{site_id}",
            headers=admin_headers,
            json=_sync_site_payload(
                models=[
                    _model("gpt-4o", context_window=response.json()["gpt-4o"]),
                    _model("unknown-128k"),
                ]
            ),
        )
        assert saved.status_code == 200, saved.text
        _run_model_sync(client, admin_headers, site_ids=[site_id])
        assert models()["gpt-4o"]["context_window"] == 128_000
        assert models()["gpt-4o"]["upstream_context_window"] == 200_000
        assert models()["unknown-128k"]["context_window"] is None

        payload = _sync_site_payload(
            models=[_model("gpt-4o", context_window=64_000), _model("unknown-128k")],
        )
        response = client.put(
            f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
        )
        assert response.status_code == 200, response.text
        catalog["gpt-4o"]["max_input_tokens"] = 256_000
        _run_model_sync(client, admin_headers, site_ids=[site_id])
        response = client.post(
            "/api/admin/model-price-sync-jobs", headers=admin_headers
        )
        assert response.status_code == 200, response.text
        assert models()["gpt-4o"]["context_window"] == 64_000
        groups = client.get("/api/admin/model-groups", headers=admin_headers).json()
        assert all(group["context_window"] is None for group in groups)

        response = client.post(
            "/api/admin/model-context-detections",
            headers=admin_headers,
            json={"model_names": ["gpt-4o", "unknown-128k"]},
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"gpt-4o": 256_000, "unknown-128k": None}
        payload["protocols"][0]["models"][0]["context_window"] = response.json()[
            "gpt-4o"
        ]
        response = client.put(
            f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
        )
        assert response.status_code == 200, response.text
        assert models()["gpt-4o"]["context_window"] == 256_000
        catalog.clear()
        response = client.post(
            "/api/admin/model-context-detections",
            headers=admin_headers,
            json={"model_names": ["gpt-4o"]},
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"gpt-4o": None}
        payload["protocols"][0]["models"][0]["context_window"] = None
        response = client.put(
            f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
        )
        assert response.status_code == 200, response.text
        _run_model_sync(client, admin_headers, site_ids=[site_id])
        assert models()["gpt-4o"]["context_window"] is None
    finally:
        run_async(upstream_client.aclose())


def test_site_without_model_listing_keeps_manual_models_and_skips_sync(
    client, admin_headers, monkeypatch
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload(
        supports_model_listing=False,
        models=[_model("manual-model")],
    )
    site_id = _create_sync_site(client, admin_headers, payload)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": []})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        result = _run_model_sync(client, admin_headers, site_ids=[site_id])
        assert result["items"] == []
        assert _stored_models(client, admin_headers) == {("cred-a", "manual-model")}
        site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
        assert site["supports_model_listing"] is False
        preview_payload = {
            "base_url": payload["base_urls"][0]["url"],
            "supports_model_listing": False,
            "credentials": payload["credentials"],
            "credential_ids": ["cred-a"],
        }
        for fields in ({}, {"model_pattern": "^model-.*"}):
            response = client.post(
                "/api/admin/site-model-discoveries",
                headers=admin_headers,
                json={**preview_payload, **fields},
            )
            assert response.status_code == 422, response.text
        preview = client.post(
            "/api/admin/site-model-discoveries",
            headers=admin_headers,
            json={**preview_payload, "model_pattern": "manual-model\nnew-model"},
        )
        assert preview.status_code == 200, preview.text
        assert {item["model_name"] for item in preview.json()} == {
            "manual-model",
            "new-model",
        }
        payload["protocols"][0]["models"].append(_model("new-model"))
        saved = client.put(
            f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
        )
        assert saved.status_code == 200, saved.text
        _run_model_sync(client, admin_headers)
        assert _stored_models(client, admin_headers) == {
            ("cred-a", "manual-model"),
            ("cred-a", "new-model"),
        }
        assert requests == []

        payload["supports_model_listing"] = True
        saved = client.put(
            f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["supports_model_listing"] is True
        _run_model_sync(client, admin_headers, site_ids=[site_id])
        assert requests
        assert _stored_models(client, admin_headers) == set()
    finally:
        run_async(upstream.aclose())


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("^gpt-4.*", {"gpt-4", "gpt-4o", "gpt-4o-mini"}),
        ("gpt-4", {"gpt-4"}),
        ("claude-3.5-sonnet", {"claude-3.5-sonnet"}),
        (
            "*",
            {
                "gpt-4",
                "gpt-4o",
                "gpt-4o-mini",
                "claude-3.5-sonnet",
                "claude-3x5-sonnet",
            },
        ),
        ("^none$", set()),
        (
            "\n".join(f"private-{index}" for index in range(80)),
            {f"private-{index}" for index in range(80)},
        ),
    ],
)
def test_model_rules_resolve_to_concrete_names(
    client, admin_headers, monkeypatch, pattern, expected
):
    async def fetch(_channel):
        return [
            "gpt-4",
            "gpt-4o",
            "gpt-4o-mini",
            "claude-3.5-sonnet",
            "claude-3x5-sonnet",
        ]

    _patch_upstream_models(monkeypatch, fetch)
    response = client.post(
        "/api/admin/site-model-discoveries",
        headers=admin_headers,
        json={
            "base_url": "https://upstream.example/v1",
            "credentials": _sync_site_payload()["credentials"],
            "credential_ids": ["cred-a"],
            "model_pattern": pattern,
        },
    )
    assert response.status_code == 200, response.text
    assert {item["model_name"] for item in response.json()} == expected
    assert client.get("/api/admin/sites", headers=admin_headers).json() == []


def test_model_sync_preserves_selected_protocols(client, admin_headers, monkeypatch):
    payload = _sync_site_payload(
        models=[
            _model("gpt-5-codex", protocol="openai_chat"),
            _model("text-embedding-3-small", protocol="openai_embedding"),
            _model("claude-sonnet-4-5", protocol="anthropic"),
        ]
    )
    site_id = _create_sync_site(client, admin_headers, payload)

    async def fetch(_channel):
        return ["gpt-5-codex", "text-embedding-3-small", "claude-sonnet-4-5", "gpt-new"]

    _patch_upstream_models(monkeypatch, fetch)
    _run_model_sync(client, admin_headers, site_ids=[site_id])
    site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    assert {
        (model["model_name"], model["protocol"])
        for model in site["protocols"][0]["models"]
    } == {
        (model["model_name"], model["protocol"])
        for model in payload["protocols"][0]["models"]
    }


@pytest.mark.parametrize("china_mode", ["shared", "owned", "absent"])
def test_multi_url_models_keep_each_source_through_save_and_sync(
    client,
    admin_headers,
    monkeypatch,
    china_mode,
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload()
    payload["credentials"] = payload["credentials"][:1]
    payload["base_urls"] = [
        {"id": "main", "kind": "default", "url": "https://main.example/v1"},
        {"id": "china", "kind": "china", "url": "https://china.example/v1"},
        {"id": "claude", "kind": "anthropic", "url": "https://claude.example/v1"},
    ]
    payload["protocols"] = [
        {
            "id": "pc-main",
            "base_url_id": "main",
            "protocols": ["openai_chat", "anthropic"],
            "models": [
                _model("gpt-4o"),
                _model("claude-sonnet-4-5", protocol="anthropic"),
            ],
        },
        {
            "id": "pc-china",
            "base_url_id": "china",
            "protocols": ["openai_chat"],
            "models": [_model("gpt-4o")],
        },
        {
            "id": "pc-claude",
            "base_url_id": "claude",
            "protocols": ["anthropic"],
            "models": [_model("claude-sonnet-4-5", protocol="anthropic")],
        },
    ]
    if china_mode == "owned":
        payload["credentials"].append(
            {
                "id": "cred-china",
                "name": "china-key",
                "api_key": "secret-china",
                "base_url_id": "china",
            }
        )
        payload["protocols"][1]["models"][0]["credential_id"] = "cred-china"
    elif china_mode == "absent":
        payload["base_urls"] = [
            url for url in payload["base_urls"] if url["id"] != "china"
        ]
        payload["protocols"] = [
            config
            for config in payload["protocols"]
            if config["base_url_id"] != "china"
        ]
    site_id = _create_sync_site(client, admin_headers, payload)
    fetched: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        fetched.append(request.url.host)
        if request.url.host == "claude.example":
            return httpx.Response(200, json={"data": [{"id": "claude-sonnet-4-5"}]})
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "gpt-4o", "supported_endpoint_types": ["openai"]},
                    {
                        "id": "claude-sonnet-4-5",
                        "supported_endpoint_types": ["anthropic"],
                    },
                    {"id": "text-embedding-3-small"},
                ]
            },
        )

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)

    def stored() -> dict[str, set[tuple[str, str]]]:
        site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
        return {
            config["base_url_id"]: {
                (model["model_name"], model["protocol"]) for model in config["models"]
            }
            for config in site["protocols"]
        }

    try:
        expected = {
            "main": {("gpt-4o", "openai_chat"), ("claude-sonnet-4-5", "anthropic")},
            "claude": {("claude-sonnet-4-5", "anthropic")},
        }
        if china_mode != "absent":
            expected["china"] = {("gpt-4o", "openai_chat")}
        assert stored() == expected
        for _ in range(2):
            result = _run_model_sync(client, admin_headers, site_ids=[site_id])
            assert {item["status"] for item in result["items"]} <= {
                "updated",
                "unchanged",
            }
            assert stored() == expected
        assert fetched.count("china.example") == (0 if china_mode == "absent" else 2)
        assert fetched.count("main.example") == 2
        assert fetched.count("claude.example") == 2
        groups = client.post(
            "/api/admin/model-group-candidates",
            headers=admin_headers,
            json={"items": []},
        )
        assert groups.status_code == 200, groups.text
        expected_names = [
            "claude-sonnet-4-5",
            "gpt-4o",
        ]
        if china_mode == "owned":
            expected_names.append("gpt-4o")
        assert sorted(
            item["model_name"] for item in groups.json()["candidates"]
        ) == sorted(expected_names)
        update = client.put(
            f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
        )
        assert update.status_code == 200, update.text
        assert sum(len(models) for models in stored().values()) == (
            3 if china_mode == "absent" else 4
        )
    finally:
        run_async(upstream.aclose())


def test_protocol_endpoint_preserves_both_model_sources_through_save_and_sync(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    payload = _sync_site_payload()
    payload["credentials"] = payload["credentials"][:1]
    payload["base_urls"] = [
        {"id": "main", "kind": "default", "url": "https://main.example/v1"},
        {
            "id": "protocol",
            "kind": "protocol",
            "url": "https://protocol.example/v1",
        },
    ]
    payload["protocols"] = [
        {
            "id": "pc-main",
            "base_url_id": "main",
            "protocols": ["openai_chat"],
            "models": [_model("shared-model")],
        },
        {
            "id": "pc-protocol",
            "base_url_id": "protocol",
            "protocols": ["openai_chat"],
            "models": [_model("shared-model")],
        },
    ]
    site_id = _create_sync_site(client, admin_headers, payload)

    def stored() -> dict[str, set[tuple[str, str]]]:
        site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
        return {
            config["base_url_id"]: {
                (model["model_name"], model["protocol"]) for model in config["models"]
            }
            for config in site["protocols"]
        }

    assert stored() == {
        "main": {("shared-model", "openai_chat")},
        "protocol": {("shared-model", "openai_chat")},
    }

    async def fake_fetch(_channel: Any) -> list[str]:
        return ["shared-model"]

    _patch_upstream_models(monkeypatch, fake_fetch)

    result = _run_model_sync(client, admin_headers, site_ids=[site_id])

    assert {item["status"] for item in result["items"]} <= {"updated", "unchanged"}
    assert stored() == {
        "main": {("shared-model", "openai_chat")},
        "protocol": {("shared-model", "openai_chat")},
    }


def test_channel_model_sync_keeps_same_name_targets_for_distinct_protocols(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    payload = _sync_site_payload()
    payload["credentials"] = payload["credentials"][:1]
    payload["base_urls"] = [
        {"id": "main", "kind": "default", "url": "https://main.example/v1"},
        {
            "id": "anthropic",
            "kind": "anthropic",
            "url": "https://anthropic.example/v1",
        },
    ]
    payload["protocols"] = [
        {
            "id": "pc-main",
            "base_url_id": "main",
            "protocols": ["openai_chat"],
            "models": [
                _model("shared-model"),
                _model("shared-model", protocol="openai_responses"),
            ],
        },
        {
            "id": "pc-anthropic",
            "base_url_id": "anthropic",
            "protocols": ["anthropic"],
            "models": [_model("shared-model", protocol="anthropic")],
        },
    ]
    site_id = _create_sync_site(client, admin_headers, payload)

    async def fake_fetch(_channel: Any) -> list[str]:
        return ["shared-model"]

    _patch_upstream_models(monkeypatch, fake_fetch)

    result = _run_model_sync(client, admin_headers, site_ids=[site_id])
    site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    stored = {
        config["base_url_id"]: {
            (model["model_name"], model["protocol"]) for model in config["models"]
        }
        for config in site["protocols"]
    }

    assert all(not item["missing"] for item in result["items"])
    assert stored == {
        "main": {("shared-model", "openai_chat"), ("shared-model", "openai_responses")},
        "anthropic": {("shared-model", "anthropic")},
    }


def test_channel_model_sync_deletes_models_that_leave_the_catalog(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    _create_sync_site(
        client,
        admin_headers,
        _sync_site_payload(
            models=[
                _model(name, credential_id=credential_id)
                for credential_id in ("cred-a", "cred-b")
                for name in ("gpt-4o", "gpt-4o-mini")
            ],
        ),
    )
    upstream_models = {
        "secret-a": ["gpt-4o", "gpt-4o-mini"],
        "secret-b": ["gpt-4o", "gpt-4o-mini"],
    }
    unavailable_keys: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        key = (
            request.headers.get("authorization", "").removeprefix("Bearer ")
            or request.headers.get("x-api-key")
            or request.headers.get("x-goog-api-key")
        )
        if key in unavailable_keys:
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        return httpx.Response(
            200, json={"data": [{"id": name} for name in upstream_models[key]]}
        )

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        _run_model_sync(client, admin_headers)
        groups = client.get("/api/admin/model-groups", headers=admin_headers).json()
        manual_group = next(group for group in groups if group["name"] == "gpt-4o-mini")
        saved = client.put(
            f"/api/admin/model-groups/{manual_group['id']}",
            headers=admin_headers,
            json={
                "items": [
                    {
                        field: item[field]
                        for field in ("channel_id", "credential_id", "model_name")
                    }
                    for item in manual_group["items"]
                ]
            },
        )
        assert saved.status_code == 200, saved.text
        assert {item["source"] for item in saved.json()["items"]} == {"manual"}

        unavailable_keys.add("secret-a")
        failed = _run_model_sync(client, admin_headers)
        assert {
            (item["credential_id"], item["status"]) for item in failed["items"]
        } == {
            ("cred-a", "failed"),
            ("cred-b", "unchanged"),
        }
        assert failed["groups"]["removed"] == []
        kept = client.get(
            f"/api/admin/model-groups/{manual_group['id']}", headers=admin_headers
        ).json()
        assert {item["credential_id"] for item in kept["items"]} == {"cred-a", "cred-b"}

        unavailable_keys.clear()
        upstream_models["secret-a"].clear()
        result = _run_model_sync(client, admin_headers)

        assert {
            (item["credential_id"], tuple(item["missing"])) for item in result["items"]
        } == {("cred-a", ("gpt-4o", "gpt-4o-mini")), ("cred-b", ())}
        assert _stored_models(client, admin_headers) == {
            ("cred-b", "gpt-4o"),
            ("cred-b", "gpt-4o-mini"),
        }
        groups = client.get("/api/admin/model-groups", headers=admin_headers).json()
        assert {
            (group["name"], item["credential_id"], item["model_name"], item["state"])
            for group in groups
            for item in group["items"]
        } == {
            ("gpt-4o", "cred-b", "gpt-4o", "ready"),
            ("gpt-4o", "cred-b", "gpt-4o-mini", "ready"),
            ("gpt-4o-mini", "cred-b", "gpt-4o-mini", "ready"),
        }
        assert {
            (
                item["group_name"],
                item["credential_id"],
                item["model_name"],
                item["source"],
            )
            for item in result["groups"]["removed"]
        } == {
            ("gpt-4o", "cred-a", "gpt-4o", "placement"),
            ("gpt-4o", "cred-a", "gpt-4o-mini", "placement"),
            ("gpt-4o-mini", "cred-a", "gpt-4o-mini", "manual"),
        }
        repeated = _run_model_sync(client, admin_headers)
        assert {item["status"] for item in repeated["items"]} == {"unchanged"}
        assert repeated["groups"]["removed"] == []
    finally:
        run_async(upstream.aclose())


def test_channel_model_sync_keeps_admin_settings_on_existing_rows(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _create_sync_site(
        client,
        admin_headers,
        _sync_site_payload(
            models=[_model("gpt-4o", enabled=False, context_window=64000)],
        ),
    )

    async def fake_fetch(_channel: Any) -> list[str]:
        return ["gpt-4o"]

    _patch_upstream_models(monkeypatch, fake_fetch)
    _run_model_sync(client, admin_headers)

    site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    model = next(
        item
        for item in site["protocols"][0]["models"]
        if item["model_name"] == "gpt-4o"
    )

    assert model["enabled"] is False
    assert model["context_window"] == 64000


def test_channel_model_sync_keeps_each_keys_selection(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _create_sync_site(
        client,
        admin_headers,
        _sync_site_payload(
            models=[_model("gpt-4o"), _model("claude-3-opus", credential_id="cred-b")]
        ),
    )

    async def fake_fetch(_channel: Any) -> list[str]:
        return ["gpt-4o", "claude-3-opus"]

    _patch_upstream_models(monkeypatch, fake_fetch)

    _run_model_sync(client, admin_headers)

    assert _stored_models(client, admin_headers) == {
        ("cred-a", "gpt-4o"),
        ("cred-b", "claude-3-opus"),
    }


def test_channel_model_sync_can_limit_the_credential_scope(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    _create_sync_site(
        client,
        admin_headers,
        _sync_site_payload(
            models=[
                _model("old-a", credential_id="cred-a"),
                _model("old-b", credential_id="cred-b"),
            ],
        ),
    )

    async def fake_fetch(_channel: Any) -> list[str]:
        return ["new-model"]

    _patch_upstream_models(monkeypatch, fake_fetch)

    site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    site_id = site["id"]
    result = _run_model_sync(
        client,
        admin_headers,
        site_ids=[site_id],
        credential_ids=["cred-a"],
    )

    assert [item["credential_id"] for item in result["items"]] == ["cred-a"]
    assert _stored_models(client, admin_headers) == {
        ("cred-b", "old-b"),
    }


def test_model_rules_preview_save_and_sync_explicit_names(
    client, admin_headers, monkeypatch
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload(models=[_model("other-key", credential_id="cred-b")])
    site_id = _create_sync_site(client, admin_headers, payload)
    pattern = "private.v1\nclaude-private\nprivate.v1"
    upstream_names = ["gpt-kept", "gpt-retired", "unmatched"]
    requests: list[httpx.Request] = []
    upstream_available = True

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if not upstream_available:
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        return httpx.Response(
            200, json={"data": [{"id": name} for name in upstream_names]}
        )

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)

    def preview():
        return client.post(
            "/api/admin/site-model-discoveries",
            headers=admin_headers,
            json={
                "base_url": payload["base_urls"][0]["url"],
                "credentials": payload["credentials"],
                "credential_ids": ["cred-a"],
                "model_pattern": pattern,
            },
        )

    def save_models(items):
        payload["protocols"][0]["models"] = [
            _model("other-key", credential_id="cred-b"),
            *[
                _model(
                    item["model_name"],
                    protocol=item["protocol"],
                    enabled=item["model_name"] != "gpt-kept",
                    context_window=64000 if item["model_name"] == "gpt-kept" else None,
                )
                for item in items
            ],
        ]
        saved = client.put(
            f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
        )
        assert saved.status_code == 200, saved.text
        assert all("model_pattern" not in key for key in saved.json()["credentials"])

    try:
        response = preview()
        assert response.status_code == 200, response.text
        assert {(item["model_name"], item["protocol"]) for item in response.json()} == {
            ("private.v1", "openai_responses"),
            ("claude-private", "openai_responses"),
        }
        assert _stored_models(client, admin_headers) == {("cred-b", "other-key")}
        save_models(response.json())
        assert requests == []
        explicit_models = {
            ("cred-a", "private.v1"),
            ("cred-a", "claude-private"),
            ("cred-b", "other-key"),
        }
        assert _stored_models(client, admin_headers) == explicit_models

        pattern += "\n(?i)^gpt-.*"
        response = preview()
        assert response.status_code == 200, response.text
        assert {item["model_name"] for item in response.json()} == {
            "private.v1",
            "claude-private",
            "gpt-kept",
            "gpt-retired",
        }
        save_models(response.json())
        upstream_names.append("gpt-new")
        _run_model_sync(
            client, admin_headers, site_ids=[site_id], credential_ids=["cred-a"]
        )
        expected = {
            ("cred-b", "other-key"),
            ("cred-a", "gpt-kept"),
            ("cred-a", "gpt-retired"),
        }
        assert _stored_models(client, admin_headers) == expected
        site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
        kept = next(
            model
            for model in site["protocols"][0]["models"]
            if model["model_name"] == "gpt-kept"
        )
        assert (kept["enabled"], kept["context_window"]) == (False, 64000)

        upstream_available = False
        assert preview().status_code == 502
        result = _run_model_sync(
            client, admin_headers, site_ids=[site_id], credential_ids=["cred-a"]
        )
        assert {item["status"] for item in result["items"]} == {"failed"}
        assert _stored_models(client, admin_headers) == expected

        upstream_available = True
        upstream_names.clear()
        _run_model_sync(
            client, admin_headers, site_ids=[site_id], credential_ids=["cred-a"]
        )
        assert _stored_models(client, admin_headers) == {("cred-b", "other-key")}
    finally:
        run_async(upstream.aclose())


@pytest.mark.parametrize("pattern", ["(", "private.v1\n("])
def test_model_discovery_rejects_an_invalid_model_pattern(
    client, admin_headers, pattern
) -> None:
    response = client.post(
        "/api/admin/site-model-discoveries",
        headers=admin_headers,
        json={
            "base_url": "https://upstream.example/v1",
            "credentials": _sync_site_payload()["credentials"],
            "credential_ids": ["cred-a"],
            "model_pattern": pattern,
        },
    )

    assert response.status_code == 422, response.text
    assert "Invalid model pattern" in response.text


@pytest.mark.parametrize(
    "catalog_mode",
    [
        "upstream-error",
        "error-envelope",
        "failed-envelope",
        "invalid-list",
        "invalid-entry",
        "empty",
    ],
)
def test_channel_model_sync_handles_each_key_catalog_independently(
    client,
    admin_headers,
    monkeypatch,
    catalog_mode: str,
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload(
        models=[
            _model("gpt-4o", credential_id="cred-a"),
            _model("gpt-4o", credential_id="cred-b"),
        ],
    )
    _create_sync_site(client, admin_headers, payload)

    async def handler(request: httpx.Request) -> httpx.Response:
        if (
            request.headers.get("authorization", "").removeprefix("Bearer ")
            or request.headers.get("x-api-key")
            or request.headers.get("x-goog-api-key")
        ) != payload["credentials"][0]["api_key"]:
            return httpx.Response(200, json={"data": [{"id": "gpt-4o"}]})
        if catalog_mode == "upstream-error":
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        if catalog_mode == "error-envelope":
            return httpx.Response(
                200, json={"error": {"message": "failed"}, "data": []}
            )
        if catalog_mode == "failed-envelope":
            return httpx.Response(200, json={"success": False, "data": []})
        if catalog_mode == "invalid-list":
            return httpx.Response(200, json={"data": {}})
        if catalog_mode == "invalid-entry":
            return httpx.Response(200, json={"data": [{}]})
        return httpx.Response(200, json={"data": []})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        result = _run_model_sync(client, admin_headers)
    finally:
        run_async(upstream.aclose())

    assert {(item["credential_id"], item["status"]) for item in result["items"]} == {
        ("cred-a", "updated" if catalog_mode == "empty" else "failed"),
        ("cred-b", "unchanged"),
    }
    expected = {("cred-b", "gpt-4o")}
    if catalog_mode != "empty":
        expected.add(("cred-a", "gpt-4o"))
    assert _stored_models(client, admin_headers) == expected
    groups = client.get("/api/admin/model-groups", headers=admin_headers).json()
    group = next(group for group in groups if group["name"] == "gpt-4o")
    assert {item["credential_id"] for item in group["items"]} == {
        credential_id for credential_id, _ in expected
    }


@pytest.mark.parametrize(
    ("site_fields", "is_site_disabled", "sync_request"),
    [
        pytest.param({}, True, {}, id="site-disabled"),
        pytest.param({}, False, {"site_ids": ["other-site"]}, id="not-requested"),
    ],
)
def test_channel_model_sync_skips_sites_outside_its_scope(
    client,
    admin_headers,
    monkeypatch,
    site_fields: dict[str, Any],
    is_site_disabled: bool,
    sync_request: dict[str, Any],
) -> None:
    site_id = _create_sync_site(
        client, admin_headers, _sync_site_payload(**site_fields)
    )
    if is_site_disabled:
        disable_response = client.put(
            f"/api/admin/sites/{site_id}/enabled",
            headers=admin_headers,
            json={"enabled": False},
        )
        assert disable_response.status_code == 200, disable_response.text

    async def fail_fetch(_channel: Any) -> list[str]:
        raise AssertionError("skipped sites must not trigger model discovery")

    _patch_upstream_models(monkeypatch, fail_fetch)

    result = _run_model_sync(client, admin_headers, **sync_request)

    assert result["items"] == []


def test_site_rejects_duplicate_models(
    client,
    admin_headers,
) -> None:
    payload = _sync_site_payload(models=[_model("gpt-4o")])
    payload["protocols"][0]["models"].append(_model("gpt-4o"))

    response = client.post("/api/admin/sites", headers=admin_headers, json=payload)

    assert_error(response, 400, "Duplicate model in protocol config")


def test_old_backup_rules_are_discarded_and_saved_models_survive(client, admin_headers):
    site_id = _create_sync_site(
        client,
        admin_headers,
        _sync_site_payload(models=[_model("private.v1")], supports_model_listing=False),
    )
    exported = client.get("/api/admin/backups/export", headers=admin_headers)
    assert exported.status_code == 200, exported.text
    bundle = exported.json()
    assert all("model_pattern" not in key for key in bundle["sites"][0]["credentials"])
    bundle["sites"][0]["credentials"][0]["model_pattern"] = "private.v1\n^gpt-.*"
    response = client.delete(f"/api/admin/sites/{site_id}", headers=admin_headers)
    assert response.status_code == 204
    imported = client.post(
        "/api/admin/backups/import",
        headers=admin_headers,
        files={"file": ("backup.json", json.dumps(bundle), "application/json")},
    )
    assert imported.status_code == 200, imported.text
    assert _stored_models(client, admin_headers) == {("cred-a", "private.v1")}
    assert (
        client.get("/api/admin/sites", headers=admin_headers).json()[0][
            "supports_model_listing"
        ]
        is False
    )
    exported = client.get("/api/admin/backups/export", headers=admin_headers)
    assert all(
        "model_pattern" not in key for key in exported.json()["sites"][0]["credentials"]
    )
    del bundle["sites"][0]["supports_model_listing"]
    imported = client.post(
        "/api/admin/backups/import",
        headers=admin_headers,
        files={"file": ("legacy.json", json.dumps(bundle), "application/json")},
    )
    assert imported.status_code == 200, imported.text
    assert (
        client.get("/api/admin/sites", headers=admin_headers).json()[0][
            "supports_model_listing"
        ]
        is True
    )


def test_sync_removes_group_members_when_models_leave_the_catalog(
    client, admin_headers, monkeypatch
):
    _create_sync_site(
        client, admin_headers, _sync_site_payload(models=[_model("gpt-4o")])
    )
    groups = client.get("/api/admin/model-groups", headers=admin_headers).json()
    group = groups[0]
    response = client.put(
        f"/api/admin/model-groups/{group['id']}",
        headers=admin_headers,
        json={
            "name": group["name"],
            "items": [
                {
                    "channel_id": item["channel_id"],
                    "credential_id": item["credential_id"],
                    "model_name": item["model_name"],
                }
                for item in group["items"]
            ],
        },
    )
    assert response.status_code == 200, response.text

    async def fetch(_channel):
        return []

    _patch_upstream_models(monkeypatch, fetch)
    result = _run_model_sync(client, admin_headers)
    assert _stored_models(client, admin_headers) == set()
    assert len(result["groups"]["removed"]) == 1
    group = client.get("/api/admin/model-groups", headers=admin_headers).json()[0]
    assert (group["name"], group["items"]) == ("gpt-4o", [])


def test_credential_address_scopes_keep_sources_and_restrict_requests(
    client, admin_headers, monkeypatch, create_gateway_key
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream
    import lens_backend.service.tasks.model_discovery as discovery
    from conftest import gateway_headers

    payload = {
        "name": "Scoped keys",
        "base_urls": [
            {"id": "main", "kind": "default", "url": "https://main.example/v1"},
            {"id": "claude", "kind": "anthropic", "url": "https://claude.example/v1"},
        ],
        "credentials": [
            {"id": "cred-a", "name": "A", "api_key": "test-a", "base_url_ids": None},
            {
                "id": "cred-b",
                "name": "B",
                "api_key": "test-b",
                "base_url_ids": ["claude", "claude"],
            },
        ],
        "protocols": [
            {"id": "pc-main", "base_url_id": "main", "models": []},
            {"id": "pc-claude", "base_url_id": "claude", "models": []},
        ],
    }
    calls: list[tuple[str, str]] = []

    def listing(request: httpx.Request) -> httpx.Response:
        key = (
            request.headers.get("authorization", "").removeprefix("Bearer ")
            or request.headers["x-api-key"]
        )
        calls.append((request.url.host, key))
        return httpx.Response(200, json={"data": [{"id": "scope-model"}]})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(listing))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        for config, address in zip(
            payload["protocols"], payload["base_urls"], strict=True
        ):
            allowed = [
                key
                for key in payload["credentials"]
                if key["base_url_ids"] is None or address["id"] in key["base_url_ids"]
            ]
            response = client.post(
                "/api/admin/site-model-discoveries",
                headers=admin_headers,
                json={
                    "base_url_id": address["id"],
                    "base_url": address["url"],
                    "endpoint_kind": address["kind"],
                    "credentials": allowed,
                    "credential_ids": [key["id"] for key in allowed],
                },
            )
            assert response.status_code == 200, response.text
            config["models"] = [
                {key: model[key] for key in ("credential_id", "model_name", "protocol")}
                for model in response.json()
            ]
        assert calls == [
            ("main.example", "test-a"),
            ("claude.example", "test-a"),
            ("claude.example", "test-b"),
        ]
        denied = client.post(
            "/api/admin/site-model-discoveries",
            headers=admin_headers,
            json={
                "base_url_id": "main",
                "base_url": payload["base_urls"][0]["url"],
                "credentials": [payload["credentials"][1]],
                "credential_ids": ["cred-b"],
            },
        )
        assert denied.status_code == 400
        assert len(calls) == 3
    finally:
        run_async(upstream.aclose())

    site_id = _create_sync_site(client, admin_headers, payload)
    site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    assert site["credentials"][1]["base_url_ids"] == ["claude"]
    assert {
        config["base_url_id"]: config["credential_ids"] for config in site["protocols"]
    } == {
        "main": ["cred-a"],
        "claude": ["cred-a", "cred-b"],
    }
    assert sum(len(config["models"]) for config in site["protocols"]) == 3
    group = client.get("/api/admin/model-groups", headers=admin_headers).json()[0]
    assert {item["credential_id"] for item in group["items"]} == {"cred-a", "cred-b"}
    assert (
        client.put(
            f"/api/admin/model-groups/{group['id']}",
            headers=admin_headers,
            json={"strategy": "round_robin"},
        ).status_code
        == 200
    )
    routed: list[tuple[str, str]] = []

    async def send(_client, request, *, stream, body_bytes):
        url = httpx.URL(request.url)
        routed.append((url.host, request.headers["x-api-key"]))
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "id": "msg-scope",
                "type": "message",
                "role": "assistant",
                "model": "scope-model",
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    headers = gateway_headers(create_gateway_key())
    for _ in range(4):
        response = client.post(
            "/v1/messages",
            headers=headers,
            json={
                "model": "scope-model",
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 16,
            },
        )
        assert response.status_code == 200, response.text
    assert routed.count(("claude.example", "test-a")) == 2
    assert routed.count(("claude.example", "test-b")) == 2

    bundle = client.get("/api/admin/backups/export", headers=admin_headers).json()
    response = client.post(
        "/api/admin/backups/import",
        headers=admin_headers,
        files={"file": ("scopes.json", json.dumps(bundle), "application/json")},
    )
    assert response.status_code == 200, response.text
    restored = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    assert restored["credentials"] == site["credentials"]
    assert restored["protocols"] == site["protocols"]

    legacy = json.loads(json.dumps(bundle))
    legacy_site = legacy["sites"][0]
    for credential in legacy_site["credentials"]:
        credential.pop("base_url_ids")
        credential["base_url_id"] = "" if credential["id"] == "cred-a" else "claude"
    for config in legacy_site["protocols"]:
        if config["base_url_id"] == "claude":
            config["models"] = [
                model
                for model in config["models"]
                if model["credential_id"] == "cred-b"
            ]
    for group in legacy["groups"]:
        group["items"] = [
            item
            for item in group["items"]
            if not (
                item["credential_id"] == "cred-a"
                and item["channel_id"].startswith("pc-claude_")
            )
        ]
    response = client.post(
        "/api/admin/backups/import",
        headers=admin_headers,
        files={"file": ("legacy-scopes.json", json.dumps(legacy), "application/json")},
    )
    assert response.status_code == 200, response.text
    legacy_restored = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    assert [
        (key["id"], key["base_url_ids"]) for key in legacy_restored["credentials"]
    ] == [
        ("cred-a", ["main"]),
        ("cred-b", ["claude"]),
    ]

    response = client.post(
        "/api/admin/backups/import",
        headers=admin_headers,
        files={"file": ("scopes.json", json.dumps(bundle), "application/json")},
    )
    assert response.status_code == 200, response.text

    payload["base_urls"] = payload["base_urls"][:1]
    payload["protocols"] = payload["protocols"][:1]
    payload["credentials"][1]["base_url_ids"] = []
    response = client.put(
        f"/api/admin/sites/{site_id}", headers=admin_headers, json=payload
    )
    assert response.status_code == 200, response.text
    assert [
        (key["id"], key["base_url_ids"]) for key in response.json()["credentials"]
    ] == [
        ("cred-a", None),
        ("cred-b", []),
    ]
    assert response.json()["protocols"][0]["credential_ids"] == ["cred-a"]
    group = client.get("/api/admin/model-groups", headers=admin_headers).json()[0]
    assert {item["credential_id"] for item in group["items"]} == {"cred-a"}


def test_detect_site_model_protocols_stops_after_first_successful_responses_probe(
    client, admin_headers, monkeypatch
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/v1/responses":
            return httpx.Response(
                200,
                json={
                    "id": "resp_test",
                    "object": "response",
                    "status": "completed",
                    "output": [
                        {
                            "id": "msg_test",
                            "type": "message",
                            "status": "completed",
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "ok",
                                }
                            ],
                        }
                    ],
                },
            )
        return _json_error(500, "Unexpected fallback probe")

    response = _post_protocol_detection(
        client,
        admin_headers,
        monkeypatch,
        handler,
        ["generic-model"],
        supports_model_listing=False,
    )

    assert response.status_code == 200, response.text
    assert response.json() == [_detected_entry("generic-model", "openai_responses")]
    assert calls == ["/v1/responses"]


@pytest.mark.parametrize("use_catalog", [False, True])
def test_model_sync_keeps_address_catalogs_and_reuses_only_allowed_listing(
    client, admin_headers, monkeypatch, use_catalog
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = {
        "name": "Address catalogs",
        "base_urls": [
            {"id": "main", "kind": "default", "url": "https://main.example/v1"},
            {"id": "a", "kind": "anthropic", "url": "https://a.example/v1"},
            {"id": "b", "kind": "anthropic", "url": "https://b.example/v1"},
            {"id": "list", "kind": "models", "url": "https://list.example/catalog"},
        ],
        "credentials": [
            {
                "id": "cred-a",
                "name": "A",
                "api_key": "test-a",
                "base_url_ids": None if use_catalog else ["main", "a", "b"],
            },
            {
                "id": "cred-b",
                "name": "B",
                "api_key": "test-b",
                "base_url_ids": ["b"],
            },
        ],
        "protocols": [
            {"id": "pc-main", "base_url_id": "main", "models": []},
            {"id": "pc-a", "base_url_id": "a", "models": []},
            {"id": "pc-b", "base_url_id": "b", "models": []},
        ],
    }
    if use_catalog:
        payload["protocols"][0]["models"] = [
            _model("multi"),
            _model("multi", protocol="anthropic"),
            _model("chat-only"),
        ]
        payload["protocols"][1]["models"] = [_model("multi", protocol="anthropic")]
        payload["protocols"][2]["models"] = [_model("multi", protocol="anthropic")]
    else:
        for config, name in zip(
            payload["protocols"],
            ["main.example", "a.example", "b.example"],
            strict=True,
        ):
            config["models"] = [
                _model(
                    name,
                    protocol="openai_chat" if name == "main.example" else "anthropic",
                )
            ]
    payload["protocols"][2]["models"].append(
        _model("b.example", credential_id="cred-b", protocol="anthropic")
    )
    site_id = _create_sync_site(client, admin_headers, payload)
    failed = False
    seen: list[tuple[str, str, str]] = []

    def listing(request: httpx.Request) -> httpx.Response:
        key = (
            request.headers.get("authorization", "").removeprefix("Bearer ")
            or request.headers.get("x-api-key")
            or request.headers.get("x-goog-api-key")
        )
        seen.append((request.url.host, request.url.path, key))
        if failed and (
            request.url.host == "list.example" or request.url.host == "a.example"
        ):
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        if request.url.host == "list.example":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "multi",
                            "supported_endpoints": [
                                "/v1/chat/completions",
                                "/v1/messages",
                            ],
                        },
                        {
                            "id": "chat-only",
                            "supported_endpoints": ["/v1/chat/completions"],
                        },
                    ]
                },
            )
        return httpx.Response(
            200, json={"data": [{"id": request.url.host + ("-next" if failed else "")}]}
        )

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(listing))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        run = _run_model_sync(client, admin_headers, site_ids=[site_id])
        assert all(item["status"] == "unchanged" for item in run["items"])
        first = client.get("/api/admin/sites", headers=admin_headers).json()[0]
        records = {
            config["base_url_id"]: {
                (model["credential_id"], model["model_name"], model["protocol"])
                for model in config["models"]
            }
            for config in first["protocols"]
        }
        if use_catalog:
            assert seen.count(("list.example", "/catalog", "test-a")) == 1
            assert ("cred-a", "chat-only", "anthropic") not in records["a"]
            assert records["a"] == {("cred-a", "multi", "anthropic")}
            assert records["main"] == {
                ("cred-a", "multi", "openai_chat"),
                ("cred-a", "multi", "anthropic"),
                ("cred-a", "chat-only", "openai_chat"),
            }
        else:
            assert {host for host, _, _ in seen} == {
                "main.example",
                "a.example",
                "b.example",
            }
            assert records["a"] == {("cred-a", "a.example", "anthropic")}
            assert records["b"] == {
                ("cred-a", "b.example", "anthropic"),
                ("cred-b", "b.example", "anthropic"),
            }
        assert ("list.example", "/catalog", "test-b") not in seen

        failed = True
        seen.clear()
        run = _run_model_sync(client, admin_headers, site_ids=[site_id])
        assert any(item["status"] == "failed" for item in run["items"])
        second = client.get("/api/admin/sites", headers=admin_headers).json()[0]
        after = {config["base_url_id"]: config for config in second["protocols"]}
        before = {config["base_url_id"]: config for config in first["protocols"]}
        assert after["a"]["models"] == before["a"]["models"]
        if use_catalog:
            assert after["main"]["models"] == before["main"]["models"]
            assert {
                model["model_name"]
                for model in after["b"]["models"]
                if model["credential_id"] == "cred-a"
            } == {"multi"}
            assert sum(host == "list.example" for host, _, _ in seen) == 3
        assert {
            model["model_name"]
            for model in after["b"]["models"]
            if model["credential_id"] == "cred-b"
        } == set()
    finally:
        run_async(upstream.aclose())


@pytest.mark.parametrize(
    ("protocol", "upstream_body"),
    [
        pytest.param(
            "gemini",
            {"models": [{"name": "models/kept"}], "nextPageToken": None},
            id="gemini-null-token",
        ),
        pytest.param(
            "openai_chat",
            {"data": [{"id": "kept"}], "has_more": None},
            id="openai-null-has-more",
        ),
        pytest.param(
            "anthropic",
            {"data": [{"id": "kept"}], "has_more": None},
            id="anthropic-null-has-more",
        ),
    ],
)
def test_model_sync_handles_null_pagination_fields(
    client, admin_headers, monkeypatch, protocol: str, upstream_body: dict[str, Any]
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload(
        models=[_model(name, protocol=protocol) for name in ("kept", "retired")]
    )
    payload["credentials"] = payload["credentials"][:1]
    payload["base_urls"][0]["kind"] = (
        "default" if protocol == "openai_chat" else protocol
    )
    payload["protocols"][0]["protocols"] = [protocol]
    site_id = _create_sync_site(client, admin_headers, payload)

    upstream = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json=upstream_body)
        )
    )
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        result = _run_model_sync(client, admin_headers, site_ids=[site_id])
    finally:
        run_async(upstream.aclose())

    assert result["items"][0]["status"] == "updated"
    assert result["items"][0]["missing"] == ["retired"]
    assert _stored_models(client, admin_headers) == {("cred-a", "kept")}


@pytest.mark.parametrize(
    ("endpoint_kind", "protocol"),
    [("anthropic", "anthropic"), ("gemini", "gemini")],
)
def test_model_sync_pinned_native_endpoint_falls_back_to_openai_catalog(
    client, admin_headers, monkeypatch, endpoint_kind: str, protocol: str
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload(
        models=[_model(name, protocol=protocol) for name in ("kept", "retired")]
    )
    payload["credentials"] = payload["credentials"][:1]
    payload["base_urls"][0] = {
        "id": "base-1",
        "url": "https://relay.example/v1",
        "kind": endpoint_kind,
    }
    payload["protocols"][0]["protocols"] = [protocol]
    site_id = _create_sync_site(client, admin_headers, payload)

    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") == "Bearer secret-a":
            seen_auth.append("bearer")
            return httpx.Response(200, json={"data": [{"id": "kept"}]})
        seen_auth.append("native")
        return httpx.Response(404, json={"error": {"message": "not found"}})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        result = _run_model_sync(client, admin_headers, site_ids=[site_id])
    finally:
        run_async(upstream.aclose())

    assert seen_auth == ["native", "bearer"]
    assert result["items"][0]["status"] == "updated"
    assert result["items"][0]["missing"] == ["retired"]
    site = client.get("/api/admin/sites", headers=admin_headers).json()[0]
    assert [
        (model["model_name"], model["protocol"])
        for model in site["protocols"][0]["models"]
    ] == [("kept", protocol)]


def test_model_sync_models_endpoint_with_root_url_queries_models_path(
    client, admin_headers, monkeypatch
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload(models=[_model("kept"), _model("retired")])
    payload["credentials"] = payload["credentials"][:1]
    payload["base_urls"] = [
        {"id": "base-1", "url": "https://infer.example/v1", "kind": "default"},
        {"id": "base-models", "url": "https://models.example/v1", "kind": "models"},
    ]
    site_id = _create_sync_site(client, admin_headers, payload)

    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "kept"}]})
        return httpx.Response(404, json={"error": {"message": "wrong path"}})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        result = _run_model_sync(client, admin_headers, site_ids=[site_id])
    finally:
        run_async(upstream.aclose())

    assert requested_urls == ["https://models.example/v1/models"]
    assert result["items"][0]["missing"] == ["retired"]
    assert _stored_models(client, admin_headers) == {("cred-a", "kept")}


@pytest.mark.parametrize("failure_mode", ["transport", "rate-limit"])
def test_model_sync_fails_fast_on_transport_error_and_rate_limit(
    client, admin_headers, monkeypatch, failure_mode: str
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    payload = _sync_site_payload(models=[_model("gpt-4o")])
    payload["credentials"] = payload["credentials"][:1]
    site_id = _create_sync_site(client, admin_headers, payload)

    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if failure_mode == "transport":
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(429, json={"error": {"message": "rate limited"}})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        result = _run_model_sync(client, admin_headers, site_ids=[site_id])
    finally:
        run_async(upstream.aclose())

    assert attempts == 1
    assert result["items"][0]["status"] == "failed"
    assert _stored_models(client, admin_headers) == {("cred-a", "gpt-4o")}


def test_channel_model_sync_cronjob_surfaces_partial_failure_while_updating_healthy_sites(
    client, admin_headers, monkeypatch
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery

    healthy = _sync_site_payload(
        models=[_model("kept"), _model("retired")], name="Healthy Site"
    )
    healthy["credentials"] = healthy["credentials"][:1]
    healthy["base_urls"][0]["url"] = "https://healthy.example/v1"
    healthy_id = _create_sync_site(client, admin_headers, healthy)

    broken = _sync_site_payload(models=[_model("kept")], name="Broken Site")
    broken["credentials"] = broken["credentials"][:1]
    broken["protocols"][0]["id"] = "pc-broken"
    broken["base_urls"][0] = {
        "id": "base-broken",
        "url": "https://broken.example/v1",
    }
    broken["protocols"][0]["base_url_id"] = "base-broken"
    broken["credentials"][0]["id"] = "cred-broken"
    broken["protocols"][0]["models"][0]["credential_id"] = "cred-broken"
    broken_id = _create_sync_site(client, admin_headers, broken)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "healthy.example":
            return httpx.Response(200, json={"data": [{"id": "kept"}]})
        return httpx.Response(503, json={"error": {"message": "unavailable"}})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        cron_response = client.post(
            "/api/admin/cronjobs/channel_model_sync/runs", headers=admin_headers
        )
    finally:
        run_async(upstream.aclose())

    assert cron_response.status_code == 502, cron_response.text
    cronjobs = client.get("/api/admin/cronjobs", headers=admin_headers).json()
    sync_job = next(item for item in cronjobs if item["id"] == "channel_model_sync")
    assert sync_job["status"] == "failed"
    assert "Broken Site" in (sync_job["last_error"] or "")

    sites = {
        site["id"]: site
        for site in client.get("/api/admin/sites", headers=admin_headers).json()
    }
    assert [
        model["model_name"] for model in sites[healthy_id]["protocols"][0]["models"]
    ] == ["kept"]
    assert [
        model["model_name"] for model in sites[broken_id]["protocols"][0]["models"]
    ] == ["kept"]

    runs = client.get("/api/admin/model-sync-runs", headers=admin_headers).json()
    assert len(runs) == 1
    assert {item["site_id"]: item["status"] for item in runs[0]["items"]} == {
        healthy_id: "updated",
        broken_id: "failed",
    }


def test_model_sync_purges_orphaned_excluded_group_members_when_model_leaves(
    client, admin_headers, monkeypatch
) -> None:
    created_group = client.post(
        "/api/admin/model-groups",
        headers=admin_headers,
        json={
            "name": "gpt-4o",
            "strategy": "round_robin",
            "match_regex": "^gpt-4o",
            "match_regex_operator": "or",
            "items": [],
        },
    )
    assert created_group.status_code == 201, created_group.text
    group_id = created_group.json()["id"]

    payload = _sync_site_payload(models=[_model("gpt-4o"), _model("gpt-4o-mini")])
    payload["credentials"] = payload["credentials"][:1]
    site_id = _create_sync_site(client, admin_headers, payload)

    gpt4o_group = client.get(
        f"/api/admin/model-groups/{group_id}", headers=admin_headers
    ).json()
    kept_items = [
        {
            "channel_id": item["channel_id"],
            "credential_id": item["credential_id"],
            "model_name": item["model_name"],
        }
        for item in gpt4o_group["items"]
        if item["model_name"] == "gpt-4o"
    ]
    assert len(gpt4o_group["items"]) == 2
    excluded_response = client.put(
        f"/api/admin/model-groups/{group_id}",
        headers=admin_headers,
        json={"items": kept_items},
    )
    assert excluded_response.status_code == 200, excluded_response.text
    assert [
        item["model_name"] for item in excluded_response.json()["excluded_items"]
    ] == ["gpt-4o-mini"]

    _patch_upstream_models(monkeypatch, lambda _channel: asyncio.sleep(0, ["gpt-4o"]))
    _run_model_sync(client, admin_headers, site_ids=[site_id])

    refreshed = client.get(
        f"/api/admin/model-groups/{group_id}", headers=admin_headers
    ).json()
    assert refreshed["excluded_items"] == []

    restored = client.put(
        f"/api/admin/sites/{site_id}",
        headers=admin_headers,
        json=payload,
    )
    assert restored.status_code == 200, restored.text
    after_readd = client.get(
        f"/api/admin/model-groups/{group_id}", headers=admin_headers
    ).json()
    assert {item["model_name"] for item in after_readd["items"]} == {
        "gpt-4o",
        "gpt-4o-mini",
    }


@pytest.mark.parametrize("mutation", ["disable-site", "disable-listing"])
def test_model_sync_skips_delete_when_site_disabled_or_listing_turned_off_inflight(
    client, admin_headers, app_state, monkeypatch, mutation: str
) -> None:
    import lens_backend.service.tasks.model_discovery as discovery
    from lens_backend.models.sites import SiteEnabledUpdate, SiteUpdate

    payload = _sync_site_payload(models=[_model("gpt-4o")])
    payload["credentials"] = payload["credentials"][:1]
    site_id = _create_sync_site(client, admin_headers, payload)

    async def handler(_request: httpx.Request) -> httpx.Response:
        if mutation == "disable-site":
            await app_state.channel_store.update_site_enabled(
                site_id, SiteEnabledUpdate(enabled=False)
            )
        else:
            await app_state.channel_store.update_site(
                site_id,
                SiteUpdate.model_validate({**payload, "supports_model_listing": False}),
            )
        return httpx.Response(200, json={"data": []})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(discovery, "resolve_http_client", lambda _proxy: upstream)
    try:
        result = _run_model_sync(client, admin_headers, site_ids=[site_id])
    finally:
        run_async(upstream.aclose())

    assert result["items"][0]["status"] == "unchanged"
    assert _stored_models(client, admin_headers) == {("cred-a", "gpt-4o")}


def test_model_sync_updates_site_updated_at_when_models_removed(
    client, admin_headers, app_state, monkeypatch
) -> None:
    from datetime import datetime

    from lens_backend.persistence.entities import SiteEntity
    from sqlalchemy import update

    payload = _sync_site_payload(models=[_model("kept"), _model("retired")])
    payload["credentials"] = payload["credentials"][:1]
    site_id = _create_sync_site(client, admin_headers, payload)

    async def backdate_site() -> None:
        async with app_state.session_factory() as session:
            await session.execute(
                update(SiteEntity)
                .where(SiteEntity.id == site_id)
                .values(updated_at=datetime(2020, 1, 1))
            )
            await session.commit()

    run_async(backdate_site())
    before = client.get("/api/admin/sites", headers=admin_headers).json()[0][
        "updated_at"
    ]

    _patch_upstream_models(monkeypatch, lambda _channel: asyncio.sleep(0, ["kept"]))
    _run_model_sync(client, admin_headers, site_ids=[site_id])

    after = client.get("/api/admin/sites", headers=admin_headers).json()[0][
        "updated_at"
    ]
    assert after != before
    assert after > before
