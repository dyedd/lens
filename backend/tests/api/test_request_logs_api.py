from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

import anyio
import httpx
import pytest
from conftest import gateway_headers, run_async, seed_request_log, valid_site_payload
from lens_backend.persistence.entities import RequestLogEntity
from lens_gateway.models.privacy import PrivacyHit


def test_request_log_page_reports_client_and_upstream_protocols(
    client, admin_headers, app_state
) -> None:
    seed_request_log(
        app_state,
        protocol="openai_chat",
        channel_id="site-a_openai_responses",
    )

    response = client.get("/api/admin/request-logs/page", headers=admin_headers)

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["protocol"] == "openai_chat"
    assert item.get("upstream_protocol") == "openai_responses", item


@pytest.mark.parametrize(
    ("phase", "protocol"),
    [
        ("connecting", "openai_chat"),
        ("body", "openai_chat"),
        ("streaming", "openai_chat"),
        ("first_chunk", "openai_chat"),
        ("streaming", "openai_responses"),
        ("streaming", "anthropic"),
        ("streaming", "gemini"),
    ],
)
def test_cancel_request_stops_upstream_and_keeps_log(
    client, admin_headers, monkeypatch, create_site_group_and_key, phase, protocol
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, group, key = create_site_group_and_key()
    blocked = Event()
    closed = Event()
    calls = 0
    is_stream = phase in {"streaming", "first_chunk"}

    async def wait_for_cancel():
        blocked.set()
        with anyio.fail_after(10):
            await anyio.sleep_forever()

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            if phase == "streaming":
                yield b'data: {"choices":[{"delta":{"content":"hello"}}],"usage":{"prompt_tokens":3,"completion_tokens":1,"total_tokens":4}}\n\n'
            await wait_for_cancel()

        async def aclose(self):
            await anyio.sleep(0)
            closed.set()

    async def send(_client, upstream, *, stream, body_bytes):
        nonlocal calls
        calls += 1
        if b"unrelated" in body_bytes:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
                request=httpx.Request("POST", upstream.url),
            )
        if phase == "connecting":
            try:
                await wait_for_cancel()
            finally:
                closed.set()
        return httpx.Response(
            200,
            stream=SlowStream(),
            headers={
                "content-type": "text/event-stream" if is_stream else "application/json"
            },
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    path = "/v1/chat/completions"
    body = {
        "model": group["name"],
        "stream": is_stream,
        "messages": [{"role": "user", "content": "hello"}],
    }
    if protocol == "openai_responses":
        path = "/v1/responses"
        body = {"model": group["name"], "stream": True, "input": "hello"}
    elif protocol == "anthropic":
        path = "/v1/messages"
        body["max_tokens"] = 16
    elif protocol == "gemini":
        path = f"/v1beta/models/{group['name']}:streamGenerateContent"
        body = {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]}
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            client.post,
            path,
            headers=gateway_headers(key),
            json=body,
        )
        assert blocked.wait(5), "upstream did not start"
        page = client.get("/api/admin/request-logs/page", headers=admin_headers).json()
        log = page["items"][0]
        assert log["can_cancel"] is True
        active_detail = client.get(
            f"/api/admin/request-logs/{log['id']}", headers=admin_headers
        ).json()
        assert active_detail["attempts"][0]["upstream_started"] is True
        other = client.post(
            "/v1/chat/completions",
            headers=gateway_headers(key),
            json={
                "model": group["name"],
                "messages": [{"role": "user", "content": "unrelated"}],
            },
        )
        assert other.status_code == 200, other.text
        cancelled = client.post(
            f"/api/admin/request-logs/{log['id']}/cancel", headers=admin_headers
        )
        assert cancelled.status_code == 204, cancelled.text
        response = future.result(timeout=5)

    assert closed.is_set()
    assert calls == 2
    assert response.status_code == (200 if is_stream else 499)
    assert "Request cancelled by administrator" in response.text
    if protocol == "gemini":
        assert '"status": "CANCELLED"' in response.text
    elif protocol != "anthropic":
        assert "request_cancelled" in response.text
    detail = client.get(
        f"/api/admin/request-logs/{log['id']}", headers=admin_headers
    ).json()
    assert detail["lifecycle_status"] == "cancelled"
    assert detail["can_cancel"] is False
    assert detail["status_code"] == 499
    assert detail["attempts"][0]["success"] is False
    assert detail["attempts"][0]["upstream_started"] is True
    assert detail["upstream_model_name"] == "gpt-4o"
    if phase == "streaming":
        assert detail["input_tokens"] == 3
        assert detail["output_tokens"] == 1
    health = client.get("/api/admin/model-health", headers=admin_headers).json()
    assert all(item["cooldown_remaining_seconds"] == 0 for item in health["items"])
    assert (
        client.post(
            f"/api/admin/request-logs/{log['id']}/cancel", headers=admin_headers
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/admin/request-logs/999999/cancel", headers=admin_headers
        ).status_code
        == 404
    )


def test_cancel_request_during_cooldown_keeps_previous_failures(
    client, admin_headers, monkeypatch, create_site_group_and_key
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    _, group, key = create_site_group_and_key()
    calls = 0

    async def send(_client, upstream, *, stream, body_bytes):
        nonlocal calls
        calls += 1
        return httpx.Response(
            429,
            headers={"Retry-After": "60"},
            json={"error": {"message": "rate limited"}},
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    body = {"model": group["name"], "messages": [{"role": "user", "content": "hello"}]}
    first = client.post("/v1/chat/completions", headers=gateway_headers(key), json=body)
    assert first.status_code == 429
    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={"items": [{"key": "failover_cooled_wait_seconds", "value": "30"}]},
    )
    assert settings.status_code == 200, settings.text
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            client.post, "/v1/chat/completions", headers=gateway_headers(key), json=body
        )
        deadline = monotonic() + 5
        while monotonic() < deadline:
            logs = client.get(
                "/api/admin/request-logs/page",
                headers=admin_headers,
                params={"status": "running"},
            ).json()["items"]
            if logs and logs[0]["can_cancel"]:
                break
            sleep(0.01)
        else:
            pytest.fail("request did not enter cooldown wait")
        log_id = logs[0]["id"]
        cancelled = client.post(
            f"/api/admin/request-logs/{log_id}/cancel", headers=admin_headers
        )
        assert cancelled.status_code == 204
        assert future.result(timeout=5).status_code == 499
    assert calls == 1
    log = client.get(f"/api/admin/request-logs/{log_id}", headers=admin_headers).json()
    assert log["lifecycle_status"] == "cancelled"
    assert log["attempts"][0]["status_code"] == 503
    assert "rate limited" in log["attempts"][0]["error_message"]
    failed = client.get(
        "/api/admin/request-logs/page",
        headers=admin_headers,
        params={"status": "failed"},
    ).json()["items"]
    assert len(failed) == 1
    assert failed[0]["status_code"] == 429


@pytest.mark.parametrize("mode", ["model", "channel"])
def test_request_health_summarizes_success_and_failure(
    client, admin_headers, app_state, create_site_group_and_key, mode
) -> None:
    site, group, _ = create_site_group_and_key()
    seed_request_log(app_state, success=True)
    seed_request_log(app_state, success=False)

    response = client.get(
        "/api/admin/model-health",
        headers=admin_headers,
        params={"mode": mode, "hours": 1},
    )
    assert response.status_code == 200, response.text
    name = group["name"] if mode == "model" else site["name"]
    item = next(item for item in response.json()["items"] if item["name"] == name)
    assert item["success_count"] == 1
    assert item["total_count"] == 2
    assert item["tier"] == "major"
    assert sum(bucket["total_count"] for bucket in item["buckets"]) == 2
    assert sum(bucket["success_count"] for bucket in item["buckets"]) == 1


def test_health_counts_requests_at_utc_bucket_boundaries(
    client, admin_headers, app_state, create_site_group_and_key
) -> None:
    _, group, _ = create_site_group_and_key()
    start = datetime(2026, 12, 2, 8, 30, 45, 654321, tzinfo=UTC)
    end = start + timedelta(hours=1)
    minute = timedelta(minutes=1)
    tick = timedelta(microseconds=1)
    timestamps = [
        start - tick,
        start,
        start + minute - tick,
        start + minute,
        end - tick,
        end,
    ]
    log_ids = [
        seed_request_log(app_state, success=i % 2 == 0).id
        for i in range(len(timestamps))
    ]

    async def set_times() -> None:
        async with app_state.session_factory.begin() as session:
            for log_id, timestamp in zip(log_ids, timestamps, strict=True):
                row = await session.get(RequestLogEntity, log_id)
                row.created_at = timestamp.replace(tzinfo=None)

    run_async(set_times())
    with patch(
        "lens_backend.persistence.repositories.request_log.health.datetime"
    ) as clock:
        clock.now.return_value = end
        response = client.get(
            "/api/admin/model-health",
            headers=admin_headers,
            params={"hours": 1, "query": group["name"]},
        )
    assert response.status_code == 200, response.text
    buckets = response.json()["items"][0]["buckets"]
    assert [(b["total_count"], b["success_count"]) for b in buckets] == [
        (2, 1),
        (1, 0),
        *[(0, 0)] * 57,
        (1, 1),
    ]


@pytest.mark.parametrize("mode", ["model", "channel"])
@pytest.mark.parametrize("scope", ["key", "model", "channel"])
def test_health_cooldown_reset_restores_selected_routes(
    client,
    admin_headers,
    monkeypatch,
    create_site_group_and_key,
    create_site,
    mode,
    scope,
) -> None:
    import lens_backend.service.proxy.proxy_upstream as proxy_upstream

    site, group, key = create_site_group_and_key()
    other_site = create_site(
        valid_site_payload(
            name="Other Site",
            base_id="base-2",
            credential_id="cred-2",
            protocol_config_id="pc-2",
            model_name="other-model",
        )
    )
    settings = client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "items": [
                {"key": "failover_cooled_wait_seconds", "value": "0"},
                {
                    "key": "cooldown_detection_rules",
                    "value": json.dumps(
                        {
                            "rules": [
                                {
                                    "name": "provider cooldown",
                                    "status_code": 429,
                                    "scope": scope,
                                    "action": "retry_key"
                                    if scope == "key"
                                    else "retry_channel",
                                    "category": "rate_limit",
                                    "cooldown_seconds": 120,
                                }
                            ]
                        }
                    ),
                },
            ]
        },
    )
    assert settings.status_code == 200, settings.text
    is_recovered = False
    upstream_calls = 0

    async def send(_client, upstream, *, stream, body_bytes):
        nonlocal upstream_calls
        upstream_calls += 1
        return httpx.Response(
            200 if is_recovered else 429,
            json=(
                {
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "ok"},
                            "finish_reason": "stop",
                        }
                    ]
                }
                if is_recovered
                else {"error": {"message": "provider cooldown"}}
            ),
            request=httpx.Request("POST", upstream.url),
        )

    monkeypatch.setattr(proxy_upstream, "_send_upstream", send)
    for model in (group["name"], "other-model"):
        response = client.post(
            "/v1/chat/completions",
            headers=gateway_headers(key),
            json={"model": model, "messages": [{"role": "user", "content": "hello"}]},
        )
        assert response.status_code == 429, response.text

    response = client.get(
        "/api/admin/model-health", headers=admin_headers, params={"mode": mode}
    )
    assert response.status_code == 200, response.text
    item_id = group["id"] if mode == "model" else site["id"]
    item = next(item for item in response.json()["items"] if item["id"] == item_id)
    assert 0 < item["cooldown_remaining_seconds"] <= 120
    assert item["total_count"] == 1

    reset = client.post(
        f"/api/admin/model-health/{item_id}/reset-cooldown",
        headers=admin_headers,
        params={"mode": mode},
    )
    assert reset.status_code == 204, reset.text
    items = client.get(
        "/api/admin/model-health", headers=admin_headers, params={"mode": mode}
    ).json()["items"]
    restored = next(item for item in items if item["id"] == item_id)
    assert restored["cooldown_remaining_seconds"] == 0
    assert restored["total_count"] == item["total_count"]
    assert restored["buckets"] != []
    other = next(item for item in items if item["id"] != item_id)
    assert other["cooldown_remaining_seconds"] > 0
    if mode == "channel":
        assert other["id"] == other_site["id"]

    is_recovered = True
    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(key),
        json={
            "model": group["name"],
            "messages": [{"role": "user", "content": "hello"}],
        },
    )
    assert response.status_code == 200, response.text
    assert upstream_calls == 3


def test_request_log_page_returns_seeded_logs(client, admin_headers, app_state) -> None:
    logs = {
        "codex": seed_request_log(app_state, user_agent="CoDeX-TuI/0.1"),
        "claude_code": seed_request_log(app_state, user_agent="claude-cli/1.0"),
        "other": seed_request_log(app_state, user_agent="pytest"),
        "unknown": seed_request_log(app_state, user_agent=""),
    }

    response = client.get("/api/admin/request-logs/page", headers=admin_headers)

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 4
    assert {row["id"] for row in payload["items"]} == {log.id for log in logs.values()}
    for agent, log in logs.items():
        filtered = client.get(
            "/api/admin/request-logs/page",
            params={"agent": agent},
            headers=admin_headers,
        )
        assert filtered.status_code == 200, filtered.text
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["id"] == log.id


def test_request_log_filter_options_exclude_their_own_dimension(
    client, admin_headers, app_state
) -> None:
    for channel, key, model in [
        ("a", "key-a", "gpt-4o"),
        ("b", "key-a", "gpt-4o"),
        ("a", "key-b", "gpt-4o"),
        ("a", "key-a", "claude-sonnet"),
    ]:
        seed_request_log(
            app_state,
            channel_id=channel,
            gateway_key_id=key,
            requested_group_name=model,
            resolved_group_name=model,
        )
    filters = {"channel": "a", "gateway_key_id": "key-a", "model_prefix": "gpt"}
    options = client.get(
        "/api/admin/request-logs/filter-options", headers=admin_headers, params=filters
    )
    assert options.status_code == 200, options.text
    payload = options.json()
    assert {item["id"] for item in payload["channels"]} == {"a", "b"}
    assert {item["id"] for item in payload["gateway_keys"]} == {"key-a", "key-b"}
    assert payload["model_names"] == ["claude-sonnet", "gpt-4o"]
    page = client.get(
        "/api/admin/request-logs/page", headers=admin_headers, params=filters
    ).json()
    assert {key: page[key] for key in payload} == payload
    lean = client.get(
        "/api/admin/request-logs/page",
        headers=admin_headers,
        params={**filters, "include_filter_options": False},
    ).json()
    assert lean["items"] == page["items"]
    assert lean["total"] == page["total"] == 1
    assert all(lean[key] == [] for key in payload)


def test_request_log_privacy_filters_report_handling_and_block_results(
    client, admin_headers, app_state
) -> None:
    masked_failure = seed_request_log(
        app_state,
        success=False,
        status_code=429,
        error_message="Rate limited",
    )
    warned_success = seed_request_log(app_state)
    blocked_failure = seed_request_log(
        app_state,
        success=False,
        status_code=400,
        error_message="Request blocked by privacy rules",
    )
    legacy_block = seed_request_log(
        app_state,
        success=False,
        status_code=400,
        error_message="Request blocked by privacy rules",
    )
    legacy_non_block = seed_request_log(
        app_state,
        success=False,
        status_code=400,
        error_message="Request blocked by privacy rules",
    )

    async def add_privacy_summaries() -> None:
        async with app_state.session_factory.begin() as session:
            for log, action, status in (
                (masked_failure, "mask", "checked"),
                (warned_success, "warn", "checked"),
                (blocked_failure, "block", "blocked"),
                (legacy_block, "block", None),
                (legacy_non_block, "mask", None),
            ):
                row = await session.get(RequestLogEntity, log.id)
                row.privacy_summary_json = json.dumps(
                    [
                        PrivacyHit(
                            category="personal",
                            action=action,
                            count=1,
                            placeholders=["[[Le123456789]]"],
                        ).model_dump(mode="json")
                    ]
                )
                row.privacy_status = status

    run_async(add_privacy_summaries())

    for filter_value, expected_ids in (
        ("masked", {masked_failure.id, legacy_non_block.id}),
        ("warned", {warned_success.id}),
        ("blocked", {blocked_failure.id, legacy_block.id}),
        ("failed_masked", {masked_failure.id, legacy_non_block.id}),
    ):
        response = client.get(
            "/api/admin/request-logs/page",
            params={"privacy": filter_value},
            headers=admin_headers,
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["total"] == len(expected_ids)
        assert {item["id"] for item in payload["items"]} == expected_ids
        assert all(item["privacy_count"] == 1 for item in payload["items"])
        if filter_value == "blocked":
            assert all(item["privacy_status"] == "blocked" for item in payload["items"])
    detail = client.get(
        f"/api/admin/request-logs/{blocked_failure.id}", headers=admin_headers
    ).json()
    assert detail["privacy_status"] == "blocked"
    assert detail["privacy_summary"][0]["action"] == "block"


def test_request_log_page_filters_overview_period_model_channel_and_agent(
    client, admin_headers, app_state
) -> None:
    matching = seed_request_log(app_state, resolved_group_name="model/a", success=False)
    old = seed_request_log(app_state, resolved_group_name="model/a", success=False)
    seed_request_log(app_state, resolved_group_name="model.a", success=False)
    seed_request_log(app_state, resolved_group_name="model/a", success=True)
    seed_request_log(
        app_state, resolved_group_name="model/a", channel_id="other", success=False
    )
    seed_request_log(
        app_state,
        resolved_group_name="model/a",
        user_agent="claude-cli/1.0",
        success=False,
    )

    async def set_old_date():
        async with app_state.session_factory.begin() as session:
            row = await session.get(RequestLogEntity, old.id)
            row.created_at -= timedelta(days=40)

    run_async(set_old_date())
    response = client.get(
        "/api/admin/request-logs/page",
        params={
            "days": -1,
            "status": "failed",
            "upstream_model": "model/a",
            "channel": matching.channel_id,
            "agent": "other",
        },
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["id"] == matching.id
    response = client.get(
        "/api/admin/request-logs/page",
        params={
            "days": 0,
            "status": "failed",
            "upstream_model": "model/a",
            "channel": matching.channel_id,
            "agent": "other",
        },
        headers=admin_headers,
    )
    assert response.json()["total"] == 2


def test_request_log_detail_returns_saved_content(
    client, admin_headers, app_state
) -> None:
    log = seed_request_log(app_state)

    response = client.get(f"/api/admin/request-logs/{log.id}", headers=admin_headers)

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == log.id
    assert payload["request_content"] == '{"model":"gpt-4o"}'
    assert payload["response_content"] == '{"ok":true}'

    async def store_gemini_request():
        async with app_state.session_factory.begin() as session:
            row = await session.get(RequestLogEntity, log.id)
            row.request_content = json.dumps(
                {
                    "model": "gemini-test",
                    "generationConfig": {"thinkingConfig": {"thinkingLevel": "HIGH"}},
                    "reasoning_effort": "low",
                }
            )

    run_async(store_gemini_request())
    detail = client.get(f"/api/admin/request-logs/{log.id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["reasoning_effort"] == "high"
    page = client.get("/api/admin/request-logs/page", headers=admin_headers)
    assert page.json()["items"][0]["reasoning_effort"] == "high"


def test_clear_request_logs_removes_saved_logs(
    client, admin_headers, app_state
) -> None:
    seed_request_log(app_state)

    response = client.delete("/api/admin/request-logs", headers=admin_headers)

    assert response.status_code == 204
    page = client.get("/api/admin/request-logs/page", headers=admin_headers)
    assert page.json()["total"] == 0


def test_delete_selected_request_logs_removes_terminal_logs(
    client, admin_headers, app_state
) -> None:
    log = seed_request_log(app_state)

    response = client.post(
        "/api/admin/request-logs-batch-delete",
        headers=admin_headers,
        json={"ids": [log.id]},
    )

    assert response.status_code == 204
    page = client.get("/api/admin/request-logs/page", headers=admin_headers)
    assert page.json()["total"] == 0
