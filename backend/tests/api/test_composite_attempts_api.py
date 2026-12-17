import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import monotonic, sleep

import pytest
from conftest import gateway_headers, run_async, valid_site_payload
from fastapi.testclient import TestClient

from app.gateway.service.app_state import AppState

GROUPS = "/api/admin/model-groups"
CHAT = "/v1/chat/completions"
MESSAGES = [{"role": "user", "content": "hello"}]


class Routes:
    def __init__(self, client: TestClient, admin: dict[str, str], url: str) -> None:
        self.client: TestClient = client
        self.admin: dict[str, str] = admin
        self.url: str = url
        self.sent: list[dict[str, object]] = []
        key = client.post(
            "/api/admin/gateway-api-keys",
            headers=admin,
            json={
                "remark": "integration",
                "enabled": True,
                "allowed_models": [],
                "max_cost_usd": 0,
                "expires_at": None,
            },
        )
        self.headers: dict[str, str] = gateway_headers(key.json())

    def model(
        self, name: str, protocol: str = "openai_chat", *, rate: bool = False
    ) -> dict[str, str]:
        site = valid_site_payload(
            name=name,
            base_id=f"base-{name}",
            credential_id=f"cred-{name}",
            protocol_config_id=f"pc-{name}",
            model_name=name,
            protocols=[protocol],
        )
        site["base_urls"][0]["url"] = self.url
        if rate:
            site["credentials"][0].update(
                rate_source="newapi",
                rate_protocol_config_id=f"pc-{name}",
                rate_group="standard",
            )
        result = self.client.post("/api/admin/sites", headers=self.admin, json=site)
        assert result.status_code == 201, result.text
        if rate:
            sync = self.client.post(
                f"/api/admin/sites/{result.json()['id']}/credentials/cred-{name}/rate-sync",
                headers=self.admin,
            )
            assert sync.json()["rate_multiplier"] == 1.5
        return {
            "channel_id": f"pc-{name}_{protocol}",
            "credential_id": f"cred-{name}",
            "model_name": name,
        }

    def group(self, name: str, **values: object) -> str:
        result = self.client.post(
            GROUPS, headers=self.admin, json={"name": name, **values}
        )
        assert result.status_code == 201, result.text
        return result.json()["id"]

    def chat(self, model: str, **params: object) -> int:
        return self.client.post(
            CHAT,
            headers=self.headers,
            json={"model": model, "messages": MESSAGES, **params},
        ).status_code

    def logs(self) -> list[dict[str, object]]:
        return self.client.get(
            "/api/admin/request-logs/page", headers=self.admin
        ).json()["items"]


@pytest.fixture
def routes(client: TestClient, admin_headers: dict[str, str]) -> Iterator[Routes]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"success":true,"group_ratio":{"standard":1.5}}')

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fixture.sent.append(body)
            failed = body["model"].startswith("fail-")
            self.send_response(503 if failed else 200)
            if failed:
                self.send_header("Retry-After", "60")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if failed:
                self.wfile.write(b'{"error":{"message":"unavailable"}}')
            elif self.path.endswith("/messages"):
                self.wfile.write(
                    b'{"type":"message","role":"assistant","model":"engine","content":[{"type":"text","text":"OK"}],"stop_reason":"end_turn"}'
                )
            elif self.path.endswith("/responses"):
                self.wfile.write(
                    b'{"id":"resp-1","object":"response","model":"engine","status":"completed","output":[{"type":"message","role":"assistant","content":[{"type":"output_text","text":"OK"}]}]}'
                )
            else:
                self.wfile.write(
                    b'{"model":"engine","choices":[{"message":{"role":"assistant","content":"OK"},"finish_reason":"stop"}],"usage":{"prompt_tokens":1000,"completion_tokens":1,"total_tokens":1001}}'
                )

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        fixture = Routes(
            client, admin_headers, f"http://127.0.0.1:{server.server_port}/v1"
        )
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield fixture
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(
    ("protocol", "incoming", "outgoing"),
    [
        ("openai_responses", "max_tokens", "max_output_tokens"),
        ("openai_chat", "max_output_tokens", "max_tokens"),
        ("anthropic", "max_tokens", "max_tokens"),
        ("openai_responses", "max_completion_tokens", "max_output_tokens"),
    ],
)
def test_converted_explicit_limit(
    routes: Routes, protocol: str, incoming: str, outgoing: str
) -> None:
    item = routes.model("engine", protocol)
    routes.group(
        "auto",
        route_entries=[{"kind": "model", **item}],
        param_override=[{"action": "set", "path": outgoing, "value": 1024}],
    )
    for params in ({incoming: 128}, {}):
        if protocol == "openai_chat":
            result = routes.client.post(
                "/v1/responses",
                headers=routes.headers,
                json={"model": "auto", "input": "hi", **params},
            )
            assert result.status_code == 200, result.text
        else:
            assert routes.chat("auto", **params) == 200
    assert [body[outgoing] for body in routes.sent] == [128, 1024]
    routes.group(
        "ordinary",
        items=[item],
        param_override=[{"action": "set", "path": outgoing, "value": 1024}],
    )
    if protocol == "openai_chat":
        assert routes.client.post(
            "/v1/responses",
            headers=routes.headers,
            json={"model": "ordinary", "input": "hi", incoming: 128},
        ).is_success
    else:
        assert routes.chat("ordinary", **{incoming: 128}) == 200
    assert routes.sent[-1][outgoing] == 1024


def test_disabled_primary_media_fallback(routes: Routes) -> None:
    primary = routes.model("primary")
    vision = routes.group("vision", items=[routes.model("image")])
    child = routes.group(
        "child", items=[{**primary, "enabled": False}], fallback_group_ids=[vision]
    )
    entry = {"kind": "group", "group_id": child}
    routes.group("single", route_entries=[entry])
    routes.group(
        "multiple", route_entries=[entry, {"kind": "model", **routes.model("next")}]
    )
    media = [
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": "https://example.invalid/picture.png"},
                }
            ],
        }
    ]
    assert routes.chat("child", messages=media) == 200
    assert routes.chat("single", messages=media) == 200
    assert routes.chat("single") == 503
    assert routes.chat("multiple", messages=media) == 200
    assert routes.chat("multiple") == 200
    assert [body["model"] for body in routes.sent] == [
        "image",
        "image",
        "image",
        "next",
    ]


@pytest.mark.parametrize("send_first", [True, False])
def test_cancelled_route_identity(routes: Routes, send_first: bool) -> None:
    second = routes.group("secondary", items=[routes.model("fail-b")])
    entries = [{"kind": "group", "group_id": second}]
    first = routes.group("initial", items=[routes.model("fail-a")])
    for name, cost in (("initial", 3), ("secondary", 8)):
        assert routes.client.put(
            f"/api/admin/model-prices/{name}",
            headers=routes.admin,
            json={"input_price_per_million": cost},
        ).is_success
    if send_first:
        entries.insert(0, {"kind": "group", "group_id": first})
    routes.group("auto", route_entries=entries)
    assert routes.chat("secondary") == 503
    assert routes.client.put(
        "/api/admin/settings",
        headers=routes.admin,
        json={"items": [{"key": "failover_cooled_wait_seconds", "value": "30"}]},
    ).is_success
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(routes.chat, "auto")
        deadline = monotonic() + 10
        while monotonic() < deadline:
            row = routes.logs()[0]
            if (
                row["requested_group_name"] == "auto"
                and row["can_cancel"]
                and len(routes.sent) == 1 + int(send_first)
            ):
                sleep(0.3)
                break
            sleep(0.02)
        else:
            pytest.fail("Request did not reach cooldown wait")
        path = f"/api/admin/request-logs/{row['id']}"
        assert (
            routes.client.post(f"{path}/cancel", headers=routes.admin).status_code
            == 204
        )
        assert pending.result(timeout=5) == 499
    detail = routes.client.get(path, headers=routes.admin).json()
    assert detail["status_code"] == 499
    assert detail["total_cost_usd"] == 0
    assert detail["pricing_group_name"] == ("initial" if send_first else None)
    assert detail["channel_id"] == ("pc-fail-a_openai_chat" if send_first else None)
    assert [attempt["upstream_started"] for attempt in detail["attempts"]] == (
        [True, False] if send_first else [False]
    )
    assert detail["upstream_model_name"] == ("fail-a" if send_first else None)
    assert detail["resolved_group_name"] == ("initial" if send_first else None)
    assert detail["pricing_group_id"] == (first if send_first else None)
    assert detail["pricing_model_key"] == ("initial" if send_first else None)
    items = routes.client.get(
        "/api/admin/overview-attribution",
        headers=routes.admin,
        params={"dimension": "model", "metric": "requests", "days": -1},
    ).json()["items"]
    assert {
        item["key"]: (item["requests"], item["failed_requests"]) for item in items
    } == {"fail-b": (1, 1), "fail-a" if send_first else "": (1, 0)}


def test_manual_member_price(routes: Routes, app_state: AppState) -> None:
    model = routes.model("engine", rate=True)
    group = routes.group(
        "auto",
        route_entries=[{"kind": "model", **model, "billing_model_name": "independent"}],
    )
    assert routes.chat("auto") == 200
    before = routes.logs()[0]
    assert before["total_cost_usd"] == 0
    path = "/api/admin/model-prices/independent"
    listing = routes.client.get("/api/admin/model-prices", headers=routes.admin).json()[
        "items"
    ]
    assert sum(row["model_key"] == "independent" for row in listing) == 1
    assert routes.client.get("/api/admin/model-prices").status_code == 401
    allowed = run_async(app_state.group_repo.list_price_keys())
    assert "independent" in allowed
    run_async(
        app_state.model_price_repo.sync_model_prices(
            [
                {
                    "model_key": "independent",
                    "input_price_per_million": 1,
                    "pricing_mode": "tokens",
                }
            ],
            allowed_keys=allowed,
            synced_at="2026-12-01T00:00:00Z",
        )
    )
    run_async(
        app_state.model_price_repo.sync_model_prices(
            [], allowed_keys=allowed, synced_at="2026-12-02T00:00:00Z"
        )
    )
    assert routes.chat("auto") == 200
    assert routes.logs()[0]["total_cost_usd"] == 0.0015
    for price in (3, 5):
        saved = routes.client.put(
            path, headers=routes.admin, json={"input_price_per_million": price}
        )
        assert saved.status_code == 200, saved.text
        run_async(
            app_state.model_price_repo.sync_model_prices(
                [
                    {
                        "model_key": "independent",
                        "input_price_per_million": 8,
                        "pricing_mode": "tokens",
                    }
                ],
                allowed_keys=allowed,
                synced_at="2026-12-03T00:00:00Z",
            )
        )
        assert routes.chat("auto") == 200
        assert routes.logs()[0]["total_cost_usd"] == price * 1.5 / 1000
    assert (
        routes.client.get(f"{GROUPS}/{group}", headers=routes.admin).json()[
            "missing_price_keys"
        ]
        == []
    )
    assert (
        routes.client.get(
            f"/api/admin/request-logs/{before['id']}", headers=routes.admin
        ).json()["total_cost_usd"]
        == 0
    )
    assert (
        routes.client.put(
            "/api/admin/model-prices/unrelated",
            headers=routes.admin,
            json={"input_price_per_million": 1},
        ).status_code
        == 400
    )

    child = routes.group("child", items=[model])
    shared = routes.group(
        "shared",
        route_entries=[
            {"kind": "group", "group_id": child, "billing_model_name": "independent"}
        ],
    )
    assert routes.client.delete(f"{GROUPS}/{group}", headers=routes.admin).is_success
    assert routes.chat("shared") == 200
    assert routes.logs()[0]["total_cost_usd"] == 0.0075
    assert routes.client.delete(f"{GROUPS}/{shared}", headers=routes.admin).is_success
    assert (
        routes.client.put(
            path, headers=routes.admin, json={"input_price_per_million": 7}
        ).status_code
        == 400
    )


def test_direct_member_without_matching_group(routes: Routes) -> None:
    engine = routes.model("engine")
    rows = routes.client.get(GROUPS, headers=routes.admin).json()
    group_id = next(row["id"] for row in rows if row["name"] == "engine")
    assert routes.client.delete(f"{GROUPS}/{group_id}", headers=routes.admin).is_success
    routes.group("auto", route_entries=[{"kind": "model", **engine}])
    assert [
        row["name"] for row in routes.client.get(GROUPS, headers=routes.admin).json()
    ] == ["auto"]
    prices = routes.client.get("/api/admin/model-prices", headers=routes.admin).json()[
        "items"
    ]
    assert [row["model_key"] for row in prices] == ["engine"]
    assert routes.client.put(
        "/api/admin/model-prices/engine",
        headers=routes.admin,
        json={"input_price_per_million": 2},
    ).is_success
    assert routes.chat("auto") == 200
    assert routes.logs()[0]["total_cost_usd"] == 0.002


@pytest.mark.parametrize("kind", ["ordinary", "model", "group"])
def test_inherited_image_price_protocol(routes: Routes, kind: str) -> None:
    source = routes.group("rate-card")
    image = routes.model("picture", "openai_image")
    if kind == "ordinary":
        routes.group("consumer", items=[image], pricing_group_id=source)
    else:
        entry = (
            {"kind": "group", "group_id": routes.group("child", items=[image])}
            if kind == "group"
            else {"kind": "model", **image}
        )
        routes.group("consumer", route_entries=[entry], pricing_group_id=source)
    assert routes.client.put(
        f"{GROUPS}/{source}", headers=routes.admin, json={"name": "renamed"}
    ).is_success
    path = "/api/admin/model-prices"
    prices = routes.client.get(path, headers=routes.admin).json()["items"]
    by_key = {price["model_key"]: price["protocols"] for price in prices}
    assert "renamed" not in by_key
    assert "consumer" not in by_key
    assert by_key["rate-card"] == ["openai_image"]
    saved = routes.client.put(
        f"{path}/rate-card",
        headers=routes.admin,
        json={"pricing_mode": "non_tokens", "image_price_per_image": 0.04},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["protocols"] == ["openai_image"]
    prices = routes.client.get(path, headers=routes.admin).json()["items"]
    price = next(row for row in prices if row["model_key"] == "rate-card")
    assert price["pricing_mode"] == "non_tokens"
    assert price["image_price_per_image"] == 0.04


@pytest.mark.parametrize("kind", ["model", "group"])
def test_mixed_price_protocols_respect_member_override(
    routes: Routes, kind: str
) -> None:
    source = routes.group("shared")
    image = routes.model("picture", "openai_image")
    text = routes.model("chat")
    entry = (
        {"kind": "group", "group_id": routes.group("child", items=[image])}
        if kind == "group"
        else {"kind": "model", **image}
    )
    routes.group(
        "mixed",
        pricing_group_id=source,
        route_entries=[
            {"kind": "model", **text},
            {**entry, "billing_model_name": "image-only"},
        ],
    )

    def protocols() -> dict[str, list[str]]:
        prices = routes.client.get(
            "/api/admin/model-prices", headers=routes.admin
        ).json()["items"]
        return {price["model_key"]: price["protocols"] for price in prices}

    before = protocols()
    assert before["image-only"] == ["openai_image"]
    assert "openai_image" not in before["shared"]
    assert "openai_chat" in before["shared"]
    routes.group("also-image", items=[image], pricing_group_id=source)
    after = protocols()
    assert set(after["shared"]) == {*before["shared"], "openai_image"}
    assert after["image-only"] == ["openai_image"]
