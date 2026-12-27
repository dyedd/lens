from __future__ import annotations

import re
import time

import httpx
from conftest import LensServer, LoopbackUpstream

SCRIPT_SRC_RE = re.compile(r'<script[^>]+src="([^"]+\.js)"')
UPSTREAM_MODEL = "e2e-upstream-model"
ALIAS_GROUP_NAME = "e2e-alias-group"
LOG_POLL_TIMEOUT_SECONDS = 10.0


def _admin_login(client: httpx.Client, password: str) -> dict[str, str]:
    response = client.post(
        "/api/admin/session",
        json={"username": "admin", "password": password},
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    assert isinstance(token, str) and token
    return {"Authorization": f"Bearer {token}"}


def _wait_for_request_log_id(
    client: httpx.Client,
    admin_headers: dict[str, str],
    *,
    excluded_ids: set[int],
    gateway_key_id: str,
    requested_group_name: str,
) -> int:
    deadline = time.monotonic() + LOG_POLL_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        response = client.get("/api/admin/request-logs/page", headers=admin_headers)
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        for item in items:
            log_id = int(item["id"])
            if (
                log_id not in excluded_ids
                and str(item.get("gateway_key_id", "")) == gateway_key_id
                and item.get("requested_group_name") == requested_group_name
                and item.get("lifecycle_status") == "succeeded"
            ):
                return log_id
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for matching request log entry")


def _assert_console_assets(client: httpx.Client) -> None:
    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert "text/html" in login_page.headers.get("content-type", "")
    match = SCRIPT_SRC_RE.search(login_page.text)
    assert match is not None, "Expected built JS script reference in /login HTML"

    asset_path = match.group(1)
    asset = client.get(asset_path)
    assert asset.status_code == 200
    content_type = asset.headers.get("content-type", "").lower()
    assert "javascript" in content_type or "ecmascript" in content_type
    assert asset.text.strip()
    assert not asset.text.lstrip().startswith("<")


def test_gateway_user_journey(
    lens_server: LensServer,
    upstream: LoopbackUpstream,
) -> None:
    first_pid = lens_server.pid
    with httpx.Client(
        base_url=lens_server.base_url, trust_env=False, timeout=10.0
    ) as client:
        _assert_console_assets(client)
        admin_headers = _admin_login(client, lens_server.admin_password)

        site_response = client.post(
            "/api/admin/sites",
            headers=admin_headers,
            json={
                "name": "E2E Upstream Site",
                "tags": ["e2e"],
                "base_urls": [{"id": "base-e2e", "url": upstream.base_url}],
                "credentials": [
                    {
                        "id": "cred-e2e",
                        "name": "e2e-key",
                        "api_key": upstream.expected_api_key,
                        "base_url_ids": ["base-e2e"],
                    }
                ],
                "protocols": [
                    {
                        "id": "pc-e2e",
                        "base_url_id": "base-e2e",
                        "models": [
                            {
                                "credential_id": "cred-e2e",
                                "model_name": UPSTREAM_MODEL,
                                "enabled": True,
                                "protocol": "openai_chat",
                            }
                        ],
                    }
                ],
            },
        )
        assert site_response.status_code == 201, site_response.text
        site_id = str(site_response.json()["id"])

        groups_response = client.get("/api/admin/model-groups", headers=admin_headers)
        assert groups_response.status_code == 200, groups_response.text
        auto_groups = groups_response.json()
        auto_group = next(
            group for group in auto_groups if group["name"] == UPSTREAM_MODEL
        )
        auto_items = auto_group["items"]
        assert len(auto_items) == 1
        auto_member = auto_items[0]

        alias_response = client.post(
            "/api/admin/model-groups",
            headers=admin_headers,
            json={
                "name": ALIAS_GROUP_NAME,
                "strategy": "round_robin",
                "route_group_id": "",
                "headers": [],
                "param_override": [],
                "items": [
                    {
                        "channel_id": auto_member["channel_id"],
                        "credential_id": auto_member["credential_id"],
                        "model_name": auto_member["model_name"],
                        "enabled": True,
                    }
                ],
            },
        )
        assert alias_response.status_code == 201, alias_response.text
        alias_group_id = str(alias_response.json()["id"])

        active_key_response = client.post(
            "/api/admin/gateway-api-keys",
            headers=admin_headers,
            json={
                "remark": "e2e-active",
                "enabled": True,
                "allowed_models": [ALIAS_GROUP_NAME],
                "max_cost_usd": 0,
                "expires_at": None,
            },
        )
        assert active_key_response.status_code == 200, active_key_response.text
        active_key = active_key_response.json()
        active_key_id = str(active_key["id"])
        active_headers = {"Authorization": f"Bearer {active_key['api_key']}"}

        disabled_key_response = client.post(
            "/api/admin/gateway-api-keys",
            headers=admin_headers,
            json={
                "remark": "e2e-disabled",
                "enabled": False,
                "allowed_models": [ALIAS_GROUP_NAME],
                "max_cost_usd": 0,
                "expires_at": None,
            },
        )
        assert disabled_key_response.status_code == 200, disabled_key_response.text
        disabled_headers = {
            "Authorization": f"Bearer {disabled_key_response.json()['api_key']}"
        }

        models_response = client.get("/v1/models", headers=active_headers)
        assert models_response.status_code == 200, models_response.text
        assert [item["id"] for item in models_response.json()["data"]] == [
            ALIAS_GROUP_NAME
        ]

        blocked_response = client.post(
            "/v1/chat/completions",
            headers=disabled_headers,
            json={
                "model": ALIAS_GROUP_NAME,
                "messages": [{"role": "user", "content": "should-not-pass"}],
            },
        )
        assert blocked_response.status_code == 401
        assert upstream.calls() == []

        first_message = "journey-before-restart"
        chat_response = client.post(
            "/v1/chat/completions",
            headers=active_headers,
            json={
                "model": ALIAS_GROUP_NAME,
                "messages": [{"role": "user", "content": first_message}],
            },
        )
        assert chat_response.status_code == 200, chat_response.text
        chat_body = chat_response.json()
        assert chat_body["choices"][0]["message"]["content"] == f"echo:{first_message}"
        assert chat_body["usage"] == {
            "prompt_tokens": 11,
            "completion_tokens": 7,
            "total_tokens": 18,
        }

        first_calls = upstream.calls()
        assert len(first_calls) == 1
        assert first_calls[0].path == "/v1/chat/completions"
        assert first_calls[0].authorization_matched is True
        assert first_calls[0].model == UPSTREAM_MODEL
        assert first_calls[0].user_message == first_message

        first_log_id = _wait_for_request_log_id(
            client,
            admin_headers,
            excluded_ids=set(),
            gateway_key_id=active_key_id,
            requested_group_name=ALIAS_GROUP_NAME,
        )
        first_log_response = client.get(
            f"/api/admin/request-logs/{first_log_id}", headers=admin_headers
        )
        assert first_log_response.status_code == 200, first_log_response.text
        first_log = first_log_response.json()
        assert first_log["success"] is True
        assert first_log["lifecycle_status"] == "succeeded"
        assert str(first_log["gateway_key_id"]) == active_key_id
        assert first_log["requested_group_name"] == ALIAS_GROUP_NAME
        assert first_log["upstream_model_name"] == UPSTREAM_MODEL
        assert first_log["input_tokens"] == 11
        assert first_log["output_tokens"] == 7
        assert first_log["total_tokens"] == 18

        export_response = client.get(
            "/api/admin/backups/export",
            params={
                "include_logs": "true",
                "include_gateway_api_keys": "true",
            },
            headers=admin_headers,
        )
        assert export_response.status_code == 200, (
            f"backup export failed with status {export_response.status_code}"
        )
        backup = export_response.json()
        assert site_id in {str(item["id"]) for item in backup["sites"]}
        exported_group_ids = {str(item["id"]) for item in backup["groups"]}
        assert str(auto_group["id"]) in exported_group_ids
        assert alias_group_id in exported_group_ids
        assert active_key_id in {str(item["id"]) for item in backup["gateway_api_keys"]}
        assert any(
            str(entry.get("gateway_key_id", "")) == active_key_id
            and entry.get("requested_group_name") == ALIAS_GROUP_NAME
            and entry.get("upstream_model_name") == UPSTREAM_MODEL
            and entry.get("success") is True
            and entry.get("input_tokens") == 11
            and entry.get("output_tokens") == 7
            and entry.get("total_tokens") == 18
            for entry in backup["request_logs"]
        )

    second_pid = lens_server.restart()
    assert second_pid != first_pid

    with httpx.Client(
        base_url=lens_server.base_url, trust_env=False, timeout=10.0
    ) as restarted_client:
        restarted_admin_headers = _admin_login(
            restarted_client, lens_server.admin_password
        )
        persisted_log_response = restarted_client.get(
            f"/api/admin/request-logs/{first_log_id}",
            headers=restarted_admin_headers,
        )
        assert persisted_log_response.status_code == 200, persisted_log_response.text
        assert persisted_log_response.json()["id"] == first_log_id

        persisted_sites = restarted_client.get(
            "/api/admin/sites", headers=restarted_admin_headers
        )
        assert persisted_sites.status_code == 200, persisted_sites.text
        assert site_id in {str(item["id"]) for item in persisted_sites.json()}

        persisted_groups = restarted_client.get(
            "/api/admin/model-groups", headers=restarted_admin_headers
        )
        assert persisted_groups.status_code == 200, persisted_groups.text
        assert alias_group_id in {str(item["id"]) for item in persisted_groups.json()}

        existing_logs_response = restarted_client.get(
            "/api/admin/request-logs/page", headers=restarted_admin_headers
        )
        assert existing_logs_response.status_code == 200, existing_logs_response.text
        existing_log_ids = {
            int(item["id"]) for item in existing_logs_response.json()["items"]
        }
        existing_log_ids.add(first_log_id)

        second_message = "journey-after-restart"
        second_chat_response = restarted_client.post(
            "/v1/chat/completions",
            headers=active_headers,
            json={
                "model": ALIAS_GROUP_NAME,
                "messages": [{"role": "user", "content": second_message}],
            },
        )
        assert second_chat_response.status_code == 200, second_chat_response.text
        assert (
            second_chat_response.json()["choices"][0]["message"]["content"]
            == f"echo:{second_message}"
        )

        all_calls = upstream.calls()
        assert len(all_calls) == 2
        assert all_calls[1].path == "/v1/chat/completions"
        assert all_calls[1].authorization_matched is True
        assert all_calls[1].model == UPSTREAM_MODEL
        assert all_calls[1].user_message == second_message

        second_log_id = _wait_for_request_log_id(
            restarted_client,
            restarted_admin_headers,
            excluded_ids=existing_log_ids,
            gateway_key_id=active_key_id,
            requested_group_name=ALIAS_GROUP_NAME,
        )
        assert second_log_id != first_log_id
        second_log_response = restarted_client.get(
            f"/api/admin/request-logs/{second_log_id}",
            headers=restarted_admin_headers,
        )
        assert second_log_response.status_code == 200, second_log_response.text
        second_log = second_log_response.json()
        assert second_log["success"] is True
        assert second_log["lifecycle_status"] == "succeeded"
        assert str(second_log["gateway_key_id"]) == active_key_id
        assert second_log["requested_group_name"] == ALIAS_GROUP_NAME
        assert second_log["upstream_model_name"] == UPSTREAM_MODEL
        assert second_log["input_tokens"] == 11
        assert second_log["output_tokens"] == 7
        assert second_log["total_tokens"] == 18
