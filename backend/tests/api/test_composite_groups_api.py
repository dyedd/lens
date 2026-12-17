import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest
from conftest import openai_chat_channel_id, valid_site_payload
from fastapi.testclient import TestClient

GROUPS = "/api/admin/model-groups"


@pytest.fixture
def upstream() -> Iterator[tuple[str, list[dict[str, object]], Event, Event]]:
    requests: list[dict[str, object]] = []
    started, resume = Event(), Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"success":true,"group_ratio":{"standard":1.5}}')

        def do_POST(self) -> None:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(payload)
            failed = payload["model"] == "broken"
            self.send_response(503 if failed else 200)
            if failed:
                self.send_header("Retry-After", "60")
            streaming = payload.get("stream")
            self.send_header(
                "Content-Type", "text/event-stream" if streaming else "application/json"
            )
            self.end_headers()
            if failed:
                self.wfile.write(b'{"error":{"message":"unavailable"}}')
                return
            result = {
                "id": "chatcmpl-test",
                "model": payload["model"],
                "choices": [
                    {
                        "index": 0,
                        "delta" if streaming else "message": {
                            "role": "assistant",
                            "content": "ok",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 5,
                    "total_tokens": 1005,
                },
            }
            content = json.dumps(result)
            if streaming:
                self.wfile.write(
                    b'data: {"choices":[{"index":0,"delta":{"content":"start"}}]}\n\n'
                )
                self.wfile.flush()
                started.set()
                assert resume.wait(20)
                content = f"data: {content}\n\ndata: [DONE]\n\n"
            self.wfile.write(content.encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests, started, resume
        finally:
            server.shutdown()
            thread.join()


def test_composite_routing_and_billing(
    client: TestClient,
    admin_headers: dict[str, str],
    upstream: tuple[str, list[dict[str, object]], Event, Event],
) -> None:
    url, requests, started, resume = upstream
    site = valid_site_payload(model_name="first")
    site["base_urls"][0]["url"] = url
    site["credentials"][0].update(
        rate_source="newapi", rate_protocol_config_id="pc-1", rate_group="standard"
    )
    models = site["protocols"][0]["models"]
    models.extend(
        [{**models[0], "model_name": name} for name in ("second", "third", "broken")]
    )
    created = client.post("/api/admin/sites", headers=admin_headers, json=site)
    assert created.status_code == 201, created.text
    sync = client.post(
        f"/api/admin/sites/{created.json()['id']}/credentials/cred-1/rate-sync",
        headers=admin_headers,
    )
    assert sync.is_success, sync.text
    assert sync.json()["rate_multiplier"] == 1.5

    def create(name: str, **options: object) -> str:
        result = client.post(
            GROUPS, headers=admin_headers, json={"name": name, **options}
        )
        assert result.status_code == 201, result.text
        return result.json()["id"]

    def model(name: str) -> dict[str, str]:
        return {
            "channel_id": openai_chat_channel_id(),
            "credential_id": "cred-1",
            "model_name": name,
        }

    def ref(group_id: str) -> dict[str, str]:
        return {"kind": "group", "group_id": group_id}

    def rule(temperature: float) -> list[dict[str, object]]:
        return [{"path": "temperature", "action": "set", "value": temperature}]

    price = create("gpt6")
    price_path = "/api/admin/model-prices/gpt6"
    assert client.put(
        price_path, headers=admin_headers, json={"input_price_per_million": 3}
    ).is_success
    child = create(
        "gpt6-免费",
        pricing_group_id=price,
        items=[model("first"), model("second")],
        strategy="round_robin",
        param_override=rule(0.3),
    )

    direct = {"kind": "model", **model("third")}
    outer = create(
        "auto",
        route_entries=[ref(child), direct],
        strategy="round_robin",
        param_override=rule(0.6),
    )
    alias = create("shortcut", route_group_id=outer)
    for target in (alias, outer):
        rejected = client.post(
            GROUPS,
            headers=admin_headers,
            json={"name": "nested", "route_entries": [ref(target)]},
        )
        assert rejected.status_code == 400
    changed = client.put(
        f"{GROUPS}/{child}",
        headers=admin_headers,
        json={"items": [], "excluded_items": [], "route_entries": [direct]},
    )
    assert changed.status_code == 400
    assert "Only direct" in changed.text
    key = client.post(
        "/api/admin/gateway-api-keys",
        headers=admin_headers,
        json={
            "remark": "composite",
            "enabled": True,
            "allowed_models": ["auto", "shortcut"],
            "max_cost_usd": 0,
            "expires_at": None,
        },
    ).json()
    headers = {"Authorization": f"Bearer {key['api_key']}"}

    def chat(name: str, **options: object) -> int:
        return client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": name,
                "messages": [{"role": "user", "content": "ok"}],
                **options,
            },
        ).status_code

    def latest() -> dict[str, object]:
        row = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
            "items"
        ][0]
        return client.get(
            f"/api/admin/request-logs/{row['id']}", headers=admin_headers
        ).json()

    assert chat("gpt6-免费") == 403
    assert {
        row["id"] for row in client.get("/v1/models", headers=headers).json()["data"]
    } == {"auto", "shortcut"}
    assert client.put(
        f"{GROUPS}/{price}", headers=admin_headers, json={"name": "renamed"}
    ).is_success
    assert chat("shortcut") == 200
    first = latest()
    assert first["pricing_group_id"] == price
    assert first["pricing_group_name"] == "renamed"
    assert first["pricing_model_key"] == "gpt6"
    assert first["total_cost_usd"] == 0.0045
    assert chat("auto") == 200
    assert latest()["total_cost_usd"] == 0
    with ThreadPoolExecutor(max_workers=1) as pool:
        streaming = pool.submit(chat, "auto", temperature=0.2, stream=True)
        try:
            assert started.wait(10)
            assert client.put(
                price_path, headers=admin_headers, json={"input_price_per_million": 5}
            ).is_success
        finally:
            resume.set()
        assert streaming.result() == 200
    assert latest()["total_cost_usd"] == 0.0045
    assert chat("auto") == 200
    assert [body["model"] for body in requests] == ["first", "third", "second", "third"]
    assert requests[0]["temperature"] == 0.6
    assert requests[2]["temperature"] == 0.2
    assert client.put(
        price_path, headers=admin_headers, json={"input_price_per_million": 7}
    ).is_success
    assert (
        client.get(
            f"/api/admin/request-logs/{first['id']}", headers=admin_headers
        ).json()["total_cost_usd"]
        == 0.0045
    )
    broken = create("down", items=[model("broken")])
    entries = [
        ref(broken),
        {"kind": "model", **model("broken")},
        {**direct, "billing_model_name": "gpt6"},
    ]
    saved = client.put(
        f"{GROUPS}/{outer}",
        headers=admin_headers,
        json={"route_entries": entries, "strategy": "failover"},
    )
    assert saved.is_success, saved.text
    assert chat("auto") == 200
    assert [body["model"] for body in requests[4:]] == ["broken", "third"]
    assert latest()["total_cost_usd"] == 0.0105
    assert client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "failover_cooled_wait_seconds", "value": "1"}]},
    ).is_success
    assert client.put(
        f"{GROUPS}/{outer}", headers=admin_headers, json={"route_entries": entries[:2]}
    ).is_success
    cooled = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert cooled.status_code == 503
    assert int(cooled.headers["Retry-After"]) > 0
    assert len(requests) == 6
    for group_id, payload in [
        (outer, {"route_entries": [ref(outer)]}),
        (outer, {"route_entries": [direct, direct]}),
        (alias, {"pricing_group_id": price}),
        (alias, {"route_entries": [direct]}),
        (price, {"pricing_group_id": child}),
        (outer, {"route_entries": [ref("missing")]}),
        (outer, {"route_entries": [ref(alias)]}),
    ]:
        assert client.put(
            f"{GROUPS}/{group_id}", headers=admin_headers, json=payload
        ).status_code in (400, 409, 422)
    assert client.put(
        f"{GROUPS}/{outer}",
        headers=admin_headers,
        json={
            "pricing_group_id": price,
            "route_entries": [{**direct, "billing_model_name": "missing"}],
        },
    ).json()["missing_price_keys"] == ["missing"]
    assert chat("auto") == 200
    assert latest()["total_cost_usd"] == 0
    assert client.put(
        f"{GROUPS}/{outer}", headers=admin_headers, json={"route_entries": [direct]}
    ).is_success
    assert chat("auto") == 200
    assert latest()["total_cost_usd"] == 0.0105
    backup = client.get("/api/admin/backups/export", headers=admin_headers).json()

    def restore() -> int:
        return client.post(
            "/api/admin/backups/import",
            headers=admin_headers,
            files={"file": ("backup.json", json.dumps(backup), "application/json")},
        ).status_code

    assert restore() == 200
    restored = client.get(f"{GROUPS}/{outer}", headers=admin_headers).json()
    assert restored["pricing_group_id"] == price
    assert restored["price_key"] == "gpt6"
    assert restored["route_entries"][0]["model_name"] == "third"
    next(group for group in backup["groups"] if group["id"] == outer)[
        "route_entries"
    ] = [ref(outer)]
    assert restore() == 400
    assert client.get(f"{GROUPS}/{outer}", headers=admin_headers).json() == restored
    deletion = client.delete(f"{GROUPS}/{price}", headers=admin_headers)
    assert deletion.status_code == 409
    assert "gpt6-免费" in deletion.text
    cleared = client.put(
        f"{GROUPS}/{child}", headers=admin_headers, json={"pricing_group_id": None}
    )
    assert cleared.json()["pricing_group_id"] is None
