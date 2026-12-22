from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from time import thread_time
from typing import Any

import httpx
import pytest
from conftest import gateway_headers, run_async, valid_site_payload
from fastapi.testclient import TestClient
from lens_backend.models.settings import SettingItem
from lens_backend.service.app_state import AppState
from lens_backend.service.privacy_context import PrivacyContext
from lens_backend.service.proxy import proxy_upstream
from lens_backend.service.runtime_types import RequestDeadline
from lens_backend.service.streaming.capture import StreamCapture
from lens_backend.service.streaming.privacy import restore_privacy_stream
from lens_backend.upstream_request import UpstreamRequest
from lens_gateway.core.privacy_rules import PrivacyDetector, PrivacyError
from lens_gateway.models.privacy import PrivacyConfig
from lens_gateway.models.protocols import ProtocolKind

EMAIL = "person@example.test"
SECRET = "sk-proj-" + "a1b2c3d4" * 5
PRIVACY_PLACEHOLDER_PATTERN = re.compile(r"\[\[L[ceijkpsx]\d{9,18}\]\]")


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
            "lens_backend.service.streaming.capture._STREAM_CONTENT_CAPTURE_LIMIT_BYTES",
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
    preview = client.post(
        "/api/admin/settings/privacy/preview",
        headers=admin_headers,
        json={"text": EMAIL, "config": {"enabled": True}},
    )
    assert preview.status_code == 200, preview.text
    preview_payload = preview.json()
    assert EMAIL not in preview_payload["text"]
    assert preview_payload["hits"][0]["items"][0]["original"] == EMAIL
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
    """Tool data can use the same field names as signed protocol history."""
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
        "signature": EMAIL,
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
                            "response": {"content": SECRET, "thoughtSignature": EMAIL},
                        }
                    }
                ],
            },
        ]
    history_field = {
        "openai_chat": "messages",
        "openai_responses": "input",
        "anthropic": "messages",
        "gemini": "contents",
    }[protocol]
    if protocol == "openai_chat":
        body[history_field].extend(
            [
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_2",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": "{}"},
                        },
                        {
                            "id": "call_3",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": "{}"},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "call_2", "content": EMAIL},
                {
                    "role": "tool",
                    "tool_call_id": "call_3",
                    "content": "second@example.test",
                },
            ]
        )
        current_count = 2
    else:
        body[history_field].append(
            {"role": "user", "content": EMAIL}
            if protocol != "gemini"
            else {"role": "user", "parts": [{"text": EMAIL}]}
        )
        current_count = 1
    prior_entries = json.loads(json.dumps(body[history_field][:-current_count]))

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        outgoing = json.loads(body_bytes)
        serialized = json.dumps(outgoing)
        current_entries = outgoing[history_field][-current_count:]
        assert outgoing[history_field][:-current_count] == prior_entries
        assert SECRET in json.dumps(outgoing[history_field][:-current_count])
        assert all(
            "second@example.test" not in json.dumps(entry) for entry in current_entries
        )
        if protocol == "openai_chat":
            assert all(
                PRIVACY_PLACEHOLDER_PATTERN.fullmatch(entry["content"])
                for entry in current_entries
            )
        else:
            assert SECRET not in json.dumps(current_entries[-1])
        assert "otherwise-unrecognized" in serialized
        assert EMAIL in json.dumps(outgoing[history_field][:-current_count])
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


def test_malformed_chat_history_does_not_crash_when_privacy_is_enabled(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[
        ..., tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers)
    _, _, gateway_key = create_site_group_and_key(model_name="public-model")
    sent: list[dict[str, Any]] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        sent.append(json.loads(body_bytes))
        return httpx.Response(
            400,
            json={"error": {"message": "invalid message"}},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)

    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(gateway_key),
        json={
            "model": "public-model",
            "messages": [None, {"role": "user", "content": EMAIL}],
        },
    )

    assert response.status_code == 400, response.text
    assert sent[0]["messages"][0] is None


def test_privacy_setting_refreshes_across_application_instances(
    client: TestClient,
    peer_client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[
        ..., tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers, enabled=False)
    _, _, gateway_key = create_site_group_and_key(model_name="public-model")
    sent: list[dict[str, Any]] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        sent.append(json.loads(body_bytes))
        return httpx.Response(
            200,
            json=response_body("openai_chat", "ok"),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    headers = gateway_headers(gateway_key)
    request_body = {
        "model": "public-model",
        "messages": [{"role": "user", "content": EMAIL}],
    }

    first = peer_client.post("/v1/chat/completions", headers=headers, json=request_body)
    assert first.status_code == 200, first.text
    assert EMAIL in json.dumps(sent[0])

    configure(client, admin_headers, enabled=True)
    second = peer_client.post(
        "/v1/chat/completions", headers=headers, json=request_body
    )

    assert second.status_code == 200, second.text
    assert EMAIL not in json.dumps(sent[1])
    assert PRIVACY_PLACEHOLDER_PATTERN.search(json.dumps(sent[1]))


def test_privacy_toggle_uses_only_the_current_responses_request(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers, enabled=False)
    create_site(valid_site_payload(protocols=["openai_responses"], model_name="native"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_openai_responses",
                "credential_id": "cred-1",
                "model_name": "native",
                "enabled": True,
            }
        ],
    )
    sent: list[dict[str, Any]] = []
    followup_token = ""

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal followup_token
        outgoing = json.loads(body_bytes)
        sent.append(outgoing)
        if len(sent) == 1:
            text = EMAIL
        elif len(sent) == 2:
            serialized = json.dumps(outgoing)
            assert outgoing["previous_response_id"] == "resp-1"
            assert EMAIL not in serialized
            assert "first-new@example.test" not in serialized
            assert "next@example.test" not in serialized
            tokens = PRIVACY_PLACEHOLDER_PATTERN.findall(serialized)
            assert len(set(tokens)) == 2
            assert all(
                PRIVACY_PLACEHOLDER_PATTERN.fullmatch(entry)
                for entry in outgoing["input"]
            )
            followup_token = outgoing["input"][1]
            text = followup_token
        elif len(sent) == 3:
            assert outgoing["previous_response_id"] == "resp-2"
            assert EMAIL in json.dumps(outgoing)
            assert outgoing["input"] == EMAIL
            text = followup_token
        else:
            assert outgoing["previous_response_id"] == f"resp-{len(sent) - 1}"
            assert EMAIL not in json.dumps(outgoing)
            assert len(PRIVACY_PLACEHOLDER_PATTERN.findall(json.dumps(outgoing))) == 1
            text = followup_token
        response = response_body("openai_responses", text)
        response["id"] = f"resp-{len(sent)}"
        return httpx.Response(
            200, json=response, request=httpx.Request("POST", upstream.url)
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    path = "/v1/responses"
    first = client.post(
        path,
        headers=gateway_headers(key),
        json={"model": "public-model", "input": EMAIL},
    )
    assert first.status_code == 200, first.text
    assert first.json()["output"][0]["content"][0]["text"] == EMAIL
    assert sent[0]["input"] == EMAIL

    configure(client, admin_headers, enabled=True)
    second = client.post(
        path,
        headers=gateway_headers(key),
        json={
            "model": "public-model",
            "previous_response_id": first.json()["id"],
            "input": ["first-new@example.test", "next@example.test"],
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["output"][0]["content"][0]["text"] == "next@example.test"

    configure(client, admin_headers, enabled=False)
    third = client.post(
        path,
        headers=gateway_headers(key),
        json={
            "model": "public-model",
            "previous_response_id": second.json()["id"],
            "input": EMAIL,
        },
    )
    assert third.status_code == 200, third.text
    assert third.json()["output"][0]["content"][0]["text"] == followup_token
    assert sent[2]["input"] == EMAIL

    configure(client, admin_headers, enabled=True)
    fourth = client.post(
        path,
        headers=gateway_headers(key),
        json={
            "model": "public-model",
            "previous_response_id": third.json()["id"],
            "input": "private@example.test",
        },
    )
    assert fourth.status_code == 200, fourth.text
    assert sent[3]["previous_response_id"] == "resp-3"
    assert "private@example.test" not in json.dumps(sent[3])
    assert len(sent) == 4


def test_privacy_toggle_preserves_anthropic_tool_exchange(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers, enabled=False)
    create_site(valid_site_payload(protocols=["anthropic"], model_name="native"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_anthropic",
                "credential_id": "cred-1",
                "model_name": "native",
                "enabled": True,
            }
        ],
    )
    tool_use = {
        "type": "tool_use",
        "id": "call_1",
        "name": "lookup",
        "input": {"email": EMAIL, "query": "find account"},
    }
    tool_result = {
        "type": "tool_result",
        "tool_use_id": "call_1",
        "content": EMAIL,
    }
    sent: list[dict[str, Any]] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        outgoing = json.loads(body_bytes)
        sent.append(outgoing)
        if len(sent) == 2:
            assert outgoing["messages"][0]["content"] == EMAIL
            assert outgoing["messages"][1]["content"] == first.json()["content"]
            current_user_content = outgoing["messages"][2]["content"]
            tool_result_token = PRIVACY_PLACEHOLDER_PATTERN.fullmatch(
                current_user_content[0]["content"]
            )
            user_text_token = PRIVACY_PLACEHOLDER_PATTERN.fullmatch(
                current_user_content[1]["text"]
            )
            assert tool_result_token and user_text_token
            assert "new@example.test" not in json.dumps(outgoing)
            assistant_content = outgoing["messages"][1]["content"]
            call = next(
                block for block in assistant_content if block["type"] == "tool_use"
            )
            result = outgoing["messages"][2]["content"][0]
            assert any(block.get("type") == "thinking" for block in assistant_content)
            assert call["id"] == result["tool_use_id"] == "call_1"
            assert call["name"] == "lookup"
            assert call["input"]["email"] == EMAIL
            assert result["content"] == tool_result_token.group()
        response = response_body("anthropic", "ordinary reply")
        if len(sent) == 1:
            response["content"] = [
                {
                    "type": "thinking",
                    "thinking": EMAIL,
                    "signature": "unverifiable-signature",
                },
                tool_use,
            ]
        elif len(sent) == 2:
            token = PRIVACY_PLACEHOLDER_PATTERN.findall(json.dumps(outgoing))[-1]
            response["content"] = [
                {
                    "type": "thinking",
                    "thinking": f"checking {token}",
                    "signature": "response-signature",
                },
                {"type": "text", "text": f"ordinary reply {token}"},
            ]
        return httpx.Response(
            200,
            json=response,
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    path = "/v1/messages"
    first = client.post(
        path,
        headers=gateway_headers(key),
        json={
            "model": "public-model",
            "max_tokens": 64,
            "messages": [{"role": "user", "content": EMAIL}],
        },
    )
    assert first.status_code == 200, first.text
    assert sent[0]["messages"][0]["content"] == EMAIL

    history = [
        {"role": "user", "content": EMAIL},
        {
            "role": "assistant",
            "content": first.json()["content"],
        },
        {
            "role": "user",
            "content": [tool_result, {"type": "text", "text": "new@example.test"}],
        },
    ]
    configure(client, admin_headers, enabled=True)
    second = client.post(
        path,
        headers=gateway_headers(key),
        json={"model": "public-model", "max_tokens": 64, "messages": history},
    )
    assert second.status_code == 200, second.text
    assert (
        second.json()["content"][0]["thinking"]
        == "checking " + PRIVACY_PLACEHOLDER_PATTERN.findall(json.dumps(sent[1]))[-1]
    )
    assert second.json()["content"][1]["text"] == "ordinary reply new@example.test"
    current_input = sent[1]["messages"][-1]["content"]
    assert PRIVACY_PLACEHOLDER_PATTERN.fullmatch(current_input[0]["content"])
    assert PRIVACY_PLACEHOLDER_PATTERN.fullmatch(current_input[1]["text"])

    configure(client, admin_headers, enabled=False)
    third = client.post(
        path,
        headers=gateway_headers(key),
        json={
            "model": "public-model",
            "max_tokens": 64,
            "messages": [
                *history,
                {"role": "assistant", "content": second.json()["content"]},
                {"role": "user", "content": "continue normally"},
            ],
        },
    )
    assert third.status_code == 200, third.text
    assert sent[2]["messages"][3]["content"] == second.json()["content"]
    assert sent[2]["messages"][-1]["content"] == "continue normally"


def test_privacy_masks_new_message_without_rewriting_signed_history(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers, enabled=True)
    create_site(valid_site_payload(protocols=["anthropic"], model_name="native"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_anthropic",
                "credential_id": "cred-1",
                "model_name": "native",
                "enabled": True,
            }
        ],
    )
    sent: list[dict[str, Any]] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        sent.append(json.loads(body_bytes))
        return httpx.Response(
            200,
            json=response_body("anthropic", "unexpected"),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/messages",
        headers=gateway_headers(create_gateway_key()),
        json={
            "model": "public-model",
            "max_tokens": 64,
            "messages": [
                {"role": "user", "content": "continue"},
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "thinking",
                            "thinking": EMAIL,
                            "signature": "unverifiable-signature",
                        }
                    ],
                },
                {"role": "user", "content": EMAIL},
            ],
        },
    )
    assert response.status_code == 200, response.text
    assert sent[0]["messages"][1]["content"][0] == {
        "type": "thinking",
        "thinking": EMAIL,
        "signature": "unverifiable-signature",
    }
    assert PRIVACY_PLACEHOLDER_PATTERN.fullmatch(sent[0]["messages"][2]["content"])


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


def test_jev_privacy_masks_state_questions_and_restores_answer_legend(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, admin_headers)
    create_site(valid_site_payload(protocols=["jev"], model_name="jev-latest"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_jev",
                "credential_id": "cred-1",
                "model_name": "jev-latest",
                "enabled": True,
            }
        ],
    )
    body = {
        "model": "public-model",
        "state": {
            "ticket": f"Contact {EMAIL} about {SECRET}",
            "history": [f"Also {EMAIL}"],
        },
        "questions": {
            "billing": {
                "type": "noul",
                "instructions": f"Is this from {EMAIL}?",
                "criteria": {"true": f"Contains {SECRET}", "false": "Other"},
            },
            "team": {
                "type": "choice",
                "instructions": "Which team should handle this?",
                "criteria": {
                    "billing": f"Billing contact {EMAIL}",
                    "technical": "Technical issue",
                },
            },
            "urgency": {
                "type": "score",
                "instructions": "How urgent is this?",
                "criteria": [f"Email {EMAIL}", "This week", "Today"],
            },
        },
        "assets": {
            "photo": {
                "type": "image",
                "format": "png",
                "data_base64": "A" * 400,
            }
        },
        "stream": False,
    }

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        assert stream is False
        assert EMAIL.encode() not in body_bytes
        assert SECRET.encode() not in body_bytes
        assert b"[[L" in body_bytes
        masked = json.loads(body_bytes)
        assert masked["assets"] == body["assets"]
        assert list(masked["questions"]) == ["billing", "team", "urgency"]
        assert list(masked["questions"]["team"]["criteria"]) == [
            "billing",
            "technical",
        ]
        assert set(masked["questions"]["billing"]["criteria"]) == {"true", "false"}
        assert EMAIL not in json.dumps(masked["state"])
        assert SECRET not in json.dumps(masked["state"])
        assert EMAIL not in json.dumps(masked["questions"])
        assert SECRET not in json.dumps(masked["questions"])
        urgency_levels = masked["questions"]["urgency"]["criteria"]
        return httpx.Response(
            200,
            json={
                "model": "jev-1.16.0",
                "answers": {
                    "billing": {"type": "noul", "noul": 0.9},
                    "team": {
                        "type": "choice",
                        "choice": "billing",
                        "confidence": 0.8,
                        "probabilities": {"billing": 0.8, "technical": 0.2},
                    },
                    "urgency": {
                        "type": "score",
                        "score": 1.0,
                        "confidence": 0.7,
                        "legend": {
                            "0": urgency_levels[0],
                            "1": urgency_levels[1],
                            "2": urgency_levels[2],
                        },
                        "probabilities": {"0": 0.2, "1": 0.8, "2": 0.0},
                    },
                },
                "usage": {"input_tokens": 12, "output_tokens": 3},
            },
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/systemone",
        headers=gateway_headers(create_gateway_key()),
        json=body,
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["answers"]["urgency"]["legend"] == {
        "0": f"Email {EMAIL}",
        "1": "This week",
        "2": "Today",
    }
    log = latest_log(client, admin_headers)
    assert log["privacy_status"] == "checked"
    originals = {
        item["original"] for hit in log["privacy_summary"] for item in hit["items"]
    }
    assert {EMAIL, SECRET} <= originals
    assert EMAIL in log["request_content"]
    assert SECRET in log["request_content"]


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
@pytest.mark.parametrize("action", ["mask", "warn"])
def test_stream_signed_content_is_restored_within_the_request(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    protocol: str,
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
    signed = {}
    response_token = ""

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        nonlocal response_token
        token = (
            EMAIL
            if action == "warn"
            else PRIVACY_PLACEHOLDER_PATTERN.search(body_bytes.decode()).group()
        )
        response_token = token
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
        assert thinking == response_token + " vendor-context"
    else:
        assert response_token in response.text, response.text
    assert "sig-stream" in response.text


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
        PrivacyConfig(enabled=True, regex_rules=[{"pattern": "private-value"}])
    )
    assert "private-value" not in context.mask_text("private-value")
    assert "another-value" not in context.mask_text("another-value", "password")


def test_restoration_uses_current_mapping_and_preserves_unknown_tokens() -> None:
    """Restoration must see newly added mappings and keep unknown tokens literal."""
    context = PrivacyContext(PrivacyConfig(enabled=True))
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
        assert "call_1" in body_bytes.decode()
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
                {"role": "user", "content": EMAIL},
            ],
        },
    )
    assert response.status_code == 200, response.text


def test_stream_fragmentation_placeholder_boundaries() -> None:
    """Streaming restoration handles split boundaries for compact placeholders."""

    async def exercise() -> None:
        context = PrivacyContext(PrivacyConfig(enabled=True))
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
    context = PrivacyContext(PrivacyConfig(enabled=False))
    assert context.detector is None
    assert context.status == "disabled"
    assert context.mask_text(f"{EMAIL} {SECRET}") == f"{EMAIL} {SECRET}"
    assert context.restore_text("[[Le123456789]]") == "[[Le123456789]]"
    payload = {"messages": [{"role": "user", "content": EMAIL}]}
    assert context.prepare(payload, ProtocolKind.OPENAI_CHAT) is payload
    assert context.restore(payload, ProtocolKind.OPENAI_CHAT) is payload


def test_prefilter_rules_preserve_kv_and_bearer_detection() -> None:
    """Prefiltered kv_secrets and Bearer/Basic rules detect mixed-case and Chinese secrets."""
    context = PrivacyContext(PrivacyConfig(enabled=True))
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


@pytest.mark.parametrize(
    "adversarial_prefix",
    [
        "key: x\n" + "-" * 300,
        "token: x\n" + "-" * 500,
        "token: x\n" + "." * 800,
        "key=1 " + "a-" * 1000 + "b",
        "key=1 " + "a." * 1000 + "b",
    ],
    ids=["dashes_300", "dashes_500", "dots_800", "hyphen_2kb", "dotted_2kb"],
)
def test_builtin_rules_handle_adversarial_separators_without_timeout(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    adversarial_prefix: str,
) -> None:
    """Default built-in rules mask secrets without timing out on long dash or dot runs."""
    configure(client, admin_headers)
    _, _, key = create_site_group_and_key()
    sent_bodies: list[str] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        outgoing = json.loads(body_bytes)
        content = outgoing["messages"][0]["content"]
        sent_bodies.append(content)
        tokens = PRIVACY_PLACEHOLDER_PATTERN.findall(content)
        return httpx.Response(
            200,
            json=response_body("openai_chat", " ".join(tokens)),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    payload_text = f"{adversarial_prefix}\npassword=hunter22\n{EMAIL}\n{SECRET}"
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": payload_text}],
        },
    )
    assert response.status_code == 200, response.text
    assert len(sent_bodies) == 1
    assert "hunter22" not in sent_bodies[0]
    assert EMAIL not in sent_bodies[0]
    assert SECRET not in sent_bodies[0]
    restored = response.json()["choices"][0]["message"]["content"]
    assert "hunter22" in restored and EMAIL in restored and SECRET in restored
    log = latest_log(client, admin_headers)
    assert log["lifecycle_status"] == "succeeded"
    assert log["privacy_status"] == "checked"


@pytest.mark.parametrize(
    ("protocol", "filler"),
    [
        (
            "openai_chat",
            (
                "def handle_request(item_id, user_name):\n"
                "    return {item_id: user_name}\n" * 800
            )[:50_000],
        ),
        ("openai_responses", "a@b " + ("word12345 " * 25_000)),
        (
            "openai_chat",
            ("## Section\nkey_name: value\nhttps://example.test/docs\n" * 9_500)[
                :500_000
            ],
        ),
    ],
    ids=["50kb_code", "250kb_email_text", "500kb_markdown"],
)
def test_builtin_rules_handle_large_realistic_text_without_timeout(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    protocol: str,
    filler: str,
) -> None:
    """Default built-in rules scan 50KB-500KB inputs without false 400 timeouts."""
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
    connection_secret = "dbuser:dbpass99"
    embedded = (
        f"\npassword=hunter22\n{EMAIL}\n"
        f"postgres://{connection_secret}@db.example/app\n{SECRET}"
    )
    sent_payloads: list[str] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        serialized = body_bytes.decode()
        sent_payloads.append(serialized)
        tokens = PRIVACY_PLACEHOLDER_PATTERN.findall(serialized)
        return httpx.Response(
            200,
            json=response_body(protocol, " ".join(tokens)),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    path, body = request_body(protocol, filler + embedded)
    response = client.post(
        path, headers=gateway_headers(create_gateway_key()), json=body
    )
    assert response.status_code == 200, response.text
    assert len(sent_payloads) == 1
    for secret_value in ("hunter22", EMAIL, connection_secret, SECRET):
        assert secret_value not in sent_payloads[0]
        assert secret_value in response.text


def test_custom_regex_timeout_returns_exact_privacy_error_and_sanitized_log(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Untrusted custom regex timeout returns HTTP 400 privacy_error and logs only metadata."""
    configure(client, admin_headers, categories=[], regex_rules=[{"pattern": "(a+)+$"}])
    _, _, key = create_site_group_and_key()
    sent: list[bool] = []

    async def send(*args: Any, **kwargs: Any) -> httpx.Response:
        sent.append(True)
        raise AssertionError("Detection failure must not reach upstream")

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    sentinel = "SENTINEL_PRIVATE_TOKEN_9988"
    payload_text = f"{sentinel} " + "a" * 100_000 + "!"
    with caplog.at_level(logging.WARNING, logger="lens_gateway.core.privacy_rules"):
        response = client.post(
            "/v1/chat/completions",
            headers=gateway_headers(key),
            json={
                "model": "gpt-4o",
                "messages": [{"role": "user", "content": payload_text}],
            },
        )
    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "message": "Privacy detection failed",
            "type": "privacy_error",
            "param": None,
            "code": None,
        }
    }
    assert not sent
    timeout_log = latest_log(client, admin_headers)
    assert timeout_log["status_code"] == 400
    assert timeout_log["privacy_status"] == "detection_error"
    assert timeout_log["error_message"] == "Privacy detection failed"
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "lens_gateway.core.privacy_rules"
    ]
    assert any(
        "rule=custom:0" in message
        and "failure=timeout" in message
        and f"text_length={len(payload_text)}" in message
        and "elapsed_ms=" in message
        for message in messages
    ), messages
    joined_logs = "\n".join(messages)
    assert sentinel not in joined_logs
    assert "a" * 20 not in joined_logs


@pytest.mark.parametrize(
    ("sample", "expected_masked"),
    [
        ("İstanbul\npassword=hunter22\ntoken=abcd1234", ("hunter22", "abcd1234")),
        ("İ 密码: hunter22", ("hunter22",)),
        ("İ Bearer SecretToken12345", ("SecretToken12345",)),
        ("İ Basic dXNlcjpwYXNz", ("dXNlcjpwYXNz",)),
        ("İ 密码==secret123", ("=secret123",)),
        ("İ" * 20 + " Basic dXNlcjpwYXNz", ("dXNlcjpwYXNz",)),
    ],
    ids=[
        "istanbul_en_kv",
        "dotted_i_cjk_kv",
        "dotted_i_bearer",
        "dotted_i_basic",
        "dotted_i_double_eq_offset",
        "repeated_dotted_i_no_index_error",
    ],
)
def test_unicode_expanding_lowercase_preserves_offsets_and_masking(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    sample: str,
    expected_masked: tuple[str, ...],
) -> None:
    """Characters whose str.lower() expands (U+0130) must not shift offsets or crash."""
    configure(client, admin_headers)
    _, _, key = create_site_group_and_key()
    sent_contents: list[str] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        content = json.loads(body_bytes)["messages"][0]["content"]
        sent_contents.append(content)
        return httpx.Response(
            200,
            json=response_body("openai_chat", content),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={"model": "gpt-4o", "messages": [{"role": "user", "content": sample}]},
    )
    assert response.status_code == 200, response.text
    assert len(sent_contents) == 1
    for secret_value in expected_masked:
        assert secret_value not in sent_contents[0]
    assert response.json()["choices"][0]["message"]["content"] == sample
    log = latest_log(client, admin_headers)
    assert {
        item["original"] for hit in log["privacy_summary"] for item in hit["items"]
    } == set(expected_masked)


@pytest.mark.parametrize(
    ("payload", "expect_span"),
    [
        (
            "token=" * 63
            + "secret=" * 63
            + "pwd=" * 63
            + "passwd=" * 63
            + "password=" * 63
            + "a" * 500_000,
            True,
        ),
        ("token=" * 64 + "a" * 1_999_000, True),
        ("密码:" * 666_666, True),
        ("密码:" * 200_000, True),
        ("密码: " * 200_000, False),
        ("中" * 1_999_990 + "@a.co", True),
    ],
    ids=[
        "multi_anchor_502kb",
        "token64_2mb",
        "zh_colon_666k",
        "zh_colon_200k",
        "zh_space_200k_budget",
        "cjk_2mb_email",
    ],
)
def test_builtin_scanners_respect_detection_budget_on_adversarial_tails(
    payload: str,
    expect_span: bool,
) -> None:
    """Adversarial multi-anchor KV tails and 2MB CJK emails stay bounded by budget."""
    detector = PrivacyDetector(PrivacyConfig(enabled=True))
    started_at = thread_time()
    try:
        spans = detector.spans(payload)
    except PrivacyError:
        elapsed_seconds = thread_time() - started_at
        assert elapsed_seconds < 1.2
        assert not expect_span
    else:
        elapsed_seconds = thread_time() - started_at
        assert elapsed_seconds < 1.2
        assert bool(spans) is expect_span


def test_adjacent_phone_card_and_jwt_boundaries_preserve_detection() -> None:
    """Phone, card, and JWT boundary handling must match adjacent-token semantics."""
    phone_cases = [
        ("138 13800138000", "13800138000", "138 "),
        ("139-13800138000", "13800138000", "139-"),
        ("138-1234-13912345678", "13912345678", "138-1234-"),
        ("order 135 13912345678", "13912345678", "order 135 "),
        ("+1 234 567 890 12345", "+1 234 567 890", " 12345"),
        ("+1-234-567-8901-23456", "+1-234-567-8901", "-23456"),
        ("+4412349868000 86138a", "+4412349868000", " 86138a"),
    ]
    for sample, expected_secret, preserved in phone_cases:
        context = PrivacyContext(PrivacyConfig(enabled=True))
        masked = context.mask_text(sample)
        assert expected_secret not in masked, sample
        assert preserved in masked, sample
        assert context.restore_text(masked) == sample
        assert {item.original for hit in context.summary() for item in hit.items} == {
            expected_secret
        }

    card_cases = [
        ("Order 12345 4532 0151 1283 0366", "4532 0151 1283 0366", "Order 12345 "),
        ("ID 10001-4532-0151-1283-0366", "4532-0151-1283-0366", "ID 10001-"),
        ("4532 0151 1283 0366 99999", "4532 0151 1283 0366", " 99999"),
        ("4532-0151-1283-0366-99999", "4532-0151-1283-0366", "-99999"),
    ]
    for sample, expected_secret, preserved in card_cases:
        context = PrivacyContext(PrivacyConfig(enabled=True))
        masked = context.mask_text(sample)
        assert expected_secret not in masked, sample
        assert preserved in masked, sample
        assert context.restore_text(masked) == sample
        assert {item.original for hit in context.summary() for item in hit.items} == {
            expected_secret
        }

    jwt_context = PrivacyContext(PrivacyConfig(enabled=True))
    assert (
        jwt_context.mask_text("eyJaaaaaaaa.bbbbbbbb.cccccccc中文")
        == "eyJaaaaaaaa.bbbbbbbb.cccccccc中文"
    )
    assert (
        jwt_context.mask_text("中文eyJaaaaaaaa.bbbbbbbb.cccccccc")
        == "中文eyJaaaaaaaa.bbbbbbbb.cccccccc"
    )
    trailing_hyphen = "eyJaaaaaaaa.bbbbbbbb.cccccccc-"
    masked_jwt = jwt_context.mask_text(trailing_hyphen)
    assert masked_jwt.endswith("-")
    assert "eyJaaaaaaaa.bbbbbbbb.cccccccc" not in masked_jwt
    assert jwt_context.restore_text(masked_jwt) == trailing_hyphen


@pytest.mark.parametrize(
    ("sample", "expected_secrets"),
    [
        ('password="foo token=" token="secret1234"', ("foo token=", "secret1234")),
        ("password='foo token=' token='secret1234'", ("foo token=", "secret1234")),
        (
            'secret="use token:" token="real_secret_99"',
            ("use token:", "real_secret_99"),
        ),
        (
            'api_key="prefix secret=" secret="real_secret_99"',
            ("prefix secret=", "real_secret_99"),
        ),
        (
            'secret="val with password=" password="hunter22"',
            ("val with password=", "hunter22"),
        ),
        ('密码="foo token=" token="secret1234"', ("foo token=", "secret1234")),
    ],
    ids=[
        "double_quoted_password_token",
        "single_quoted_password_token",
        "secret_colon_token",
        "api_key_secret",
        "secret_password",
        "cjk_password_token",
    ],
)
def test_cross_anchor_quoted_kv_preserves_subsequent_secrets(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site_group_and_key: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    sample: str,
    expected_secrets: tuple[str, str],
) -> None:
    """Nested anchor tokens inside a quoted KV value must not corrupt or skip the next KV pair."""
    configure(client, admin_headers)
    _, _, key = create_site_group_and_key()
    sent_contents: list[str] = []

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        content = json.loads(body_bytes)["messages"][0]["content"]
        sent_contents.append(content)
        return httpx.Response(
            200,
            json=response_body("openai_chat", content),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={"model": "gpt-4o", "messages": [{"role": "user", "content": sample}]},
    )
    assert response.status_code == 200, response.text
    assert len(sent_contents) == 1
    for secret_value in expected_secrets:
        assert secret_value not in sent_contents[0]
    assert response.json()["choices"][0]["message"]["content"] == sample
    log = latest_log(client, admin_headers)
    assert {
        item["original"] for hit in log["privacy_summary"] for item in hit["items"]
    } == set(expected_secrets)


def test_cross_anchor_json_kv_preserves_json_delimiters() -> None:
    """Quoted JSON values ending with another KV keyword keep JSON delimiters intact."""
    raw = '{"password": "old token:", "token": "real_secret_99"}'
    context = PrivacyContext(PrivacyConfig(enabled=True))
    masked = context.mask_text(raw)
    parsed = json.loads(masked)
    assert set(parsed) == {"password", "token"}
    assert parsed["password"] != "old token:"
    assert parsed["token"] != "real_secret_99"
    assert PRIVACY_PLACEHOLDER_PATTERN.fullmatch(parsed["password"])
    assert PRIVACY_PLACEHOLDER_PATTERN.fullmatch(parsed["token"])
    assert context.restore_text(masked) == raw
    assert {item.original for hit in context.summary() for item in hit.items} == {
        "old token:",
        "real_secret_99",
    }
