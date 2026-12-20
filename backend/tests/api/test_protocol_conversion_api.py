from __future__ import annotations

import json
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Any

import httpx
import pytest
from conftest import gateway_headers, valid_site_payload
from fastapi.testclient import TestClient
from lens_backend.upstream_request import UpstreamRequest
from pydantic import JsonValue

_PROTOCOLS = ("openai_chat", "openai_responses", "anthropic", "gemini")
_IMAGE = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j0XkAAAAASUVORK5CYII="
_SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}},
    "required": ["city"],
    "additionalProperties": False,
}


@pytest.mark.parametrize("ttl", [[], {}])
def test_anthropic_cache_hint_ignores_invalid_optional_ttl(
    client, monkeypatch, create_site_group_and_key, ttl
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, _, key = create_site_group_and_key()

    async def send(_client, upstream, *, stream, body_bytes):
        body = json.loads(body_bytes)
        assert body["messages"][0] == {
            "role": "system",
            "content": "Be brief",
        }
        return httpx.Response(
            200,
            request=httpx.Request("POST", upstream.url),
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/messages",
        headers=gateway_headers(key),
        json={
            "model": "gpt-4o",
            "max_tokens": 64,
            "system": [
                {
                    "type": "text",
                    "text": "Be brief",
                    "cache_control": {"type": "ephemeral", "ttl": ttl},
                }
            ],
            "messages": [{"role": "user", "content": "hello"}],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["content"][0]["text"] == "ok"


def _client_request(protocol: str, stream: bool) -> tuple[str, dict[str, Any]]:
    if protocol == "openai_chat":
        return "/v1/chat/completions", {
            "model": "public-model",
            "stream": stream,
            "max_completion_tokens": 64,
            "messages": [
                {"role": "system", "content": "Be brief."},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Weather?"},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{_IMAGE}"},
                        },
                    ],
                },
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call-prev",
                            "type": "function",
                            "function": {
                                "name": "weather",
                                "arguments": '{"city":"Paris"}',
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call-prev",
                    "content": '{"error":"city not found"}',
                },
                {"role": "user", "content": "And Rome?"},
            ],
            "tools": [
                {
                    "type": "function",
                    "function": {"name": "weather", "parameters": _SCHEMA},
                }
            ],
        }
    if protocol == "openai_responses":
        return "/v1/responses", {
            "model": "public-model",
            "stream": stream,
            "max_output_tokens": 64,
            "instructions": "Be brief.",
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "Weather?"},
                        {
                            "type": "input_image",
                            "image_url": f"data:image/png;base64,{_IMAGE}",
                        },
                    ],
                },
                {
                    "type": "reasoning",
                    "summary": [{"type": "summary_text", "text": "Previous analysis"}],
                    "encrypted_content": "gAAAA-openai-history",
                },
                {
                    "type": "function_call",
                    "call_id": "call-prev",
                    "name": "weather",
                    "arguments": '{"city":"Paris"}',
                },
                {
                    "type": "function_call_output",
                    "call_id": "call-prev",
                    "output": '{"error":"city not found"}',
                },
                {"role": "user", "content": "And Rome?"},
            ],
            "tools": [{"type": "function", "name": "weather", "parameters": _SCHEMA}],
        }
    if protocol == "anthropic":
        return "/v1/messages", {
            "model": "public-model",
            "stream": stream,
            "max_tokens": 64,
            "system": "Be brief.",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Weather?"},
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": _IMAGE,
                            },
                        },
                    ],
                },
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "thinking",
                            "thinking": "Previous analysis",
                            "signature": "lens-foreign-thinking",
                        },
                        {
                            "type": "tool_use",
                            "id": "call-prev",
                            "name": "weather",
                            "input": {"city": "Paris"},
                        },
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "call-prev",
                            "content": "city not found",
                            "is_error": True,
                        },
                        {"type": "text", "text": "And Rome?"},
                    ],
                },
            ],
            "tools": [{"name": "weather", "input_schema": _SCHEMA}],
        }
    method = "streamGenerateContent?alt=sse" if stream else "generateContent"
    return f"/v1beta/models/public-model:{method}", {
        "systemInstruction": {"parts": [{"text": "Be brief."}]},
        "generationConfig": {"maxOutputTokens": 64},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": "Weather?"},
                    {"inlineData": {"mimeType": "image/png", "data": _IMAGE}},
                ],
            },
            {
                "role": "model",
                "parts": [
                    {
                        "functionCall": {"name": "weather", "args": {"city": "Paris"}},
                        "thoughtSignature": "gemini#history",
                    }
                ],
            },
            {
                "role": "user",
                "parts": [
                    {
                        "functionResponse": {
                            "name": "weather",
                            "response": {"error": "city not found"},
                        }
                    },
                    {"text": "And Rome?"},
                ],
            },
        ],
        "tools": [
            {
                "functionDeclarations": [
                    {"name": "weather", "parametersJsonSchema": _SCHEMA}
                ]
            }
        ],
    }


def _upstream_response(protocol: str, model: str) -> dict[str, Any]:
    call = {
        "type": "function_call",
        "id": "fc-next",
        "call_id": "call-next",
        "name": "weather",
        "arguments": '{"city":"Rome"}',
        "status": "completed",
    }
    if protocol == "openai_chat":
        return {
            "id": "chat-1",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "Checking",
                        "reasoning_content": "Compare forecasts",
                        "tool_calls": [
                            {
                                "id": "call-next",
                                "type": "function",
                                "function": {
                                    "name": "weather",
                                    "arguments": call["arguments"],
                                },
                            }
                        ],
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 7,
                "total_tokens": 17,
                "prompt_tokens_details": {"cached_tokens": 4, "cache_write_tokens": 2},
                "completion_tokens_details": {"reasoning_tokens": 3},
            },
        }
    if protocol == "openai_responses":
        return {
            "id": "resp-1",
            "object": "response",
            "model": model,
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "id": "msg-1",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {"type": "output_text", "text": "Checking", "annotations": []}
                    ],
                },
                call,
                {
                    "type": "reasoning",
                    "id": "rs-1",
                    "summary": [{"type": "summary_text", "text": "Compare forecasts"}],
                    "encrypted_content": "gAAAA-openai-state",
                },
            ],
            "usage": {
                "input_tokens": 10,
                "output_tokens": 7,
                "total_tokens": 17,
                "input_tokens_details": {"cached_tokens": 4},
                "output_tokens_details": {"reasoning_tokens": 3},
            },
        }
    if protocol == "anthropic":
        return {
            "id": "msg-1",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [
                {"type": "text", "text": "Checking"},
                {
                    "type": "tool_use",
                    "id": "call-next",
                    "name": "weather",
                    "input": {"city": "Rome"},
                },
            ],
            "stop_reason": "tool_use",
            "usage": {
                "input_tokens": 6,
                "cache_read_input_tokens": 4,
                "output_tokens": 7,
            },
        }
    return {
        "responseId": "gemini-1",
        "modelVersion": model,
        "candidates": [
            {
                "index": 0,
                "content": {
                    "role": "model",
                    "parts": [
                        {
                            "thought": True,
                            "text": "Compare forecasts",
                            "thoughtSignature": "gemini#thinking",
                        },
                        {"text": "Checking"},
                        {
                            "functionCall": {
                                "id": "call-next",
                                "name": "weather",
                                "args": {"city": "Rome"},
                            },
                            "thoughtSignature": "gemini#next",
                        },
                    ],
                },
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 10,
            "cachedContentTokenCount": 4,
            "candidatesTokenCount": 4,
            "thoughtsTokenCount": 3,
            "totalTokenCount": 17,
        },
    }


def _upstream_stream(protocol: str, model: str) -> bytes:
    response = _upstream_response(protocol, model)
    if protocol == "openai_chat":
        frames = [
            {
                "id": "chat-1",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "content": "Checking",
                            "reasoning_content": "Compare forecasts",
                        },
                    }
                ],
            },
            {
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call-next",
                                    "type": "function",
                                    "function": {
                                        "name": "weather",
                                        "arguments": '{"city":',
                                    },
                                }
                            ]
                        },
                    }
                ]
            },
            {
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": '"Rome"}'}}
                            ]
                        },
                    }
                ]
            },
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": response["usage"]},
        ]
    elif protocol == "openai_responses":
        message, call, reasoning = response["output"]
        frames = [
            {"type": "response.created", "response": {"id": "resp-1", "model": model}},
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {**message, "content": []},
            },
            {
                "type": "response.output_text.delta",
                "output_index": 0,
                "content_index": 0,
                "delta": "Checking",
            },
            {"type": "response.output_item.done", "output_index": 0, "item": message},
            {
                "type": "response.output_item.added",
                "output_index": 1,
                "item": {**call, "arguments": ""},
            },
            {
                "type": "response.function_call_arguments.delta",
                "output_index": 1,
                "delta": '{"city":',
            },
            {
                "type": "response.function_call_arguments.delta",
                "output_index": 1,
                "delta": '"Rome"}',
            },
            {"type": "response.output_item.done", "output_index": 1, "item": call},
            {
                "type": "response.output_item.added",
                "output_index": 2,
                "item": {**reasoning, "summary": []},
            },
            {
                "type": "response.reasoning_summary_text.delta",
                "output_index": 2,
                "summary_index": 0,
                "delta": "Compare forecasts",
            },
            {"type": "response.output_item.done", "output_index": 2, "item": reasoning},
            {"type": "response.completed", "response": response},
        ]
    elif protocol == "anthropic":
        frames = [
            {
                "type": "message_start",
                "message": {
                    **response,
                    "content": [],
                    "stop_reason": None,
                    "usage": {
                        "input_tokens": 6,
                        "cache_read_input_tokens": 4,
                        "output_tokens": 0,
                    },
                },
            },
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Checking"},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "call-next",
                    "name": "weather",
                    "input": {},
                },
            },
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"city":'},
            },
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '"Rome"}'},
            },
            {"type": "content_block_stop", "index": 1},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
                "usage": {"output_tokens": 7},
            },
            {"type": "message_stop"},
        ]
    else:
        parts = response["candidates"][0]["content"]["parts"]
        frames = [
            {
                "responseId": "gemini-1",
                "modelVersion": model,
                "candidates": [
                    {"index": 0, "content": {"role": "model", "parts": [part]}}
                ],
            }
            for part in parts
        ]
        frames.extend(
            [
                {"candidates": [{"index": 0, "finishReason": "STOP"}]},
                {"usageMetadata": response["usageMetadata"]},
            ]
        )
    data = "".join(
        (f"event: {frame['type']}\r\n" if "type" in frame else "")
        + "\r\n".join(
            f"data: {line}" for line in json.dumps(frame, indent=2).splitlines()
        )
        + "\r\n\r\n"
        for frame in frames
    )
    if protocol == "openai_chat":
        data += "data: [DONE]\r\n\r\n"
    return data.encode()


class _Chunks(httpx.AsyncByteStream):
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    async def __aiter__(self):
        for offset in range(0, len(self.raw), 17):
            yield self.raw[offset : offset + 17]


def _events(text: str) -> list[dict[str, Any]]:
    result = []
    for frame in text.replace("\r\n", "\n").split("\n\n"):
        data = "\n".join(
            line[5:].lstrip() for line in frame.splitlines() if line.startswith("data:")
        )
        if data and data != "[DONE]":
            result.append(json.loads(data))
    return result


def _assert_upstream_request(protocol: str, body: dict[str, Any]) -> None:
    assert _IMAGE in json.dumps(body)
    assert "city not found" in json.dumps(body)
    assert "lens-foreign-thinking" not in json.dumps(body)
    if protocol == "openai_chat":
        calls = [
            call
            for message in body["messages"]
            for call in message.get("tool_calls", [])
        ]
        results = [message for message in body["messages"] if message["role"] == "tool"]
        assert calls[0]["id"] == results[0]["tool_call_id"]
        assert json.loads(calls[0]["function"]["arguments"]) == {"city": "Paris"}
    elif protocol == "openai_responses":
        call = next(
            item for item in body["input"] if item.get("type") == "function_call"
        )
        result = next(
            item for item in body["input"] if item.get("type") == "function_call_output"
        )
        assert call["call_id"] == result["call_id"]
        assert json.loads(call["arguments"]) == {"city": "Paris"}
    elif protocol == "anthropic":
        blocks = [
            part
            for message in body["messages"]
            for part in message["content"]
            if isinstance(part, dict)
        ]
        call = next(part for part in blocks if part.get("type") == "tool_use")
        result = next(part for part in blocks if part.get("type") == "tool_result")
        assert call["id"] == result["tool_use_id"]
        assert call["input"] == {"city": "Paris"}
    else:
        assert "model" not in body and "stream" not in body
        parts = [part for content in body["contents"] for part in content["parts"]]
        call = next(part["functionCall"] for part in parts if "functionCall" in part)
        result = next(
            part["functionResponse"] for part in parts if "functionResponse" in part
        )
        assert call.get("id", call["name"]) == result.get("id", result["name"])
        assert call["args"] == {"city": "Paris"}
        assert (
            body["tools"][0]["functionDeclarations"][0]["parametersJsonSchema"]
            == _SCHEMA
        )


@pytest.mark.parametrize(
    ("source", "target", "upstream_path"),
    [
        ("anthropic", "openai_responses", "/v1/responses"),
        ("openai_responses", "openai_chat", "/v1/chat/completions"),
        ("openai_chat", "anthropic", "/v1/messages"),
        ("anthropic", "gemini", "/v1beta/models/gemini-3-flash"),
    ],
)
@pytest.mark.parametrize("stream", [False, True])
def test_protocol_conversion_negotiates_upstream_response(
    client: TestClient,
    create_site: Callable[..., dict[str, JsonValue]],
    create_model_group: Callable[..., dict[str, JsonValue]],
    create_gateway_key: Callable[..., dict[str, JsonValue]],
    source: str,
    target: str,
    upstream_path: str,
    stream: bool,
) -> None:
    model = "gemini-3-flash" if target == "gemini" else "upstream-model"
    sent: list[httpx.Request] = []

    class UpstreamHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            request = httpx.Request(
                "POST",
                self.path,
                headers=list(self.headers.items()),
                content=self.rfile.read(int(self.headers["Content-Length"])),
            )
            sent.append(request)
            use_sse = (
                request.url.params.get("alt") == "sse"
                if target == "gemini"
                else request.headers["accept"] == "text/event-stream"
            )
            self.send_response(200)
            self.send_header(
                "Content-Type", "text/event-stream" if use_sse else "application/json"
            )
            self.end_headers()
            if use_sse:
                self.wfile.write(_upstream_stream(target, model))
            else:
                self.wfile.write(json.dumps(_upstream_response(target, model)).encode())

    with HTTPServer(("127.0.0.1", 0), UpstreamHandler) as server:
        site = valid_site_payload(protocols=[target], model_name=model)
        site["base_urls"][0]["url"] = f"http://127.0.0.1:{server.server_port}/v1"
        create_site(site)
        create_model_group(
            name="public-model",
            items=[
                {
                    "channel_id": f"pc-1_{target}",
                    "credential_id": "cred-1",
                    "model_name": model,
                    "enabled": True,
                }
            ],
        )
        headers = gateway_headers(create_gateway_key())
        headers["accept"] = "application/json" if stream else "*/*"
        path, body = _client_request(source, stream)
        if source == "anthropic":
            assert path == "/v1/messages"
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            response = client.post(path, headers=headers, json=body)
        finally:
            server.shutdown()
            thread.join()

    assert len(sent) == 1, response.text
    request = sent[0]
    payload = json.loads(request.content)
    _assert_upstream_request(target, payload)
    if target == "gemini":
        method = "streamGenerateContent" if stream else "generateContent"
        assert request.url.path == f"{upstream_path}:{method}"
        assert request.url.params.get("alt") == ("sse" if stream else None)
        assert request.headers["accept"] == "application/json"
    else:
        assert request.url.path == upstream_path
        assert payload["model"] == model
        assert payload.get("stream", False) is stream
        assert request.headers["accept"] == (
            "text/event-stream" if stream else headers["accept"]
        )
    assert response.status_code == 200, response.text
    if not stream:
        assert response.headers["content-type"].startswith("application/json")
        assert "error" not in response.json()
        return

    assert response.headers["content-type"].startswith("text/event-stream")
    frames = _events(response.text)
    assert frames and not any("error" in frame for frame in frames), response.text
    if source == "anthropic":
        assert frames[0]["type"] == "message_start"
        assert frames[-1]["type"] == "message_stop"
        assert (
            "".join(
                frame["delta"]["text"]
                for frame in frames
                if frame["type"] == "content_block_delta"
                and frame["delta"]["type"] == "text_delta"
            )
            == "Checking"
        )


@pytest.mark.parametrize("source", _PROTOCOLS)
@pytest.mark.parametrize("target", _PROTOCOLS)
@pytest.mark.parametrize("stream", [False, True])
def test_protocol_conversion_preserves_tool_history_response_and_usage(
    client,
    admin_headers,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
    source,
    target,
    stream,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    model = "gemini-3-flash" if target == "gemini" else "upstream-model"
    create_site(valid_site_payload(protocols=[target], model_name=model))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": f"pc-1_{target}",
                "credential_id": "cred-1",
                "model_name": model,
                "enabled": True,
            }
        ],
    )
    sent: list[dict[str, Any]] = []

    async def send(_client, upstream, *, stream: bool, body_bytes: bytes):
        body = json.loads(body_bytes)
        _assert_upstream_request(target, body)
        if source == "openai_responses":
            if target == "openai_responses":
                reasoning = next(
                    item for item in body["input"] if item.get("type") == "reasoning"
                )
                assert reasoning == _client_request(source, stream)[1]["input"][1]
            else:
                assert "gAAAA-openai-history" not in json.dumps(body)
        if target == "gemini":
            results = [
                part["functionResponse"]
                for content in body["contents"]
                for part in content["parts"]
                if "functionResponse" in part
            ]
            assert "error" in results[0]["response"]
        if target == "anthropic" and source in {"anthropic", "gemini"}:
            results = [
                part
                for message in body["messages"]
                for part in message["content"]
                if isinstance(part, dict) and part.get("type") == "tool_result"
            ]
            assert results[0]["is_error"] is True
        sent.append(body)
        request = httpx.Request("POST", upstream.url)
        if target == "openai_responses" and source != target and stream:
            assert upstream.headers["accept"] == "text/event-stream"
        if target == "gemini":
            assert (
                request.url.path
                == f"/v1beta/models/{model}:{'streamGenerateContent' if stream else 'generateContent'}"
            )
            assert request.url.params.get("alt") == ("sse" if stream else None)
            assert upstream.headers["x-goog-api-key"] == "upstream-secret"
        if stream:
            return httpx.Response(
                200,
                stream=_Chunks(_upstream_stream(target, model)),
                headers={"content-type": "text/event-stream"},
                request=request,
            )
        return httpx.Response(
            200, json=_upstream_response(target, model), request=request
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    key = create_gateway_key()
    path, body = _client_request(source, stream)
    headers = (
        {"x-goog-api-key": key["api_key"]}
        if source == "gemini"
        else gateway_headers(key)
    )
    response = client.post(path, headers=headers, json=body)
    assert response.status_code == 200, response.text
    assert len(sent) == 1
    frames = _events(response.text) if stream else [response.json()]
    assert not any("error" in frame for frame in frames), response.text
    if source == "openai_chat":
        text = "".join(
            choice.get("delta" if stream else "message", {}).get("content") or ""
            for frame in frames
            for choice in frame.get("choices", [])
        )
        calls = [
            call
            for frame in frames
            for choice in frame.get("choices", [])
            for call in choice.get("delta" if stream else "message", {}).get(
                "tool_calls", []
            )
        ]
        arguments = "".join(
            call.get("function", {}).get("arguments", "") for call in calls
        )
        assert arguments, response.text
        if stream:
            assert min(call["index"] for call in calls) == 0
        assert text == "Checking"
        assert json.loads(arguments) == {"city": "Rome"}
    elif source == "openai_responses":
        payload = frames[-1]["response"] if stream else frames[0]
        call = next(
            item for item in payload["output"] if item["type"] == "function_call"
        )
        assert json.loads(call["arguments"]) == {"city": "Rome"}
        assert payload["usage"]["input_tokens"] == 10
        assert payload["usage"]["input_tokens_details"]["cached_tokens"] == 4
        if target == "openai_chat":
            assert payload["usage"]["input_tokens_details"]["cache_write_tokens"] == 2
    elif source == "anthropic":
        if target == "openai_responses":
            if stream:
                signatures = [
                    frame["delta"]["signature"]
                    for frame in frames
                    if frame.get("type") == "content_block_delta"
                    and frame["delta"].get("type") == "signature_delta"
                ]
            else:
                signatures = [
                    part.get("signature") or part.get("data")
                    for part in frames[0]["content"]
                    if part["type"] in {"thinking", "redacted_thinking"}
                ]
            assert any(
                value.startswith("lens-responses-reasoning-v1:") for value in signatures
            )
        if stream:
            starts = {
                frame["index"]: frame["content_block"]["type"]
                for frame in frames
                if frame.get("type") == "content_block_start"
            }
            arguments = "".join(
                frame["delta"]["partial_json"]
                for frame in frames
                if frame.get("type") == "content_block_delta"
                and frame["delta"].get("type") == "input_json_delta"
            )
            assert not any(
                frame.get("type") == "content_block_delta"
                and frame["delta"].get("type") == "signature_delta"
                and starts[frame["index"]] == "tool_use"
                for frame in frames
            )
            assert json.loads(arguments) == {"city": "Rome"}
            assert frames[-1]["type"] == "message_stop"
        else:
            call = next(
                part for part in frames[0]["content"] if part["type"] == "tool_use"
            )
            assert call["input"] == {"city": "Rome"}
    else:
        parts = [
            part
            for frame in frames
            for candidate in frame.get("candidates", [])
            for part in candidate.get("content", {}).get("parts", [])
        ]
        call = next(part["functionCall"] for part in parts if "functionCall" in part)
        assert call["args"] == {"city": "Rome"}
        assert frames[-1]["usageMetadata"]["promptTokenCount"] == 10
        assert frames[-1]["usageMetadata"]["cachedContentTokenCount"] == 4
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    assert logs[0]["success"] is True
    assert (
        logs[0]["input_tokens"],
        logs[0]["cache_read_input_tokens"],
        logs[0]["output_tokens"],
    ) == (10, 4, 7)


@pytest.mark.parametrize(
    ("upstream_protocol", "expected_error"),
    [
        ("openai_chat", "Chat stream ended before [DONE]"),
        ("anthropic", "Anthropic stream ended before message_stop"),
    ],
)
def test_protocol_conversion_rejects_streams_missing_terminal_event(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    upstream_protocol: str,
    expected_error: str,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    create_site(
        valid_site_payload(protocols=[upstream_protocol], model_name="upstream-model")
    )
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": f"pc-1_{upstream_protocol}",
                "credential_id": "cred-1",
                "model_name": "upstream-model",
                "enabled": True,
            }
        ],
    )
    complete_stream = _upstream_stream(upstream_protocol, "upstream-model")
    upstream_content = complete_stream.rstrip(b"\r\n").rsplit(b"\r\n\r\n", 1)[0]
    upstream_content += b"\r\n\r\n"

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        assert stream is True
        return httpx.Response(
            200,
            stream=_Chunks(upstream_content),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/responses",
        headers=gateway_headers(create_gateway_key()),
        json={"model": "public-model", "stream": True, "input": "hello"},
    )

    assert response.status_code == 200, response.text
    events = _events(response.text)
    assert any(
        event["type"] == "response.output_text.delta" and event["delta"] == "Checking"
        for event in events
    )
    assert all(event["type"] != "response.completed" for event in events)
    assert events[-1]["type"] == "error"
    assert expected_error in events[-1]["message"]
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers)
    assert logs.status_code == 200, logs.text
    request_log = logs.json()["items"][0]
    assert request_log["success"] is False
    assert expected_error in request_log["error_message"]


@pytest.mark.parametrize("protocol", (*_PROTOCOLS, "openai_image"))
def test_native_stream_without_terminal_event_fails_and_logs_parsed_events(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    create_site: Callable[..., dict[str, Any]],
    create_model_group: Callable[..., dict[str, Any]],
    create_gateway_key: Callable[..., dict[str, Any]],
    protocol: str,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "relay_log_body_enabled", "value": "true"}]},
    )
    assert settings.status_code == 200, settings.text
    create_site(valid_site_payload(protocols=[protocol], model_name="upstream-model"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": f"pc-1_{protocol}",
                "credential_id": "cred-1",
                "model_name": "upstream-model",
                "enabled": True,
            }
        ],
    )
    if protocol == "openai_image":
        path = "/v1/images/generations"
        body = {"model": "public-model", "stream": True, "prompt": "hello"}
    else:
        path, body = _client_request(protocol, stream=True)

    event = {
        "openai_chat": {"choices": [{"index": 0, "delta": {"content": "partial"}}]},
        "openai_responses": {
            "type": "response.created",
            "response": {"id": "resp_partial", "model": "upstream-model"},
        },
        "anthropic": {
            "type": "message_start",
            "message": {
                "id": "msg_partial",
                "type": "message",
                "role": "assistant",
                "model": "upstream-model",
                "content": [],
                "usage": {"input_tokens": 1, "output_tokens": 0},
            },
        },
        "gemini": {
            "candidates": [
                {
                    "index": 0,
                    "content": {"role": "model", "parts": [{"text": "partial"}]},
                }
            ]
        },
        "openai_image": {
            "type": "image_generation.partial_image",
            "b64_json": "YWJj",
            "partial_image_index": 0,
        },
    }[protocol]
    upstream_content = "".join(
        (f"event: {event['type']}\n" if "type" in event else "")
        + f"data: {json.dumps(event)}\n\n"
    )

    async def send(
        _client: httpx.AsyncClient,
        upstream: UpstreamRequest,
        *,
        stream: bool,
        body_bytes: bytes,
    ) -> httpx.Response:
        assert stream
        return httpx.Response(
            200,
            content=upstream_content,
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        path,
        headers=gateway_headers(create_gateway_key()),
        json=body,
    )

    assert response.status_code == 200, response.text
    assert response.text.startswith(upstream_content)
    assert "stream ended before a terminal event" in response.text
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers)
    assert logs.status_code == 200, logs.text
    request_log = logs.json()["items"][0]
    assert request_log["success"] is False
    assert request_log["status_code"] == 502
    assert "stream ended before a terminal event" in request_log["error_message"]
    detail = client.get(
        f"/api/admin/request-logs/{request_log['id']}", headers=admin_headers
    )
    assert detail.status_code == 200, detail.text
    response_content = detail.json()["response_content"]
    assert "event:" not in response_content
    assert json.loads(response_content)


@pytest.mark.parametrize("with_text", [False, True], ids=["refusal", "mixed"])
def test_openai_stream_conversion_preserves_refusal_parts(
    client,
    admin_headers,
    monkeypatch,
    create_site_group_and_key,
    create_site,
    create_model_group,
    with_text,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream
    from lens_backend.service.streaming import detect

    _, _, key = create_site_group_and_key(model_name="chat-model")
    create_site(
        valid_site_payload(
            name="Responses",
            base_id="base-r",
            credential_id="cred-r",
            protocol_config_id="pc-r",
            protocols=["openai_responses"],
            model_name="responses-model",
        )
    )
    create_model_group(
        name="responses-model",
        items=[
            {
                "channel_id": "pc-r_openai_responses",
                "credential_id": "cred-r",
                "model_name": "responses-model",
                "enabled": True,
            }
        ],
    )
    deltas = [{"refusal": "I cannot"}, {"refusal": " help."}]
    expected_parts = [{"type": "refusal", "refusal": "I cannot help."}]
    if with_text:
        deltas[0]["content"] = "Before. "
        deltas.append({"content": " After."})
        expected_parts = [
            {"type": "output_text", "text": "Before. ", "annotations": []},
            *expected_parts,
            {"type": "output_text", "text": " After.", "annotations": []},
        ]
    choices = [{"delta": delta, "index": 0} for delta in deltas]
    choices.append({"delta": {}, "index": 0, "finish_reason": "stop"})
    upstream_sse = (
        "".join(f"data: {json.dumps({'choices': [choice]})}\n\n" for choice in choices)
        + "data: [DONE]\n\n"
    )

    async def send(_client, upstream, *, stream, body_bytes):
        assert stream
        return httpx.Response(
            200,
            stream=_Chunks(upstream_sse.encode()),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    monkeypatch.setattr(detect, "elapsed_ms", lambda started_at: 17)
    headers = gateway_headers(key)
    result = client.post(
        "/v1/responses",
        headers=headers,
        json={"model": "chat-model", "stream": True, "input": "hello"},
    )
    assert result.status_code == 200, result.text
    assert result.text.endswith("data: [DONE]\n\n")
    events = _events(result.text)
    assert events[-1]["type"] == "response.completed"
    [message] = events[-1]["response"]["output"]
    assert message["content"] == expected_parts
    assert events[-2]["type"] == "response.output_item.done"
    assert events[-2]["item"] == message
    for index, part in enumerate(expected_parts):
        frames = [event for event in events if event.get("content_index") == index]
        assert all(
            event["item_id"] == message["id"] and event["output_index"] == 0
            for event in frames
        )
        event_type = part["type"]
        field = "refusal" if event_type == "refusal" else "text"
        assert frames[0]["type"] == "response.content_part.added"
        assert frames[0]["part"] == {**part, field: ""}
        assert all(
            event["type"] == f"response.{event_type}.delta" for event in frames[1:-2]
        )
        assert "".join(event["delta"] for event in frames[1:-2]) == part[field]
        assert frames[-2]["type"] == f"response.{event_type}.done"
        assert frames[-2][field] == part[field]
        if event_type == "output_text":
            assert all(frame["logprobs"] == [] for frame in frames[1:-1])
        assert frames[-1]["type"] == "response.content_part.done"
        assert frames[-1]["part"] == part
    log = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ][0]
    assert log["first_token_latency_ms"] == 17

    upstream_sse = result.text
    result = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={
            "model": "responses-model",
            "stream": True,
            "messages": [{"role": "user", "content": "hello"}],
        },
    )
    assert result.status_code == 200, result.text
    assert result.text.endswith("data: [DONE]\n\n")
    choices = [choice for event in _events(result.text) for choice in event["choices"]]
    assert choices[-1]["finish_reason"] == "stop"
    assert [
        (field, text)
        for choice in choices
        for field, text in choice["delta"].items()
        if field in {"content", "refusal"} and text
    ] == [
        (field, delta[field])
        for delta in deltas
        for field in ("content", "refusal")
        if field in delta
    ]


def test_responses_stream_completes_identity_only_function_call(
    client,
    monkeypatch,
    create_site_group_and_key,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, _, key = create_site_group_and_key(model_name="public-model")
    upstream_frames = [
        {
            "id": "chat-empty-tool",
            "model": "public-model",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call-empty",
                                "type": "function",
                                "function": {"name": "lookup", "arguments": ""},
                            }
                        ],
                    },
                }
            ],
        },
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 0}},
    ]
    upstream_stream = (
        "".join(f"data: {json.dumps(frame)}\n\n" for frame in upstream_frames)
        + "data: [DONE]\n\n"
    )

    async def send(_client, upstream, *, stream: bool, body_bytes: bytes):
        assert stream is True
        return httpx.Response(
            200,
            stream=_Chunks(upstream_stream.encode()),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/responses",
        headers=gateway_headers(key),
        json={
            "model": "public-model",
            "stream": True,
            "max_output_tokens": 64,
            "input": "Look up the current time",
        },
    )

    assert response.status_code == 200, response.text
    assert response.text.endswith("data: [DONE]\n\n")
    events = _events(response.text)
    added_index = next(
        index
        for index, event in enumerate(events)
        if event["type"] == "response.output_item.added"
    )
    argument_deltas = [
        event["delta"]
        for event in events
        if event["type"] == "response.function_call_arguments.delta"
    ]
    assert argument_deltas == ["{}"]
    tool_done_index = next(
        index
        for index, event in enumerate(events)
        if event["type"] == "response.function_call_arguments.done"
    )
    completed_index = next(
        index
        for index, event in enumerate(events)
        if event["type"] == "response.completed"
    )
    assert added_index < tool_done_index < completed_index
    completed = events[completed_index]["response"]
    assert completed["usage"]["input_tokens"] == 4
    assert completed["output"][0]["arguments"] == "{}"


@pytest.mark.parametrize(
    "model,thinking",
    [
        ("gemini-2.5-pro", {"thinkingBudget": 8192}),
        ("gemini-3-pro", {"thinkingLevel": "HIGH"}),
    ],
)
def test_gemini_converts_structured_output_and_thinking_config(
    client,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
    model,
    thinking,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    create_site(valid_site_payload(protocols=["gemini"], model_name=model))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_gemini",
                "credential_id": "cred-1",
                "model_name": model,
                "enabled": True,
            }
        ],
    )

    async def send(_client, upstream, *, stream, body_bytes):
        body = json.loads(body_bytes)
        config = body["generationConfig"]
        assert config["responseJsonSchema"] == _SCHEMA
        assert config["responseMimeType"] == "application/json"
        assert config["thinkingConfig"] == thinking
        return httpx.Response(
            200,
            json={
                "modelVersion": model,
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"text": '{"city":"Rome"}'}],
                        },
                        "finishReason": "STOP",
                    }
                ],
            },
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(create_gateway_key()),
        json={
            "model": "public-model",
            "messages": [{"role": "user", "content": "Choose a city"}],
            "reasoning_effort": "high",
            "max_completion_tokens": 20000,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "city", "schema": _SCHEMA},
            },
        },
    )
    assert response.status_code == 200, response.text
    assert json.loads(response.json()["choices"][0]["message"]["content"]) == {
        "city": "Rome"
    }


@pytest.mark.parametrize("stream", [False, True])
def test_gemini_prompt_filter_returns_a_valid_converted_response(
    client,
    monkeypatch,
    create_site,
    create_model_group,
    create_gateway_key,
    stream,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    create_site(valid_site_payload(protocols=["gemini"], model_name="gemini-3-flash"))
    create_model_group(
        name="public-model",
        items=[
            {
                "channel_id": "pc-1_gemini",
                "credential_id": "cred-1",
                "model_name": "gemini-3-flash",
                "enabled": True,
            }
        ],
    )

    async def send(_client, upstream, *, stream, body_bytes):
        payload = {
            "promptFeedback": {"blockReason": "SAFETY"},
            "usageMetadata": {"promptTokenCount": 10},
        }
        request = httpx.Request("POST", upstream.url)
        if stream:
            raw = f"data: {json.dumps(payload)}\n\n".encode()
            return httpx.Response(
                200,
                stream=_Chunks(raw),
                headers={"content-type": "text/event-stream"},
                request=request,
            )
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(create_gateway_key()),
        json={
            "model": "public-model",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": stream,
        },
    )
    assert response.status_code == 200, response.text
    frames = _events(response.text) if stream else [response.json()]
    assert not any("error" in frame for frame in frames), response.text
    usage = next(frame["usage"] for frame in frames if "usage" in frame)
    assert usage["prompt_tokens"] == 10
    assert any(
        choice.get("finish_reason") == "content_filter"
        for frame in frames
        for choice in frame.get("choices", [])
    )
