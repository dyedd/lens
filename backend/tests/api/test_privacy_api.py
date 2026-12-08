from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from conftest import gateway_headers, run_async, valid_site_payload
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.privacy_rules import PrivacyError
from app.gateway.converters.spoke_gemini import DUMMY_THOUGHT_SIGNATURE
from app.gateway.service.app_state import AppState
from app.gateway.service.privacy_context import PrivacyContext
from app.gateway.service.proxy import proxy_upstream
from app.gateway.service.runtime_types import RequestDeadline
from app.gateway.service.streaming.capture import StreamCapture
from app.gateway.service.streaming.privacy import restore_privacy_stream
from app.gateway.upstream_request import UpstreamRequest
from app.models.privacy import PrivacyConfig
from app.models.protocols import ProtocolKind
from app.models.settings import SettingItem
from app.persistence import privacy_history as history_store
from app.persistence.privacy_history import (
    PrivacyHistory,
    PrivacyHistoryKind,
    PrivacyHistoryLimitError,
    PrivacyHistoryUnavailableError,
)
from app.persistence.privacy_history_entities import (
    PrivacyHistoryMappingEntity,
    PrivacyHistoryReferenceEntity,
    PrivacyHistorySessionEntity,
)

EMAIL = "person@example.test"
SECRET = "sk-proj-" + "a1b2c3d4" * 5
PRIVACY_PLACEHOLDER_PATTERN = re.compile(r"\[\[L[ceijkpsx]\d{9,18}\]\]")


def privacy_history_session_count(app_state: AppState) -> int:
    async def count() -> int:
        async with app_state.session_factory() as session:
            return await session.scalar(
                select(func.count()).select_from(PrivacyHistorySessionEntity)
            )

    return run_async(count())


def configure(client: Any, admin_headers: dict[str, str], **config: Any) -> None:
    response = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "items": [
                {
                    "key": "privacy_config",
                    "value": json.dumps({"enabled": True, **config}),
                },
                {"key": "relay_log_body_enabled", "value": "true"},
            ]
        },
    )
    assert response.status_code == 200, response.text


def request_body(protocol: str, text: str) -> tuple[str, dict[str, Any]]:
    if protocol == "openai_chat":
        return "/v1/chat/completions", {
            "model": "public-model",
            "messages": [{"role": "user", "content": text}],
        }
    if protocol == "openai_responses":
        return "/v1/responses", {"model": "public-model", "input": text}
    if protocol == "anthropic":
        return "/v1/messages", {
            "model": "public-model",
            "messages": [{"role": "user", "content": text}],
            "max_tokens": 64,
        }
    return "/v1beta/models/public-model:generateContent", {
        "contents": [{"role": "user", "parts": [{"text": text}]}]
    }


def response_body(protocol: str, text: str) -> dict[str, Any]:
    if protocol == "openai_chat":
        return {
            "id": "chat-private",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
    if protocol == "openai_responses":
        return {
            "id": "resp-private",
            "object": "response",
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text}],
                }
            ],
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    if protocol == "anthropic":
        return {
            "id": "msg-private",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    return {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": text}]},
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1},
    }


def latest_log(client: Any, headers: dict[str, str]) -> dict[str, Any]:
    logs = client.get("/api/admin/request-logs/page", headers=headers).json()["items"]
    return client.get(
        f"/api/admin/request-logs/{logs[0]['id']}", headers=headers
    ).json()


@pytest.mark.parametrize("ndjson", [False, True])
@pytest.mark.parametrize("legacy_backup", [False, True])
def test_fragmented_stream_logs_and_backups(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    ndjson: bool,
    legacy_backup: bool,
) -> None:
    configure(client, admin_headers, enabled=not legacy_backup, action="warn")
    _, _, key = create_site_group_and_key()
    output_email = "generated-person@example.test"

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        events = [
            {
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "content": part,
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": argument}}
                            ],
                        },
                    }
                ]
            }
            for part, argument in zip(
                (output_email[:12], output_email[12:]),
                ('{"email":"' + EMAIL[:9], EMAIL[9:] + '"}'),
                strict=True,
            )
        ]
        events.append(
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}
        )
        return httpx.Response(
            200,
            content="".join(
                json.dumps(event) + "\n" if ndjson else f"data: {json.dumps(event)}\n\n"
                for event in events
            ),
            headers={
                "content-type": "application/x-ndjson"
                if ndjson
                else "text/event-stream"
            },
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "stream": True,
            "messages": [{"role": "user", "content": EMAIL}],
        },
    )
    assert response.status_code == 200, response.text
    if not legacy_backup:
        log = latest_log(client, admin_headers)
        assert log["lifecycle_status"] == "succeeded"
        assert "[privacy" not in (log["response_content"] or "")
        logged_chunks = json.loads(log["response_content"])
        assert (
            "".join(
                choice.get("delta", {}).get("content", "")
                for chunk in logged_chunks
                for choice in chunk.get("choices", [])
            )
            == output_email
        )
        assert any(
            item["original"] == EMAIL
            for hit in log["privacy_summary"]
            for item in hit["items"]
        )
    configure(client, admin_headers)
    exported = client.get(
        "/api/admin/backups/export?include_logs=true", headers=admin_headers
    )
    assert exported.status_code == 200, exported.text
    assert output_email[:12] in exported.text and output_email[12:] in exported.text
    assert "[privacy" not in exported.text


def test_custom_words_preserve_placeholder_log_values(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers, categories=[], words=["LENS", "a"])
    _, _, key = create_site_group_and_key()
    sent: list[str] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        sent.append(json.loads(body_bytes)["messages"][0]["content"])
        return httpx.Response(
            200,
            json=response_body("openai_chat", sent[0]),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={"model": "gpt-4o", "messages": [{"role": "user", "content": "LENS a"}]},
    )
    assert response.status_code == 200
    assert "LENS" not in sent[0] and "a" not in sent[0]
    assert response.json()["choices"][0]["message"]["content"] == "LENS a"
    log = latest_log(client, admin_headers)
    assert json.loads(log["request_content"])["messages"][0]["content"] == "LENS a"
    assert (
        json.loads(log["response_content"])["choices"][0]["message"]["content"]
        == "LENS a"
    )
    assert {
        item["original"] for hit in log["privacy_summary"] for item in hit["items"]
    } == {"LENS", "a"}


@pytest.mark.parametrize("failure", ["truncated", "interrupted"])
def test_incomplete_stream_log_preserves_captured_content(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    configure(client, admin_headers, action="warn")
    _, _, key = create_site_group_and_key()
    if failure == "truncated":
        monkeypatch.setattr(
            "app.gateway.service.streaming.capture._STREAM_CONTENT_CAPTURE_LIMIT_BYTES",
            100,
        )

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        events = [
            {"choices": [{"index": 0, "delta": {"content": "generated-person@"}}]}
        ]
        if failure == "truncated":
            events.append(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "example.test"},
                            "finish_reason": "stop",
                        }
                    ]
                }
            )
        else:
            events.append({"error": {"message": "upstream interrupted"}})
        return httpx.Response(
            200,
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events),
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
            "messages": [{"role": "user", "content": EMAIL}],
        },
    )
    assert response.status_code == 200
    log = latest_log(client, admin_headers)
    assert "generated-person@" in (log["response_content"] or "")
    assert "omitted" not in (log["response_content"] or "")


def test_html_error_summary_is_preserved_in_logs(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_word = "classified-business-value-" + "x" * 180
    configure(client, admin_headers, words=[private_word])
    _, _, key = create_site_group_and_key()

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        return httpx.Response(
            400,
            text="<html><title>" + "error " * 20 + private_word + "</title></html>",
            headers={"content-type": "text/html"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={"model": "gpt-4o", "messages": [{"role": "user", "content": "hello"}]},
    )
    assert response.status_code == 400
    assert "classified-business" in response.text
    assert "classified-business" in json.dumps(latest_log(client, admin_headers))


@pytest.mark.parametrize(
    "client_protocol", ["openai_chat", "openai_responses", "anthropic", "gemini"]
)
@pytest.mark.parametrize(
    "upstream_protocol", ["openai_chat", "openai_responses", "anthropic", "gemini"]
)
def test_mask_round_trip_and_logs(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    client_protocol: str,
    upstream_protocol: str,
) -> None:
    configure(client, admin_headers)
    create_site(
        valid_site_payload(protocols=[upstream_protocol], model_name="native-model")
    )
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": f"pc-1_{upstream_protocol}",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            }
        ],
    )

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        serialized = body_bytes.decode()
        assert EMAIL not in serialized and SECRET not in serialized
        tokens = PRIVACY_PLACEHOLDER_PATTERN.findall(serialized)
        assert len(tokens) >= 2
        return httpx.Response(
            200,
            json=response_body(upstream_protocol, " ".join(tokens)),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    path, body = request_body(client_protocol, EMAIL + " " + SECRET)
    response = client.post(
        path, headers=gateway_headers(create_gateway_key()), json=body
    )
    assert response.status_code == 200, response.text
    assert EMAIL in response.text and SECRET in response.text
    log = latest_log(client, admin_headers)
    assert EMAIL in log["request_content"] and SECRET in log["request_content"]
    assert EMAIL in log["response_content"] and SECRET in log["response_content"]
    assert sum(hit["count"] for hit in log["privacy_summary"]) == 2
    assert {
        item["original"] for hit in log["privacy_summary"] for item in hit["items"]
    } == {EMAIL, SECRET}


@pytest.mark.parametrize("action", ["mask", "warn", "block"])
def test_actions_and_preview_isolation(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    app_state: AppState,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    configure(client, admin_headers, action=action)
    _, _, key = create_site_group_and_key()
    sent = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        sent.append(body_bytes.decode())
        return httpx.Response(
            200,
            json=response_body("openai_chat", "ok"),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={"model": "gpt-4o", "messages": [{"role": "user", "content": EMAIL}]},
    )
    assert response.status_code == (400 if action == "block" else 200), response.text
    assert len(sent) == (0 if action == "block" else 1)
    if sent:
        assert (EMAIL in sent[0]) == (action == "warn")
    assert EMAIL in json.dumps(latest_log(client, admin_headers))
    count = privacy_history_session_count(app_state)
    preview = client.post(
        "/api/admin/settings/privacy/preview",
        headers=admin_headers,
        json={"text": EMAIL, "config": {"enabled": True}},
    )
    assert preview.status_code == 200, preview.text
    preview_payload = preview.json()
    assert EMAIL not in preview_payload["text"]
    assert preview_payload["hits"][0]["items"][0]["original"] == EMAIL
    assert privacy_history_session_count(app_state) == count
    assert (
        client.post(
            "/api/admin/settings/privacy/preview", json={"text": EMAIL}
        ).status_code
        == 401
    )


@pytest.mark.parametrize("pattern", ["(", "a*", "(?=private)", "x" * 513])
def test_invalid_rules_rejected(
    client: TestClient, admin_headers: dict[str, str], pattern: str
) -> None:
    response = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "items": [
                {
                    "key": "privacy_config",
                    "value": json.dumps(
                        {"enabled": True, "regex_rules": [{"pattern": pattern}]}
                    ),
                }
            ]
        },
    )
    assert response.status_code == 400, response.text


@pytest.mark.parametrize(
    "text",
    [
        SECRET,
        "password=hunter22",
        '密码="测试秘密"',
        "a@b.example",
        "+8613812345678",
        "11010519491231002X",
        "4111 1111 1111 1111",
        "postgres://user:pass@db.example/data",
        "-----BEGIN PRIVATE KEY-----\nabcdef\n-----END PRIVATE KEY-----",
        "eyJabcdefghijk.abcdefghijklmnop.qrstuvwxyzabcdefgh",
    ],
)
def test_builtin_rules_preview(
    client: TestClient, admin_headers: dict[str, str], text: str
) -> None:
    preview = client.post(
        "/api/admin/settings/privacy/preview",
        headers=admin_headers,
        json={"text": text, "config": {"enabled": True}},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["hits"]
    assert preview.json()["text"] != text


def test_custom_rules_exceptions_and_timeout(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = {
        "enabled": True,
        "categories": [],
        "words": ["private-project"],
        "regex_rules": [{"pattern": "customer-[0-9]+"}],
        "exceptions": ["customer-42"],
    }
    preview = client.post(
        "/api/admin/settings/privacy/preview",
        headers=admin_headers,
        json={"text": "private-project customer-11 customer-42", "config": config},
    ).json()
    assert preview["hits"][0]["count"] == 2
    assert "customer-42" in preview["text"]
    assert "customer-11" not in preview["text"]
    configure(client, admin_headers, categories=[], regex_rules=[{"pattern": "(a+)+$"}])
    _, _, key = create_site_group_and_key()
    sent = []

    async def send(*args: Any, **kwargs: Any) -> httpx.Response:
        sent.append(True)
        raise AssertionError("Detection failure must not reach upstream")

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "a" * 100000 + "!"}],
        },
    )
    assert response.status_code == 400
    assert "privacy_error" in response.text
    assert not sent
    timeout_log = latest_log(client, admin_headers)
    assert timeout_log["privacy_status"] == "detection_error"
    assert "a" * 100 in (timeout_log["request_content"] or "")


@pytest.mark.parametrize(
    ("protocol", "tool_type", "streaming"),
    [
        ("openai_chat", "function", False),
        ("openai_responses", "function_call", False),
        ("anthropic", "tool_use", False),
        ("anthropic", "server_tool_use", False),
        ("anthropic", "mcp_tool_use", False),
        ("anthropic", "tool_use", True),
        ("anthropic", "server_tool_use", True),
        ("anthropic", "mcp_tool_use", True),
        ("gemini", "functionCall", False),
    ],
)
def test_tool_content_preserves_structure(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    protocol: str,
    tool_type: str,
    streaming: bool,
) -> None:
    configure(client, admin_headers)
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
    arguments = {
        "model": EMAIL,
        "type": SECRET,
        "name": EMAIL,
        "id": EMAIL,
        "nested": {"password": "otherwise-unrecognized"},
    }
    schema = {
        "type": "object",
        "properties": {"model": {"type": "string", "enum": [EMAIL]}},
    }
    path, body = request_body(protocol, "hello")
    body["stream"] = streaming
    if protocol == "openai_chat":
        body["system"] = EMAIL
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": "store",
                    "description": EMAIL,
                    "parameters": schema,
                },
            }
        ]
        body["messages"] += [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "store",
                            "arguments": json.dumps(arguments),
                        },
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": SECRET},
        ]
    elif protocol == "openai_responses":
        body["instructions"] = EMAIL
        body["tools"] = [
            {
                "type": "function",
                "name": "store",
                "description": EMAIL,
                "parameters": schema,
            }
        ]
        body["input"] = [
            {
                "type": "function_call",
                "name": "store",
                "call_id": "call_1",
                "arguments": json.dumps(arguments),
            },
            {"type": "function_call_output", "call_id": "call_1", "output": SECRET},
        ]
    elif protocol == "anthropic":
        body["system"] = [{"type": "text", "text": EMAIL}]
        body["tools"] = [
            {"name": "store", "description": EMAIL, "input_schema": schema}
        ]
        body["messages"] += [
            {
                "role": "assistant",
                "content": [
                    {
                        "type": tool_type,
                        "id": "call_1",
                        "name": "store",
                        "input": arguments,
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "call_1", "content": SECRET}
                ],
            },
        ]
    else:
        body["systemInstruction"] = {"parts": [{"text": EMAIL}]}
        body["tools"] = [
            {
                "functionDeclarations": [
                    {"name": "store", "description": EMAIL, "parameters": schema}
                ]
            }
        ]
        body["contents"] += [
            {
                "role": "model",
                "parts": [{"functionCall": {"name": "store", "args": arguments}}],
            },
            {
                "role": "user",
                "parts": [
                    {
                        "functionResponse": {
                            "name": "store",
                            "response": {"content": SECRET},
                        }
                    }
                ],
            },
        ]

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        outgoing = json.loads(body_bytes)
        serialized = json.dumps(outgoing)
        assert serialized.count(EMAIL) == 1
        assert SECRET not in serialized and "otherwise-unrecognized" not in serialized
        assert '"name": "store"' in serialized
        assert '"model": "native-model"' in serialized or protocol == "gemini"
        result = response_body(protocol, "ok")
        if protocol == "anthropic":
            result["content"] = outgoing["messages"][1]["content"]
            if stream:
                events = [
                    {"type": "message_start", "message": {**result, "content": []}},
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": result["content"][0],
                    },
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
                    {"type": "message_stop"},
                ]
                return httpx.Response(
                    200,
                    content="".join(
                        f"data: {json.dumps(event)}\n\n" for event in events
                    ),
                    headers={"content-type": "text/event-stream"},
                    request=httpx.Request("POST", upstream.url),
                )
        return httpx.Response(
            200,
            json=result,
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        path, headers=gateway_headers(create_gateway_key()), json=body
    )
    assert response.status_code == 200, response.text
    if protocol == "anthropic":
        if streaming:
            events = [
                json.loads(line[6:])
                for line in response.text.splitlines()
                if line.startswith("data: ")
            ]
            restored = next(
                event["content_block"]
                for event in events
                if event.get("type") == "content_block_start"
            )
        else:
            restored = response.json()["content"][0]
        assert restored["type"] == tool_type
        assert restored["input"] == arguments


@pytest.mark.parametrize("action", ["mask", "warn", "block"])
@pytest.mark.parametrize("exempt", [False, True])
def test_session_recognizes_previously_detected_value(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    exempt: bool,
) -> None:
    original = "cedar-lantern-42"
    configure(client, admin_headers)
    _, _, key = create_site_group_and_key()
    sent: list[str] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        text = json.loads(body_bytes)["messages"][0]["content"]
        sent.append(text)
        return httpx.Response(
            200,
            json=response_body("openai_chat", text),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    headers = {**gateway_headers(key), "x-lens-session-id": "known-secret"}
    body = {
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": f"secret = {original}"}],
    }
    response = client.post("/v1/chat/completions", headers=headers, json=body)
    assert response.status_code == 200, response.text
    assert original in response.text and original not in sent[0]
    token = sent[0].removeprefix("secret = ")

    configure(
        client,
        admin_headers,
        action=action,
        exceptions=[original] if exempt else [],
    )
    body["messages"][0]["content"] = f"Use {original} when connecting."
    response = client.post("/v1/chat/completions", headers=headers, json=body)
    if action == "block" and not exempt:
        assert response.status_code == 400, response.text
        assert len(sent) == 1
    else:
        assert response.status_code == 200, response.text
        expected = original if action == "warn" or exempt else token
        assert sent[1] == f"Use {expected} when connecting."
        assert original in response.text
    if not exempt:
        log = latest_log(client, admin_headers)
        assert original in json.dumps(log)
        assert log["privacy_summary"][0]["action"] == action
        assert log["privacy_summary"][0]["items"][0]["original"] == original
        assert log["privacy_status"] == ("blocked" if action == "block" else "checked")
        if action == "block":
            assert log["privacy_status"] == "blocked"
            assert log["attempts"] == []
            filtered = client.get(
                "/api/admin/request-logs/page",
                params={"privacy": "blocked"},
                headers=admin_headers,
            ).json()
            assert filtered["total"] == 1
            assert filtered["items"][0]["id"] == log["id"]


@pytest.mark.parametrize("vendor_text", ["vendor-context", "vendor@example.test"])
def test_signed_gemini_function_call_roundtrip(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    app_state: AppState,
    vendor_text: str,
) -> None:
    configure(client, admin_headers)
    create_site(valid_site_payload(protocols=["gemini"], model_name="native-model"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_gemini",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            }
        ],
    )
    vendor_part = None
    calls = 0

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal vendor_part, calls
        calls += 1
        outgoing = json.loads(body_bytes)
        if calls == 1:
            token = outgoing["contents"][0]["parts"][0]["text"]
            vendor_part = {
                "functionCall": {
                    "name": "store",
                    "args": {"email": token, "vendor": vendor_text},
                },
                "thoughtSignature": "signature-private",
            }
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": [vendor_part]},
                            "finishReason": "STOP",
                        }
                    ]
                },
                request=httpx.Request("POST", upstream.url),
            )
        assert outgoing["contents"][1]["parts"][0] == vendor_part
        return httpx.Response(
            200,
            json=response_body("gemini", "ok"),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    path, body = request_body("gemini", EMAIL)
    response = client.post(path, headers=gateway_headers(key), json=body)
    assert response.status_code == 200, response.text
    returned = response.json()["candidates"][0]["content"]
    assert returned["parts"][0]["functionCall"]["args"] == {
        "email": EMAIL,
        "vendor": vendor_text,
    }
    body["contents"].append(returned)
    response = client.post(path, headers=gateway_headers(key), json=body)
    if vendor_text == "vendor@example.test":
        assert response.status_code == 400, response.text
        assert calls == 1
        return
    assert response.status_code == 200, response.text
    other_key = create_gateway_key(remark="other")
    assert (
        client.post(path, headers=gateway_headers(other_key), json=body).status_code
        == 400
    )
    run_async(app_state.privacy_history.clear())
    assert client.post(path, headers=gateway_headers(key), json=body).status_code == 400
    assert calls == 2


@pytest.mark.parametrize("ndjson", [False, True])
def test_stream_parallel_tools_and_json_escaping(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    ndjson: bool,
) -> None:
    original = 'value "quoted" \\ path 汉字'
    configure(client, admin_headers, words=[original])
    _, _, key = create_site_group_and_key()

    class ByteStream(httpx.AsyncByteStream):
        def __init__(self, content: bytes) -> None:
            self.content = content

        async def __aiter__(self) -> AsyncIterator[bytes]:
            for offset in range(0, len(self.content), 7):
                yield self.content[offset : offset + 7]

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        token = json.loads(body_bytes)["messages"][0]["content"]
        events = []
        for index in (0, 1):
            events.append(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": index,
                                        "id": f"call_{index}",
                                        "type": "function",
                                        "function": {
                                            "name": "store",
                                            "arguments": '{"value":"' + token[:12],
                                        },
                                    }
                                ]
                            },
                        }
                    ]
                }
            )
        for index in (1, 0):
            events.append(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": index,
                                        "function": {"arguments": token[12:] + '"}'},
                                    }
                                ]
                            },
                        }
                    ]
                }
            )
        events.append(
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}
        )
        wire = (
            (
                "\n".join(json.dumps(event, ensure_ascii=False) for event in events)
                + "\n"
            )
            if ndjson
            else "".join(
                f"data: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events
            )
            + "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            stream=ByteStream(wire.encode()),
            headers={
                "content-type": "application/x-ndjson"
                if ndjson
                else "text/event-stream"
            },
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "stream": True,
            "messages": [{"role": "user", "content": original}],
        },
    )
    assert response.status_code == 200, response.text
    arguments = {0: "", 1: ""}
    for line in response.text.splitlines():
        text = line.removeprefix("data: ")
        if not text or text == "[DONE]":
            continue
        event = json.loads(text)
        assert "error" not in event, event
        for choice in event.get("choices", []):
            for tool in choice.get("delta", {}).get("tool_calls", []):
                arguments[tool["index"]] += tool.get("function", {}).get(
                    "arguments", ""
                )
    assert all(json.loads(value) == {"value": original} for value in arguments.values())
    log = latest_log(client, admin_headers)
    assert log["lifecycle_status"] == "succeeded"
    assert json.loads(log["request_content"])["messages"][0]["content"] == original
    logged_arguments = {0: "", 1: ""}
    for chunk in json.loads(log["response_content"]):
        for choice in chunk.get("choices", []):
            for tool in choice.get("delta", {}).get("tool_calls", []):
                logged_arguments[tool["index"]] += tool.get("function", {}).get(
                    "arguments", ""
                )
    assert all(
        json.loads(value) == {"value": original} for value in logged_arguments.values()
    )
    assert log["privacy_summary"][0]["items"][0]["original"] == original


def test_response_reference_session_and_key_isolation(
    client: TestClient,
    peer_client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    app_state: AppState,
) -> None:
    configure(client, admin_headers)
    create_site(
        valid_site_payload(protocols=["openai_responses"], model_name="native-model")
    )
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_openai_responses",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            }
        ],
    )
    token = ""
    calls = 0

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal token, calls
        calls += 1
        outgoing = json.loads(body_bytes)
        if calls == 1:
            token = outgoing["input"]
        payload = response_body("openai_responses", token)
        payload["output"].extend(
            {
                "type": "reasoning",
                "encrypted_content": f"signature-{index}",
                "summary": [],
            }
            for index in range(300)
        )
        return httpx.Response(
            200,
            json=payload,
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    path, body = request_body("openai_responses", EMAIL)
    headers = {**gateway_headers(key), "x-lens-session-id": "session-a"}
    assert EMAIL in client.post(path, headers=headers, json=body).text

    async def read_stored_history() -> tuple[list[bytes], list[bytes], int, int]:
        async with app_state.session_factory() as session:
            session_rows = (
                await session.scalars(select(PrivacyHistorySessionEntity))
            ).all()
            mapping_rows = (
                await session.scalars(select(PrivacyHistoryMappingEntity))
            ).all()
            reference_rows = (
                await session.scalars(select(PrivacyHistoryReferenceEntity))
            ).all()
            assert sum(row.size_bytes for row in session_rows) == (
                len(session_rows) * history_store.HISTORY_ROW_BYTES
                + sum(row.size_bytes for row in mapping_rows)
                + sum(row.size_bytes for row in reference_rows)
            )
            return (
                [row.encrypted_value for row in mapping_rows],
                [row.encrypted_node for row in reference_rows if row.encrypted_node],
                len(reference_rows),
                sum(row.size_bytes for row in session_rows),
            )

    encrypted_mappings, encrypted_nodes, reference_count, stored_bytes = run_async(
        read_stored_history()
    )
    assert len(encrypted_mappings) == 1
    assert all(EMAIL.encode() not in value for value in encrypted_mappings)
    assert all(b"signature-0" not in value for value in encrypted_nodes)
    assert reference_count == 301
    assert stored_bytes < 16_000_000
    response = peer_client.post(
        path,
        headers=headers,
        json={
            "model": "public-model",
            "input": [
                {
                    "type": "reasoning",
                    "encrypted_content": "signature-0",
                    "summary": [],
                }
            ],
            "previous_response_id": "resp-private",
        },
    )
    assert response.status_code == 200, response.text
    assert EMAIL in response.text
    followup = {
        "model": "public-model",
        "input": "continue",
        "previous_response_id": "resp-private",
    }
    assert EMAIL in client.post(path, headers=headers, json=followup).text
    assert (
        client.post(
            path,
            headers={**gateway_headers(key), "x-lens-session-id": "session-b"},
            json=followup,
        ).status_code
        == 400
    )
    other = create_gateway_key(remark="other")
    assert (
        client.post(path, headers=gateway_headers(other), json=followup).status_code
        == 400
    )
    forged = {"model": "public-model", "input": token}
    response = client.post(path, headers=gateway_headers(other), json=forged)
    assert token in response.text and EMAIL not in response.text
    run_async(app_state.privacy_history.clear())
    assert client.post(path, headers=headers, json=followup).status_code == 400


def test_parameter_override_and_retry_mapping(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    app_state: AppState,
) -> None:
    configure(client, admin_headers)
    members = []
    for index in (1, 2):
        create_site(
            valid_site_payload(
                name=f"Site {index}",
                base_id=f"base-{index}",
                credential_id=f"cred-{index}",
                protocol_config_id=f"pc-{index}",
                model_name="native-model",
            )
        )
        members.append(
            {
                "channel_id": f"pc-{index}_openai_chat",
                "credential_id": f"cred-{index}",
                "model_name": "native-model",
                "enabled": True,
            }
        )
    create_model_group(name="public-model", items=members)
    override = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "items": [
                {
                    "key": "upstream_param_override_config",
                    "value": json.dumps(
                        {
                            "rules": [
                                {
                                    "path": "messages.0.content",
                                    "action": "set",
                                    "value": SECRET,
                                }
                            ]
                        }
                    ),
                }
            ]
        },
    )
    assert override.status_code == 200, override.text
    calls = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        calls.append(json.loads(body_bytes))
        assert EMAIL not in body_bytes.decode() and SECRET not in body_bytes.decode()
        if len(calls) == 1:
            await app_state.settings_repo.upsert_settings(
                [
                    SettingItem(
                        key="privacy_config",
                        value=json.dumps({"enabled": True, "action": "block"}),
                    )
                ]
            )
            return httpx.Response(
                500,
                json={"error": {"message": SECRET + " " + EMAIL}},
                request=httpx.Request("POST", upstream.url),
            )
        assert calls[0]["messages"] == calls[1]["messages"]
        return httpx.Response(
            200,
            json=response_body("openai_chat", calls[-1]["messages"][-1]["content"]),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    path, body = request_body("openai_chat", EMAIL)
    response = client.post(
        path, headers=gateway_headers(create_gateway_key()), json=body
    )
    assert response.status_code == 200, response.text
    assert SECRET in response.text
    log = latest_log(client, admin_headers)
    assert len(log["attempts"]) == 2
    assert [attempt["upstream_started"] for attempt in log["attempts"]] == [
        True,
        True,
    ]
    assert SECRET in json.dumps(log) and EMAIL in json.dumps(log)
    assert {
        item["original"] for hit in log["privacy_summary"] for item in hit["items"]
    } >= {EMAIL, SECRET}


def test_privacy_block_during_failover_records_attempt_send_state(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers, action="block")
    first_site = create_site(
        valid_site_payload(
            name="First site",
            base_id="base-1",
            credential_id="cred-1",
            protocol_config_id="pc-1",
            model_name="native-model",
        )
    )
    second_payload = valid_site_payload(
        name="Second site",
        base_id="base-2",
        credential_id="cred-2",
        protocol_config_id="pc-2",
        model_name="native-model",
    )
    second_payload["param_override"] = [
        {
            "path": "messages.0.content",
            "action": "set",
            "value": EMAIL,
        }
    ]
    second_site = create_site(second_payload)
    group = create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_openai_chat",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            },
            {
                "channel_id": "pc-2_openai_chat",
                "credential_id": "cred-2",
                "model_name": "native-model",
                "enabled": True,
            },
        ],
    )
    assert first_site["id"] != second_site["id"]
    update_group = client.put(
        f"/api/admin/model-groups/{group['id']}",
        headers=admin_headers,
        json={"strategy": "failover"},
    )
    assert update_group.status_code == 200, update_group.text
    calls = 0

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert EMAIL not in body_bytes.decode()
        return httpx.Response(
            429,
            json={"error": {"message": "rate limited"}},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    path, body = request_body("openai_chat", "safe text")
    response = client.post(
        path, headers=gateway_headers(create_gateway_key()), json=body
    )
    assert response.status_code == 400, response.text
    assert calls == 1
    log = latest_log(client, admin_headers)
    assert log["lifecycle_status"] == "failed"
    assert log["privacy_status"] == "blocked"
    assert [attempt["upstream_started"] for attempt in log["attempts"]] == [
        True,
        False,
    ]
    assert EMAIL in json.dumps(log)
    assert log["privacy_summary"][0]["items"][0]["original"] == EMAIL


@pytest.mark.parametrize(
    "protocol,path,body",
    [
        ("openai_embedding", "/v1/embeddings", {"input": [EMAIL, SECRET]}),
        ("rerank", "/v1/rerank", {"query": EMAIL, "documents": [{"text": SECRET}]}),
        ("openai_image", "/v1/images/generations", {"prompt": EMAIL}),
        ("openai_image", "/v1/images/edits", {"prompt": EMAIL}),
    ],
)
def test_additional_endpoints(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    protocol: str,
    path: str,
    body: dict[str, Any],
) -> None:
    configure(client, admin_headers)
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

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        assert EMAIL.encode() not in body_bytes and SECRET.encode() not in body_bytes
        assert b"[[L" in body_bytes
        if path.endswith("edits"):
            assert b"binary-image-untouched" in body_bytes
        return httpx.Response(
            200,
            json={"data": [], "results": [], "usage": {"prompt_tokens": 1}},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    arguments = (
        {
            "data": {"model": "public-model", **body},
            "files": {"image": ("image.png", b"binary-image-untouched", "image/png")},
        }
        if path.endswith("edits")
        else {"json": {"model": "public-model", **body}}
    )
    response = client.post(
        path, headers=gateway_headers(create_gateway_key()), **arguments
    )
    assert response.status_code == 200, response.text


def test_backups_preserve_logs_and_privacy_on_legacy_import(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "cedar-lantern-42"
    _, _, key = create_site_group_and_key()
    client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "relay_log_body_enabled", "value": "true"}]},
    )

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json=response_body("openai_chat", f"Use {original} when connecting."),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": f"secret = {original}"}],
        },
    )
    assert response.status_code == 200
    assert original in json.dumps(latest_log(client, admin_headers))
    configure(client, admin_headers)
    exported = client.get(
        "/api/admin/backups/export?include_logs=true", headers=admin_headers
    )
    assert exported.status_code == 200, exported.text
    assert original in exported.text
    assert original in json.dumps(latest_log(client, admin_headers))
    dump = exported.json()
    dump["settings"] = [
        entry for entry in dump["settings"] if entry["key"] != "privacy_config"
    ]
    dump["settings"].append({"key": "plugins_config", "value": "{}"})
    dump["request_logs"][0]["request_content"] = f"secret = {original}"
    dump["request_logs"][0]["response_content"] = f"Use {original} when connecting."
    dump["request_logs"][0].pop("privacy_summary", None)
    imported = client.post(
        "/api/admin/backups/import",
        headers=admin_headers,
        files={"file": ("legacy.json", json.dumps(dump).encode(), "application/json")},
    )
    assert imported.status_code == 200, imported.text
    assert original in json.dumps(latest_log(client, admin_headers))
    settings = client.get("/api/admin/settings", headers=admin_headers).json()
    assert (
        json.loads(
            next(
                entry["value"] for entry in settings if entry["key"] == "privacy_config"
            )
        )["enabled"]
        is True
    )


@pytest.mark.parametrize("protocol", ["anthropic", "openai_responses", "gemini"])
@pytest.mark.parametrize("convert_to_chat", [False, True])
@pytest.mark.parametrize("action", ["mask", "warn"])
def test_native_stream_text_across_events(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    protocol: str,
    convert_to_chat: bool,
    action: str,
) -> None:
    configure(client, admin_headers, action=action)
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

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        token = (
            EMAIL
            if action == "warn"
            else PRIVACY_PLACEHOLDER_PATTERN.search(body_bytes.decode()).group()
        )
        if protocol == "anthropic":
            events = [
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg-stream",
                        "type": "message",
                        "role": "assistant",
                        "content": [],
                        "usage": {"input_tokens": 1, "output_tokens": 0},
                    },
                },
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
                *[
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": part},
                    }
                    for part in (token[:17], token[17:])
                ],
                {"type": "content_block_stop", "index": 0},
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 1},
                },
                {"type": "message_stop"},
            ]
        elif protocol == "openai_responses":
            events = [
                *[
                    {
                        "type": "response.output_text.delta",
                        "item_id": "item_1",
                        "output_index": 0,
                        "content_index": 0,
                        "delta": part,
                    }
                    for part in (token[:17], token[17:])
                ],
                {
                    "type": "response.completed",
                    "response": response_body(protocol, token),
                },
            ]
        else:
            events = [
                {
                    "candidates": [
                        {"index": 0, "content": {"parts": [{"text": token[:17]}]}}
                    ]
                },
                {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {"parts": [{"text": token[17:]}]},
                            "finishReason": "STOP",
                        }
                    ]
                },
            ]
        return httpx.Response(
            200,
            content="".join(
                f"data: {json.dumps(event)}\n\n: heartbeat\n\n" for event in events
            ),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    path, body = request_body("openai_chat" if convert_to_chat else protocol, EMAIL)
    body["stream"] = True
    path = path.replace(":generateContent", ":streamGenerateContent?alt=sse")
    response = client.post(
        path, headers=gateway_headers(create_gateway_key()), json=body
    )
    assert response.status_code == 200, response.text
    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    if convert_to_chat:
        text = "".join(
            choice.get("delta", {}).get("content", "")
            for event in events
            for choice in event.get("choices", [])
        )
    elif protocol == "anthropic":
        text = "".join(event.get("delta", {}).get("text", "") for event in events)
    elif protocol == "openai_responses":
        text = "".join(
            event["delta"]
            for event in events
            if event.get("type") == "response.output_text.delta"
        )
    else:
        text = "".join(
            part.get("text", "")
            for event in events
            for candidate in event.get("candidates", [])
            for part in candidate.get("content", {}).get("parts", [])
        )
    assert text == EMAIL
    assert "[[L" not in response.text
    log = latest_log(client, admin_headers)
    assert log["lifecycle_status"] == "succeeded"
    assert EMAIL in (log["request_content"] or "")
    logged_response = json.loads(log["response_content"])
    if convert_to_chat:
        logged_text = "".join(
            choice.get("delta", {}).get("content", "")
            for chunk in logged_response
            for choice in chunk.get("choices", [])
        )
    elif protocol == "gemini":
        logged_text = "".join(
            part.get("text", "")
            for candidate in logged_response.get("candidates", [])
            for part in candidate.get("content", {}).get("parts", [])
        )
    else:
        logged_text = json.dumps(logged_response)
    assert EMAIL in logged_text
    assert log["privacy_summary"][0]["items"][0]["original"] == EMAIL


def test_stream_preserves_literal_brackets(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers)
    _, _, key = create_site_group_and_key()

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        token = json.loads(body_bytes)["messages"][0]["content"]
        events = [
            {"choices": [{"index": 0, "delta": {"content": part, "reasoning": part}}]}
            for part in (token[:2], token[2:], " literal [")
        ]
        events.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        return httpx.Response(
            200,
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events)
            + "data: [DONE]\n\n",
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
            "messages": [{"role": "user", "content": EMAIL}],
        },
    )
    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    assert all("error" not in event for event in events), response.text
    assert (
        "".join(
            choice.get("delta", {}).get("content", "")
            for event in events
            for choice in event.get("choices", [])
        )
        == EMAIL + " literal ["
    )
    assert (
        "".join(
            choice.get("delta", {}).get("reasoning", "")
            for event in events
            for choice in event.get("choices", [])
        )
        == EMAIL + " literal ["
    )


@pytest.mark.parametrize("protocol", ["anthropic", "gemini"])
@pytest.mark.parametrize(
    ("initial_action", "replay_action"),
    [("mask", "mask"), ("warn", "mask"), ("warn", "block")],
)
def test_stream_signed_content_replay(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    protocol: str,
    initial_action: str,
    replay_action: str,
) -> None:
    configure(client, admin_headers, action=initial_action)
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
    signed = {}
    calls = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        outgoing = json.loads(body_bytes)
        calls.append(outgoing)
        if not stream:
            replay = (
                outgoing["messages"][1]["content"][0]
                if protocol == "anthropic"
                else outgoing["contents"][1]["parts"][0]
            )
            assert replay == signed
            return httpx.Response(
                200,
                json=response_body(protocol, "ok"),
                request=httpx.Request("POST", upstream.url),
            )
        token = (
            EMAIL
            if initial_action == "warn"
            else PRIVACY_PLACEHOLDER_PATTERN.search(body_bytes.decode()).group()
        )
        if protocol == "anthropic":
            signed.update(
                {
                    "type": "thinking",
                    "thinking": token + " vendor-context",
                    "signature": "sig-stream",
                }
            )
            events = [
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg-stream",
                        "type": "message",
                        "role": "assistant",
                        "content": [],
                    },
                },
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "thinking", "thinking": ""},
                },
                *[
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "thinking_delta", "thinking": part},
                    }
                    for part in (token[:10], token[10:] + " vendor-context")
                ],
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "signature_delta", "signature": "sig-stream"},
                },
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                {"type": "message_stop"},
            ]
        else:
            signed.update(
                {
                    "functionCall": {
                        "name": "store",
                        "args": {"email": token, "vendor": "vendor-context"},
                    },
                    "thoughtSignature": "sig-stream",
                }
            )
            events = [
                {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {"parts": [{"text": "Calling a tool."}]},
                        }
                    ]
                },
                {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {"parts": [signed]},
                            "finishReason": "STOP",
                        }
                    ]
                },
            ]
        return httpx.Response(
            200,
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    path, body = request_body(protocol, EMAIL)
    stream_path = path.replace(":generateContent", ":streamGenerateContent?alt=sse")
    response = client.post(
        stream_path, headers=gateway_headers(key), json={**body, "stream": True}
    )
    if protocol == "anthropic":
        thinking = "".join(
            json.loads(line[6:]).get("delta", {}).get("thinking", "")
            for line in response.text.splitlines()
            if line.startswith("data: ")
        )
        assert thinking == EMAIL + " vendor-context"
    else:
        assert EMAIL in response.text, response.text
    assert "sig-stream" in response.text
    configure(client, admin_headers, action=replay_action)
    path, body = request_body(protocol, "continue")
    if protocol == "anthropic":
        body["messages"].append(
            {
                "role": "assistant",
                "content": [{**signed, "thinking": EMAIL + " vendor-context"}],
            }
        )
    else:
        body["contents"].append(
            {
                "role": "model",
                "parts": [
                    {
                        **signed,
                        "functionCall": {
                            "name": "store",
                            "args": {"email": EMAIL, "vendor": "vendor-context"},
                        },
                    }
                ],
            }
        )
    response = client.post(path, headers=gateway_headers(key), json=body)
    if initial_action == "warn":
        assert response.status_code == 400, response.text
        assert "privacy" in response.json()["error"]["message"].lower()
        assert len(calls) == 1
    else:
        assert response.status_code == 200, response.text
        assert len(calls) == 2


def test_stream_session_history_and_active_request_survive_eviction(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    app_state: AppState,
) -> None:
    configure(client, admin_headers)
    _, _, key = create_site_group_and_key()
    token = ""
    calls = 0

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal token, calls
        calls += 1
        if calls == 1:
            token = json.loads(body_bytes)["messages"][0]["content"]
            events = [
                {"choices": [{"index": 0, "delta": {"content": token}}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            ]
            return httpx.Response(
                200,
                content="".join(f"data: {json.dumps(event)}\n\n" for event in events),
                headers={"content-type": "text/event-stream"},
                request=httpx.Request("POST", upstream.url),
            )
        if calls == 2:
            await app_state.privacy_history.clear()
        return httpx.Response(
            200,
            json=response_body("openai_chat", token),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    headers = {**gateway_headers(key), "x-lens-session-id": "session-a"}
    body = {
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": EMAIL}],
        "stream": True,
    }
    assert EMAIL in client.post("/v1/chat/completions", headers=headers, json=body).text
    body = {"model": "gpt-4o", "messages": [{"role": "user", "content": "continue"}]}
    assert EMAIL in client.post("/v1/chat/completions", headers=headers, json=body).text
    response = client.post(
        "/v1/chat/completions",
        headers={**gateway_headers(key), "x-lens-session-id": "session-b"},
        json=body,
    )
    assert EMAIL not in response.text and token in response.text
    response = client.post(
        "/v1/chat/completions",
        headers={
            **gateway_headers(create_gateway_key(remark="other")),
            "x-lens-session-id": "session-a",
        },
        json=body,
    )
    assert EMAIL not in response.text and token in response.text


def test_builtin_rule_fixes_and_disabled_rules(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    sample = (
        "DB_PASSWORD=hunter22 dbPassword=camelSecret9 apiKey=sk_test_camel1234567890 "
        "Bearer token-value-1234 Basic dXNlcjpwYXNz "
        "Basic authentication Bearer authorization "
        '"postgres://user:pass@db.example/data" "redis://:redispass@127.0.0.1:6379/0" '
        "password=null password: string token: ${API_TOKEN} "
        "order=14012345678 diff=+12345678 phone=+8613812345678 mobile=138-1234-5678 "
        "email=a@b.example"
    )
    preview = client.post(
        "/api/admin/settings/privacy/preview",
        headers=admin_headers,
        json={"text": sample, "config": {"enabled": True}},
    ).json()
    text = preview["text"]
    assert "hunter22" not in text
    assert "camelSecret9" not in text
    assert "sk_test_camel1234567890" not in text
    assert "token-value-1234" not in text and "Bearer " in text
    assert "dXNlcjpwYXNz" not in text and "Basic " in text
    assert "Basic authentication" in text
    assert "Bearer authorization" in text
    assert "user:pass" not in text and "postgres://" in text
    assert "@db.example/data" in text
    assert ":redispass" not in text and "redis://" in text
    assert "password=null" in text
    assert "password: string" in text
    assert "token: ${API_TOKEN}" in text
    assert "14012345678" in text
    assert "+12345678" in text
    assert "+8613812345678" not in text
    assert "138-1234-5678" not in text
    assert "a@b.example" not in text

    scoped = client.post(
        "/api/admin/settings/privacy/preview",
        headers=admin_headers,
        json={
            "text": "DB_PASSWORD=hunter22 email=a@b.example phone=+8613812345678",
            "config": {
                "enabled": True,
                "disabled_rules": ["email", "kv_secrets"],
            },
        },
    ).json()
    assert "hunter22" in scoped["text"]
    assert "a@b.example" in scoped["text"]
    assert "+8613812345678" not in scoped["text"]


@pytest.mark.parametrize("separator", [":", "=", "："])
def test_secret_assignment_separators_preserve_custom_detection(
    client: TestClient, admin_headers: dict[str, str], separator: str
) -> None:
    """Assignment prefiltering must preserve secrets and delimiter-free custom rules."""
    response = client.post(
        "/api/admin/settings/privacy/preview",
        headers=admin_headers,
        json={
            "text": f"password{separator}private-value",
            "config": {"enabled": True},
        },
    )
    assert response.status_code == 200, response.text
    assert "private-value" not in response.json()["text"]
    context = PrivacyContext(
        PrivacyConfig(enabled=True, regex_rules=[{"pattern": "private-value"}]),
        "privacy-detection-test",
    )
    assert "private-value" not in context.mask_text("private-value")
    assert "another-value" not in context.mask_text("another-value", "password")


def test_restoration_uses_current_mapping_and_preserves_unknown_tokens() -> None:
    """Restoration must see newly added mappings and keep unknown tokens literal."""
    context = PrivacyContext(PrivacyConfig(enabled=True), "privacy-restoration-test")
    first_token = context.mask_text(EMAIL)
    assert PRIVACY_PLACEHOLDER_PATTERN.fullmatch(first_token)
    assert context.restore_text(first_token) == EMAIL
    second_token = context.mask_text("second@example.test")
    unknown_token = "[[Le000000000]]"
    assert context.restore_text(f"{first_token} {second_token} {unknown_token}") == (
        f"{EMAIL} second@example.test {unknown_token}"
    )
    shorter_token = first_token[:-4] + "]]"
    assert context.restore_text(shorter_token) == shorter_token


@pytest.mark.parametrize("protocol", ["anthropic", "openai_responses", "gemini"])
def test_signed_content_replay_tolerates_client_metadata_and_gemini_empty_delta(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    protocol: str,
) -> None:
    configure(client, admin_headers)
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
    calls = 0

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal calls
        calls += 1
        outgoing = json.loads(body_bytes)
        if calls == 1:
            if protocol == "anthropic":
                return httpx.Response(
                    200,
                    json={
                        "id": "msg-1",
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "thinking",
                                "thinking": "checked "
                                + outgoing["messages"][0]["content"],
                                "signature": "sig-anthropic-meta",
                            },
                            {"type": "text", "text": "done"},
                        ],
                        "stop_reason": "end_turn",
                        "usage": {"input_tokens": 1, "output_tokens": 1},
                    },
                    request=httpx.Request("POST", upstream.url),
                )
            if protocol == "openai_responses":
                return httpx.Response(
                    200,
                    json={
                        "id": "resp-1",
                        "object": "response",
                        "status": "completed",
                        "output": [
                            {
                                "id": "rs-1",
                                "type": "reasoning",
                                "status": "completed",
                                "summary": [
                                    {
                                        "type": "summary_text",
                                        "text": outgoing["input"],
                                    }
                                ],
                                "encrypted_content": "enc-reasoning-1",
                            }
                        ],
                        "usage": {"input_tokens": 1, "output_tokens": 1},
                    },
                    request=httpx.Request("POST", upstream.url),
                )
            events = [
                {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {
                                "parts": [
                                    {"text": "thinking ", "thought": True},
                                ]
                            },
                        }
                    ]
                },
                {
                    "candidates": [
                        {
                            "index": 0,
                            "content": {
                                "parts": [
                                    {"text": "", "thoughtSignature": "sig-gemini-empty"}
                                ]
                            },
                            "finishReason": "STOP",
                        }
                    ]
                },
            ]
            return httpx.Response(
                200,
                content="".join(f"data: {json.dumps(event)}\n\n" for event in events),
                headers={"content-type": "text/event-stream"},
                request=httpx.Request("POST", upstream.url),
            )
        assert EMAIL not in body_bytes.decode()
        return httpx.Response(
            200,
            json=response_body(protocol, "ok"),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    path, first_body = request_body(protocol, EMAIL)
    if protocol == "gemini":
        stream_path = path.replace(":generateContent", ":streamGenerateContent?alt=sse")
        first = client.post(
            stream_path,
            headers=gateway_headers(key),
            json={**first_body, "stream": True},
        )
        assert first.status_code == 200, first.text
        followup = {
            "contents": [
                *first_body["contents"],
                {
                    "role": "model",
                    "parts": [
                        {
                            "text": "thinking ",
                            "thought": True,
                            "thoughtSignature": "sig-gemini-empty",
                        }
                    ],
                },
                {"role": "user", "parts": [{"text": "follow up"}]},
            ]
        }
    elif protocol == "anthropic":
        first = client.post(path, headers=gateway_headers(key), json=first_body)
        assert first.status_code == 200, first.text
        thinking_block = first.json()["content"][0]
        followup = {
            "model": "public-model",
            "max_tokens": 64,
            "messages": [
                *first_body["messages"],
                {
                    "role": "assistant",
                    "content": [
                        {**thinking_block, "cache_control": {"type": "ephemeral"}}
                    ],
                },
                {"role": "user", "content": "follow up"},
            ],
        }
    else:
        first = client.post(path, headers=gateway_headers(key), json=first_body)
        assert first.status_code == 200, first.text
        reasoning_item = dict(first.json()["output"][0])
        reasoning_item.pop("status", None)
        reasoning_item.pop("id", None)
        followup = {
            "model": "public-model",
            "input": [
                {"role": "user", "content": EMAIL},
                reasoning_item,
                {"role": "user", "content": "follow up"},
            ],
        }
    second = client.post(path, headers=gateway_headers(key), json=followup)
    assert second.status_code == 200, second.text
    assert calls == 2


def test_cross_protocol_signed_tool_conversion_does_not_fail_privacy_replay(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers)
    create_site(valid_site_payload(protocols=["gemini"], model_name="gemini-2.5-pro"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_gemini",
                "credential_id": "cred-1",
                "model_name": "gemini-2.5-pro",
                "enabled": True,
            }
        ],
    )

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        assert EMAIL not in body_bytes.decode()
        return httpx.Response(
            200,
            json=response_body("gemini", "ok"),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    response = client.post(
        "/v1/messages",
        headers=gateway_headers(key),
        json={
            "model": "public-model",
            "max_tokens": 64,
            "messages": [
                {"role": "user", "content": EMAIL},
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "call_1",
                            "name": "lookup",
                            "input": {"email": EMAIL},
                        }
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "call_1",
                            "content": "done",
                        }
                    ],
                },
            ],
        },
    )
    assert response.status_code == 200, response.text


def test_responses_stream_reasoning_preserves_item_variants_for_replay(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers)
    create_site(
        valid_site_payload(protocols=["openai_responses"], model_name="native-model")
    )
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_openai_responses",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            }
        ],
    )
    calls = 0

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal calls
        calls += 1
        outgoing = json.loads(body_bytes)
        if calls == 1:
            token = outgoing["input"]
            events = [
                {
                    "type": "response.output_item.done",
                    "output_index": 0,
                    "item": {
                        "id": "rs-stream-1",
                        "type": "reasoning",
                        "status": "completed",
                        "summary": [{"type": "summary_text", "text": token}],
                        "encrypted_content": "enc-stream-1",
                    },
                },
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp-stream-1",
                        "object": "response",
                        "status": "completed",
                        "output": [
                            {
                                "id": "rs-stream-1",
                                "type": "reasoning",
                                "status": "completed",
                                "summary": [],
                                "content": [],
                                "encrypted_content": "enc-stream-1",
                            }
                        ],
                    },
                },
            ]
            return httpx.Response(
                200,
                content="".join(
                    f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                    for event in events
                ),
                headers={"content-type": "text/event-stream"},
                request=httpx.Request("POST", upstream.url),
            )
        assert EMAIL not in body_bytes.decode()
        return httpx.Response(
            200,
            json=response_body("openai_responses", "ok"),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    first = client.post(
        "/v1/responses",
        headers=gateway_headers(key),
        json={"model": "public-model", "stream": True, "input": EMAIL},
    )
    assert first.status_code == 200, first.text
    followup = client.post(
        "/v1/responses",
        headers=gateway_headers(key),
        json={
            "model": "public-model",
            "input": [
                {"role": "user", "content": EMAIL},
                {
                    "type": "reasoning",
                    "id": None,
                    "summary": [{"type": "summary_text", "text": EMAIL}],
                    "content": [],
                    "encrypted_content": "enc-stream-1",
                },
                {"role": "user", "content": "follow up"},
            ],
        },
    )
    assert followup.status_code == 200, followup.text
    assert calls == 2


@pytest.mark.parametrize("storage_failure", [False, True])
def test_stream_reference_commit_and_storage_failure(
    client: TestClient,
    peer_client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    app_state: AppState,
    monkeypatch: pytest.MonkeyPatch,
    storage_failure: bool,
) -> None:
    """A completed stream can be resumed, and failed writes never complete."""
    configure(client, admin_headers)
    create_site(
        valid_site_payload(protocols=["openai_responses"], model_name="native-model")
    )
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_openai_responses",
                "credential_id": "cred-1",
                "model_name": "native-model",
                "enabled": True,
            }
        ],
    )
    key = create_gateway_key()
    token = ""

    class CompletionStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            delta = {
                "type": "response.output_text.delta",
                "item_id": "msg-1",
                "output_index": 0,
                "content_index": 0,
                "delta": "ready",
            }
            yield ("data: " + json.dumps(delta) + "\n\n").encode()
            completed = {
                "type": "response.completed",
                "response": response_body("openai_responses", token),
            }
            yield ("data: " + json.dumps(completed) + "\n\n").encode()

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal token
        if stream:
            token = json.loads(body_bytes)["input"]
            if storage_failure:
                monkeypatch.setattr(
                    app_state.privacy_history,
                    "save",
                    AsyncMock(side_effect=SQLAlchemyError("storage unavailable")),
                )
            return httpx.Response(
                200,
                stream=CompletionStream(),
                headers={"content-type": "text/event-stream"},
                request=httpx.Request("POST", upstream.url),
            )
        return httpx.Response(
            200,
            json=response_body("openai_responses", token),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/responses",
        headers=gateway_headers(key),
        json={"model": "public-model", "input": EMAIL, "stream": True},
    )
    assert response.status_code == 200, response.text
    if storage_failure:
        assert "response.completed" not in response.text
        assert "privacy_error" in response.text
        assert latest_log(client, admin_headers)["lifecycle_status"] == "failed"
        routes = client.get("/api/admin/routes", headers=admin_headers).json()
        assert not any(entry.get("last_error_category") for entry in routes["health"])
    else:
        assert "response.completed" in response.text
        followup = peer_client.post(
            "/v1/responses",
            headers=gateway_headers(key),
            json={
                "model": "public-model",
                "input": "continue",
                "previous_response_id": "resp-private",
            },
        )
        assert followup.status_code == 200, followup.text
        assert EMAIL in followup.text


@pytest.mark.parametrize("ndjson", [False, True])
def test_history_is_durable_when_completion_is_yielded(
    app_state: AppState, ndjson: bool
) -> None:
    """Stopping at a completion event must not skip persistence after the yield."""

    async def exercise() -> None:
        config = PrivacyConfig(enabled=True)
        context = PrivacyContext(
            config, settings.auth_secret_key, history=app_state.privacy_history
        )
        token = context.mask_text(EMAIL)
        terminal = {
            "type": "response.completed",
            "response": response_body("openai_responses", token),
        }

        async def upstream() -> AsyncIterator[bytes]:
            yield (
                json.dumps(terminal) + "\n"
                if ndjson
                else "data: " + json.dumps(terminal) + "\n\n"
            ).encode()
            raise AssertionError("The consumer must stop at the completion event")

        capture = StreamCapture(capture_body=False, deadline=RequestDeadline(0, 0, 0))
        stream = restore_privacy_stream(
            upstream(), context, ProtocolKind.OPENAI_RESPONSES, capture, ndjson=ndjson
        )
        try:
            assert b"response.completed" in await anext(stream)
            peer = PrivacyContext(
                config,
                settings.auth_secret_key,
                history=PrivacyHistory(
                    app_state.session_factory, settings.auth_secret_key
                ),
            )
            await peer.load_references({"previous_response_id": "resp-private"})
            assert peer.restore_text(token) == EMAIL
        finally:
            await stream.aclose()

    run_async(exercise())


def test_history_merges_concurrent_snapshots_and_recovers_after_eviction(
    app_state: AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent workers retain both mappings and an evicted request can finish."""
    monkeypatch.setattr(history_store, "HISTORY_MAX_SESSIONS", 1)

    async def exercise() -> None:
        history = app_state.privacy_history
        peer = PrivacyHistory(app_state.session_factory, settings.auth_secret_key)
        config = PrivacyConfig(enabled=True)
        first = PrivacyContext(
            config, settings.auth_secret_key, history=history, session_id="shared"
        )
        first_token = first.mask_text(EMAIL)
        await first.persist_history()
        second = PrivacyContext(
            config, settings.auth_secret_key, history=peer, session_id="shared"
        )
        await second.load_references({})
        assert second.mask_text(EMAIL) == first_token
        second_token = second.mask_text("other@example.test")
        third = PrivacyContext(
            config, settings.auth_secret_key, history=history, session_id="shared"
        )
        await third.load_references({})
        third_token = third.mask_text("third@example.test")
        await asyncio.gather(second.persist_history(), third.persist_history())
        combined = await peer.load("preview", first.scope, [])
        assert combined.mapping == {
            first_token: EMAIL,
            second_token: "other@example.test",
            third_token: "third@example.test",
        }
        await first.load_references({})
        other = PrivacyContext(
            config, settings.auth_secret_key, history=peer, session_id="other"
        )
        other.mask_text("new@example.test")
        await other.persist_history()
        assert (await peer.load("preview", first.scope, [])).mapping is None
        first.restore(
            response_body("openai_responses", first_token),
            ProtocolKind.OPENAI_RESPONSES,
        )
        await first.persist_history()
        resumed = PrivacyContext(config, settings.auth_secret_key, history=peer)
        await resumed.load_references({"previous_response_id": "resp-private"})
        assert resumed.restore_text(first_token) == EMAIL
        assert resumed.restore_text(second_token) == "other@example.test"
        assert (await peer.load("preview", other.scope, [])).mapping is None

    run_async(exercise())


def test_history_expiry_slides_with_access(
    app_state: AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An active session survives its creation deadline and expires after idle time."""
    current_time = datetime(2026, 1, 1, tzinfo=UTC)

    class HistoryClock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return current_time

    monkeypatch.setattr(history_store, "datetime", HistoryClock)

    async def exercise() -> None:
        nonlocal current_time
        history = app_state.privacy_history
        await history.save(
            "gateway", "scope", {"token": EMAIL}, {("response", "response"): None}
        )
        current_time += timedelta(days=6)
        assert (
            await history.load("gateway", None, [("response", "response")])
        ).mapping == {"token": EMAIL}
        current_time += timedelta(days=2)
        assert (
            await history.load("gateway", None, [("response", "response")])
        ).mapping == {"token": EMAIL}
        current_time += timedelta(days=8)
        expired = await history.load("gateway", None, [("response", "response")])
        assert expired.mapping is None and not expired.references
        async with app_state.session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count()).select_from(PrivacyHistoryMappingEntity)
                )
                == 0
            )
            assert (
                await session.scalar(
                    select(func.count()).select_from(PrivacyHistoryReferenceEntity)
                )
                == 0
            )

    run_async(exercise())


@pytest.mark.parametrize("reference_kind", ["signature", "response"])
@pytest.mark.parametrize("tampering", ["truncated", "scope"])
def test_history_authenticates_reference_scope_and_ciphertext(
    app_state: AppState, reference_kind: PrivacyHistoryKind, tampering: str
) -> None:
    """Corrupt reference rows cannot restore another session's private mapping."""

    async def exercise() -> None:
        history = app_state.privacy_history
        await history.save(
            "gateway",
            "scope-a",
            {"token": EMAIL},
            {
                (reference_kind, "reference-a"): "[]"
                if reference_kind == "signature"
                else None
            },
        )
        await history.save("gateway", "scope-b", {"token": "other@example.test"}, {})
        async with app_state.session_factory.begin() as session:
            row = await session.scalar(select(PrivacyHistoryReferenceEntity))
            if tampering == "scope":
                row.session_id = "scope-b"
            else:
                row.encrypted_node = b"short"
        with pytest.raises(PrivacyHistoryUnavailableError):
            await history.load("gateway", None, [(reference_kind, "reference-a")])

    run_async(exercise())


@pytest.mark.parametrize(
    "limit", ["HISTORY_MAX_BYTES", "HISTORY_MAX_REFERENCES_PER_SESSION"]
)
def test_history_limit_rolls_back_without_losing_existing_references(
    app_state: AppState, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    """An oversized update leaves previously committed history readable."""

    async def exercise() -> None:
        history = app_state.privacy_history
        await history.save(
            "gateway", "scope", {"token": EMAIL}, {("response", "old"): None}
        )
        monkeypatch.setattr(history_store, limit, 1)
        with pytest.raises(PrivacyHistoryLimitError):
            await history.save(
                "gateway",
                "scope",
                {"new-token": "other@example.test"},
                {("response", "new"): None},
            )
        snapshot = await history.load("gateway", None, [("response", "old")])
        assert snapshot.mapping == {"token": EMAIL}
        assert (
            await history.load("gateway", None, [("response", "new")])
        ).mapping is None

    run_async(exercise())


def test_synthetic_signature_does_not_claim_another_session(
    app_state: AppState,
) -> None:
    """Shared converter signatures preserve masking across unrelated conversations."""

    async def exercise() -> None:
        for session_id in ("first", "second"):
            context = PrivacyContext(
                PrivacyConfig(enabled=True),
                settings.auth_secret_key,
                history=app_state.privacy_history,
                session_id=session_id,
            )
            token = context.mask_text(EMAIL)
            response = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": EMAIL,
                                    "thoughtSignature": DUMMY_THOUGHT_SIGNATURE,
                                }
                            ]
                        }
                    }
                ]
            }
            prepared = context.prepare(response, ProtocolKind.GEMINI)
            assert prepared["candidates"][0]["content"]["parts"][0]["text"] == token
            restored = context.restore(prepared, ProtocolKind.GEMINI)
            await context.persist_history()
            assert restored["candidates"][0]["content"]["parts"][0]["text"] == EMAIL

    run_async(exercise())


def test_empty_session_without_references_does_not_store_history(
    app_state: AppState,
) -> None:
    """An empty session header cannot create unreachable persisted mappings."""

    async def exercise() -> None:
        context = PrivacyContext(
            PrivacyConfig(enabled=True),
            settings.auth_secret_key,
            history=app_state.privacy_history,
            session_id="",
        )
        await context.load_references({})
        context.mask_text(EMAIL)
        await context.persist_history()

    run_async(exercise())
    assert privacy_history_session_count(app_state) == 0


def test_history_waiters_do_not_exhaust_database_connections(
    app_state: AppState,
) -> None:
    """Concurrent history writes leave pool connections available to other services."""
    active_connections = 0
    peak_connections = 0

    def checkout(connection: Any, record: Any, proxy: Any) -> None:
        nonlocal active_connections, peak_connections
        active_connections += 1
        peak_connections = max(peak_connections, active_connections)

    def checkin(connection: Any, record: Any) -> None:
        nonlocal active_connections
        active_connections -= 1

    async def exercise() -> None:
        history = app_state.privacy_history
        await asyncio.gather(
            *(
                history.save("gateway", "scope", {f"token-{index}": EMAIL}, {})
                for index in range(16)
            )
        )
        snapshot = await history.load("gateway", "scope", [])
        assert snapshot.mapping == {f"token-{index}": EMAIL for index in range(16)}

    event.listen(app_state.engine.sync_engine, "checkout", checkout)
    event.listen(app_state.engine.sync_engine, "checkin", checkin)
    try:
        run_async(exercise())
    finally:
        event.remove(app_state.engine.sync_engine, "checkout", checkout)
        event.remove(app_state.engine.sync_engine, "checkin", checkin)
    assert peak_connections == 1
    assert active_connections == 0


def test_history_skips_unchanged_presend_mapping_but_restores_after_eviction(
    app_state: AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unchanged requests skip duplicate writes but responses restore evicted snapshots."""
    save = AsyncMock(wraps=app_state.privacy_history.save)
    monkeypatch.setattr(app_state.privacy_history, "save", save)

    async def exercise() -> None:
        context = PrivacyContext(
            PrivacyConfig(enabled=True),
            settings.auth_secret_key,
            history=app_state.privacy_history,
            session_id="session",
        )
        context.mask_text(EMAIL)
        await context.persist_history(only_changes=True)
        assert save.await_count == 1
        resumed = PrivacyContext(
            PrivacyConfig(enabled=True),
            settings.auth_secret_key,
            history=app_state.privacy_history,
            session_id="session",
        )
        await resumed.load_references({})
        await resumed.persist_history(only_changes=True)
        assert save.await_count == 1
        resumed.mask_text("other@example.test")
        await resumed.persist_history(only_changes=True)
        assert save.await_count == 2
        await app_state.privacy_history.clear()
        await resumed.persist_history()
        assert save.await_count == 3
        assert (
            await app_state.privacy_history.load("preview", resumed.scope, [])
        ).mapping == resumed.mapping

    run_async(exercise())


def test_history_capacity_accounts_for_reference_replacement(
    app_state: AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replacing a reference updates its session size without evicting valid history."""

    async def exercise() -> None:
        history = app_state.privacy_history
        await history.save(
            "gateway", "scope", {"token": EMAIL}, {("signature", "same"): "x" * 1000}
        )
        await history.save("gateway", "other", {}, {("response", "other"): None})
        async with app_state.session_factory() as session:
            size_before = await session.scalar(
                select(func.sum(PrivacyHistorySessionEntity.size_bytes))
            )
        monkeypatch.setattr(history_store, "HISTORY_MAX_BYTES", size_before)
        await history.save(
            "gateway", "scope", {"token": EMAIL}, {("signature", "same"): "x"}
        )
        await history.save(
            "gateway", "scope", {"token": EMAIL}, {("signature", "same"): "x" * 1000}
        )
        assert (await history.load("gateway", None, [("response", "other")])).references
        async with app_state.session_factory() as session:
            assert (
                await session.scalar(
                    select(func.sum(PrivacyHistorySessionEntity.size_bytes))
                )
                == size_before
            )
        with pytest.raises(PrivacyHistoryLimitError):
            await history.save(
                "gateway", "scope", {}, {("signature", "same"): "x" * (size_before + 1)}
            )
        assert (await history.load("gateway", None, [("response", "other")])).references
        assert (
            await history.load("gateway", None, [("signature", "same")])
        ).references == {("signature", "same"): "x" * 1000}

    run_async(exercise())


def test_history_active_load_is_read_only_and_save_verifies_unknown_mappings(
    app_state: AppState,
) -> None:
    """Recent active loads skip write locks while saves still verify unverified entries."""
    statements: list[str] = []

    def before_execute(
        connection: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        statements.append(statement.lstrip().split(None, 1)[0].upper())

    async def exercise() -> None:
        history = app_state.privacy_history
        await history.save("gateway", "scope", {"[[Le111111111]]": EMAIL}, {})
        statements.clear()
        event.listen(
            app_state.engine.sync_engine, "before_cursor_execute", before_execute
        )
        try:
            loaded = await history.load("gateway", "scope", [])
            assert loaded.mapping == {"[[Le111111111]]": EMAIL}
        finally:
            event.remove(
                app_state.engine.sync_engine, "before_cursor_execute", before_execute
            )
        assert statements == ["SELECT"]

        with pytest.raises(PrivacyHistoryUnavailableError):
            await history.save(
                "gateway",
                "scope",
                {"[[Le111111111]]": "tampered@example.test"},
                {},
                known_placeholders=frozenset(),
            )

    run_async(exercise())


def test_compact_placeholder_collision_expansion_and_overflow() -> None:
    """Compact placeholders expand from 9 to 18 digits on collision and fail closed past 18."""
    context = PrivacyContext(PrivacyConfig(enabled=True), "collision-secret")
    seed_context = PrivacyContext(PrivacyConfig(enabled=True), "collision-secret")
    seed_context.scope = context.scope
    base_token = seed_context.mask_text(EMAIL)
    prefix = base_token[:4]
    digits = base_token[4:-2]
    assert len(digits) == 9

    probe_context = PrivacyContext(PrivacyConfig(enabled=True), "collision-secret")
    probe_context.scope = context.scope
    probe_context.mapping = {
        f"{prefix}{digits}]]": "collision-9@example.test",
    }
    expanded_12 = probe_context.mask_text(EMAIL)
    assert expanded_12.startswith(prefix) and expanded_12.endswith("]]")
    assert len(expanded_12[4:-2]) == 12
    full_digits_prefix = expanded_12[4:-2]

    probe_15 = PrivacyContext(PrivacyConfig(enabled=True), "collision-secret")
    probe_15.scope = context.scope
    probe_15.mapping = {
        f"{prefix}{full_digits_prefix[:9]}]]": "c9@example.test",
        f"{prefix}{full_digits_prefix}]]": "c12@example.test",
    }
    expanded_15 = probe_15.mask_text(EMAIL)
    assert len(expanded_15[4:-2]) == 15
    digits_15 = expanded_15[4:-2]

    probe_18 = PrivacyContext(PrivacyConfig(enabled=True), "collision-secret")
    probe_18.scope = context.scope
    probe_18.mapping = {
        f"{prefix}{digits_15[:9]}]]": "c9@example.test",
        f"{prefix}{digits_15[:12]}]]": "c12@example.test",
        f"{prefix}{digits_15}]]": "c15@example.test",
    }
    expanded_18 = probe_18.mask_text(EMAIL)
    assert len(expanded_18[4:-2]) == 18
    assert probe_18.restore_text(expanded_18) == EMAIL

    probe_18.mapping[expanded_18] = "c18@example.test"
    probe_18._placeholder_cache.clear()
    probe_18._known_values_count = -1
    with pytest.raises(PrivacyError, match="collision"):
        probe_18.mask_text(EMAIL)


def test_stream_fragmentation_placeholder_boundaries() -> None:
    """Streaming restoration handles split boundaries for compact placeholders."""

    async def exercise() -> None:
        context = PrivacyContext(PrivacyConfig(enabled=True), "stream-boundary-test")
        first_token = context.mask_text(EMAIL)
        second_token = context.mask_text("second@example.test")

        chunks = [
            f"{first_token[:1]}",
            f"{first_token[1:2]}",
            f"{first_token[2:6]}",
            f"{first_token[6:-2]}",
            f"{first_token[-2:]}{second_token[:5]}",
            f"{second_token[5:-1]}",
            f"{second_token[-1:]} [[unknown]] [",
            "[literal] [[Le000000000]]",
        ]
        sse_frames = "".join(
            "data: "
            + json.dumps(
                {
                    "choices": [
                        {"index": 0, "delta": {"content": part}, "finish_reason": None}
                    ]
                }
            )
            + "\n\n"
            for part in chunks
        ) + (
            "data: "
            + json.dumps(
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            )
            + "\n\ndata: [DONE]\n\n"
        )

        async def byte_chunks() -> AsyncIterator[bytes]:
            encoded = sse_frames.encode()
            for offset in range(0, len(encoded), 5):
                yield encoded[offset : offset + 5]

        capture = StreamCapture(
            capture_body=False,
            chat_expected_choices=1,
            deadline=RequestDeadline(0.0, 10.0, 10.0),
            detection_rules=(),
        )
        restored_bytes = b"".join(
            [
                chunk
                async for chunk in restore_privacy_stream(
                    byte_chunks(),
                    context,
                    ProtocolKind.OPENAI_CHAT,
                    capture,
                    ndjson=False,
                )
            ]
        ).decode()
        restored_text = "".join(
            choice.get("delta", {}).get("content", "")
            for line in restored_bytes.splitlines()
            if line.startswith("data: ") and line != "data: [DONE]"
            for choice in json.loads(line[6:]).get("choices", [])
        )
        assert (
            restored_text
            == f"{EMAIL}second@example.test [[unknown]] [[literal] [[Le000000000]]"
        )

    run_async(exercise())


def test_disabled_privacy_context_skips_detector_and_leaves_content_untouched() -> None:
    """Disabled PrivacyContext avoids constructing PrivacyDetector and acts as a no-op."""
    context = PrivacyContext(PrivacyConfig(enabled=False), "disabled-secret")
    assert context.detector is None
    assert context.status == "disabled"
    assert context.mask_text(f"{EMAIL} {SECRET}") == f"{EMAIL} {SECRET}"
    assert context.restore_text("[[Le123456789]]") == "[[Le123456789]]"
    payload = {"messages": [{"role": "user", "content": EMAIL}]}
    assert context.prepare(payload, ProtocolKind.OPENAI_CHAT) is payload
    assert context.restore(payload, ProtocolKind.OPENAI_CHAT) is payload


def test_sealed_history_compression_limits_and_corruption(
    app_state: AppState,
) -> None:
    """Compressed sealed history enforces logical byte limits and fails closed on corruption."""

    async def exercise() -> None:
        history = app_state.privacy_history
        context = PrivacyContext(
            PrivacyConfig(enabled=True),
            "sealed-compression-secret",
            history=history,
            session_id="sealed-session",
        )
        long_text = "x" * 2048
        node = {
            "type": "thinking",
            "thinking": long_text,
            "signature": "sig-compressed-1",
        }
        context.restore({"content": [node]}, ProtocolKind.ANTHROPIC)
        assert context.sealed["sig-compressed-1"].startswith(b"\x01")
        assert context.sealed_bytes == len(json.dumps([node], ensure_ascii=True))
        await context.persist_history()

        resumed = PrivacyContext(
            PrivacyConfig(enabled=True),
            "sealed-compression-secret",
            history=history,
            session_id="sealed-session",
        )
        await resumed.load_references(
            {"messages": [{"role": "assistant", "content": [node]}]}
        )
        assert resumed.sealed_bytes == context.sealed_bytes
        resumed.sealed["sig-compressed-1"] = b"\x01corrupted-zlib-payload"
        with pytest.raises(PrivacyError) as exc_info:
            resumed.prepare(
                {"messages": [{"role": "assistant", "content": [node]}]},
                ProtocolKind.ANTHROPIC,
            )
        assert exc_info.value.status == "history_error"

    run_async(exercise())


def test_prefilter_rules_preserve_kv_and_bearer_detection() -> None:
    """Prefiltered kv_secrets and Bearer/Basic rules detect mixed-case and Chinese secrets."""
    context = PrivacyContext(PrivacyConfig(enabled=True), "prefilter-secret")
    samples = [
        "Authorization: bearer Abc12345_token",
        "authorization: BASIC ZGVtbzpwYXNz",
        "Api_Key = my_secret_value_123",
        "密码：hunter2_secret",
        'accessToken: "quoted-secret-999"',
    ]
    for sample in samples:
        masked = context.mask_text(sample)
        assert masked != sample
        assert context.restore_text(masked) == sample
