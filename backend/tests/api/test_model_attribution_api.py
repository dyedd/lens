import json
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from conftest import gateway_headers, valid_site_payload
from fastapi.testclient import TestClient


@pytest.fixture
def upstream() -> Iterator[tuple[str, list[str]]]:
    agents: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            agents.append(self.headers["user-agent"])
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            if "streamGenerateContent" in self.path:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(
                    b'data: {"candidates":[{"content":{"parts":[{"text":"OK"}]},"finishReason":"STOP"}]}\n\n'
                )
                return
            failed = body["model"].startswith("fail")
            self.send_response(503 if failed else 200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if failed:
                self.wfile.write(b'{"error":{"message":"service unavailable"}}')
            elif body["model"] == "alias":
                self.wfile.write(
                    b'{"model":"resolved","choices":[{"message":{"role":"assistant","content":"OK"}}]}'
                )
            else:
                self.wfile.write(
                    b'{"choices":[{"message":{"role":"assistant","content":"OK"}}]}'
                )

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", agents
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(
    "models", [("alias",), ("first",), ("fail-a", "second"), ("fail-a", "fail-b")]
)
def test_terminal_model_attribution(
    client: TestClient,
    admin_headers: dict[str, str],
    upstream: tuple[str, list[str]],
    create_site: Callable[..., object],
    create_model_group: Callable[..., object],
    create_gateway_key: Callable[..., dict[str, str]],
    models: tuple[str, ...],
) -> None:
    url, agents = upstream
    members: list[dict[str, object]] = []
    for model in models:
        site = valid_site_payload(
            name=model,
            base_id=f"base-{model}",
            credential_id=f"cred-{model}",
            protocol_config_id=f"pc-{model}",
            model_name=model,
        )
        site["base_urls"][0]["url"] = url
        create_site(site)
        members.append(
            {
                "channel_id": f"pc-{model}_openai_chat",
                "credential_id": f"cred-{model}",
                "model_name": model,
                "enabled": True,
            }
        )
    create_model_group(name="public", items=members)
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(create_gateway_key()),
        json={"model": "public", "messages": [{"role": "user", "content": "hello"}]},
    )
    success = not models[-1].startswith("fail")
    assert response.is_success == success
    assert len(agents) == len(models)
    logs = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ]
    assert len(logs) == 1
    detail = client.get(
        f"/api/admin/request-logs/{logs[0]['id']}", headers=admin_headers
    ).json()
    assert [attempt["model_name"] for attempt in detail["attempts"]] == list(models)
    assert detail["success"] == success
    expected = "resolved" if models[-1] == "alias" else models[-1]
    assert logs[0]["upstream_model_name"] == detail["upstream_model_name"] == expected
    items = client.get(
        "/api/admin/overview-attribution",
        params={"dimension": "model", "metric": "requests", "days": -1},
        headers=admin_headers,
    ).json()["items"]
    assert [(item["key"], item["requests"]) for item in items] == [(expected, 1)]
    assert items[0]["failed_requests"] == int(not success)


def test_missing_model_keeps_unattributed_failure(
    client: TestClient,
    admin_headers: dict[str, str],
    create_gateway_key: Callable[..., dict[str, str]],
) -> None:
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(create_gateway_key()),
        json={"messages": [{"role": "user", "content": "hello"}]},
    )
    assert response.status_code == 400
    page = client.get(
        "/api/admin/request-logs/page",
        params={"upstream_model": "", "status": "failed"},
        headers=admin_headers,
    ).json()
    assert page["total"] == 1
    assert page["items"][0]["upstream_model_name"] is None
    items = client.get(
        "/api/admin/overview-attribution",
        params={"dimension": "model", "metric": "requests", "days": -1},
        headers=admin_headers,
    ).json()["items"]
    assert [(item["key"], item["failed_requests"]) for item in items] == [("", 1)]


def test_agy_probe_and_request_attribution(
    client: TestClient,
    admin_headers: dict[str, str],
    upstream: tuple[str, list[str]],
    create_site: Callable[..., object],
    create_model_group: Callable[..., object],
    create_gateway_key: Callable[..., dict[str, str]],
) -> None:
    url, agents = upstream
    payload = {
        "protocol": "gemini",
        "test_mode": "agy",
        "base_url": url,
        "model_name": "test-model",
        "credential": {"id": "cred-a", "name": "primary", "api_key": "test-only"},
    }
    endpoint = "/api/admin/site-model-tests"
    invalid = client.post(
        endpoint, headers=admin_headers, json={**payload, "protocol": "openai_chat"}
    )
    assert invalid.status_code == 400
    response = client.post(endpoint, headers=admin_headers, json=payload)
    assert response.status_code == 200
    assert response.json()["success"]
    assert response.json()["output_text"] == "OK"
    signature = (
        "google-genai-sdk/1.83.0 gl-go/go1.28-20261211-RC00 cl/1042562424 "
        "+8b66a5f510 X:boringcrypto,nogolistexportnewformat,noruntimecgopurego"
    )
    assert agents == [signature]
    site = valid_site_payload()
    site["base_urls"][0]["url"] = url
    create_site(site)
    create_model_group(
        items=[
            {
                "channel_id": "pc-1_openai_chat",
                "credential_id": "cred-1",
                "model_name": "gpt-4o",
                "enabled": True,
            }
        ]
    )
    headers = gateway_headers(create_gateway_key())
    for agent in (
        signature,
        signature + " extra",
        "google-genai-sdk/1.83.0",
        "ordinary/1",
    ):
        result = client.post(
            "/v1/chat/completions",
            headers={**headers, "user-agent": agent},
            json={
                "model": "gpt-4o",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
        assert result.status_code == 200
    page = client.get(
        "/api/admin/request-logs/page", headers=admin_headers, params={"agent": "agy"}
    ).json()
    assert page["total"] == 1
    assert page["items"][0]["agent"] == "agy"
    assert page["items"][0]["user_agent"] == signature
    for archived in (False, True):
        if archived:
            assert (
                client.delete(
                    "/api/admin/request-logs", headers=admin_headers
                ).status_code
                == 204
            )
        items = client.get(
            "/api/admin/overview-attribution",
            params={"dimension": "agent", "metric": "requests", "days": -1},
            headers=admin_headers,
        ).json()["items"]
        assert {item["key"]: item["requests"] for item in items} == {
            "agy": 1,
            "other": 3,
        }
