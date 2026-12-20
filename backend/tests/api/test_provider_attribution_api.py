from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from conftest import gateway_headers
from fastapi.testclient import TestClient
from test_model_attribution_api import create_members


@pytest.mark.parametrize("stream", [False, True])
def test_provider_after_failover(
    client: TestClient,
    admin_headers: dict[str, str],
    create_site: Callable[..., None],
    create_model_group: Callable[..., None],
    create_gateway_key: Callable[..., dict[str, str]],
    stream: bool,
) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["content-length"]))
            failed = b"first" in body
            self.send_response(503 if failed else 200)
            self.send_header(
                "Content-Type",
                "text/event-stream" if stream and not failed else "application/json",
            )
            self.send_header("X-LiteLLM-Provider", "vLLM")
            self.end_headers()
            if failed:
                self.wfile.write(b'{"error":{"message":"unavailable"}}')
            elif stream:
                self.wfile.write(
                    b'data: {"provider":"AWS Bedrock","choices":[{"index":0,"delta":{"content":"OK"}}]}\n\n'
                    b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
                )
            else:
                self.wfile.write(
                    b'{"provider":"AWS Bedrock","choices":[{"message":{"role":"assistant","content":"OK"}}]}'
                )

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            create_model_group(
                name="public",
                items=create_members(url, ("first", "second"), create_site),
            )
            response = client.post(
                "/v1/chat/completions",
                headers=gateway_headers(create_gateway_key()),
                json={
                    "model": "public",
                    "stream": stream,
                    "provider": {"order": ["other"]},
                    "messages": [{"role": "user", "content": "hello"}],
                },
            )
            assert response.is_success
        finally:
            server.shutdown()
            thread.join()

    item = client.get("/api/admin/request-logs/page", headers=admin_headers).json()[
        "items"
    ][0]
    detail = client.get(
        f"/api/admin/request-logs/{item['id']}", headers=admin_headers
    ).json()
    assert item["upstream_provider"] == detail["upstream_provider"] == "AWS Bedrock"
    assert item["credential_id"] == "cred-second"
    assert detail["success"]
    assert [attempt["upstream_provider"] for attempt in detail["attempts"]] == [
        "vLLM",
        "AWS Bedrock",
    ]
