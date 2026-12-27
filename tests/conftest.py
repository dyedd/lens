from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from typing import TextIO

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONT_DIST_DIR = REPO_ROOT / "front" / "dist"
READY_TIMEOUT_SECONDS = 25.0
MIGRATE_TIMEOUT_SECONDS = 60.0
STOP_TIMEOUT_SECONDS = 8.0
KILL_TIMEOUT_SECONDS = 5.0
LOG_TAIL_LINES = 40
REDACTED_BEARER_RE = re.compile(r"(?i)\bBearer\s+[^\s\"',}]+")
REDACTED_KEY_VALUE_RE = re.compile(
    r'(?i)(["\']?[A-Z0-9_.-]*(?:authorization|api[_-]?key|password|secret|access[_-]?token)[A-Z0-9_.-]*["\']?\s*[:=]\s*)("[^"]*"|\'[^\']*\'|[^\s,}]+)'
)
PROXY_ENV_KEYS = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    }
)


@dataclass(frozen=True, slots=True)
class UpstreamCall:
    path: str
    model: str
    user_message: str
    authorization_matched: bool


class LoopbackUpstream:
    def __init__(self, expected_api_key: str) -> None:
        self.expected_api_key = expected_api_key
        self._lock = Lock()
        self._calls: list[UpstreamCall] = []
        self._server = self._create_server()
        self._thread = Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}/v1"

    def calls(self) -> list[UpstreamCall]:
        with self._lock:
            return list(self._calls)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._thread.join(timeout=STOP_TIMEOUT_SECONDS)
        self._server.server_close()

    def _record_call(self, call: UpstreamCall) -> None:
        with self._lock:
            self._calls.append(call)

    def _create_server(self) -> ThreadingHTTPServer:
        upstream = self
        expected_header = f"Bearer {self.expected_api_key}"

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length)
                payload = json.loads(raw_body.decode("utf-8"))
                model = str(payload.get("model", ""))
                messages = payload.get("messages", [])
                user_message = ""
                if isinstance(messages, list) and messages:
                    first = messages[-1]
                    if isinstance(first, dict):
                        user_message = str(first.get("content", ""))
                auth_matched = secrets.compare_digest(
                    self.headers.get("Authorization", ""),
                    expected_header,
                )
                upstream._record_call(
                    UpstreamCall(
                        path=self.path,
                        model=model,
                        user_message=user_message,
                        authorization_matched=auth_matched,
                    )
                )
                if not auth_matched:
                    body = json.dumps({"error": {"message": "unauthorized"}}).encode(
                        "utf-8"
                    )
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                response_payload = {
                    "id": f"chatcmpl-e2e-{len(upstream.calls())}",
                    "object": "chat.completion",
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": f"echo:{user_message}",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 11,
                        "completion_tokens": 7,
                        "total_tokens": 18,
                    },
                }
                body = json.dumps(response_payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        address: tuple[str, int] = sock.getsockname()
        return address[1]


def _sanitized_log_tail(log_path: Path) -> str:
    if not log_path.is_file():
        return "<no server log>"
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    tail = "\n".join(lines[-LOG_TAIL_LINES:])
    tail = REDACTED_BEARER_RE.sub("Bearer <redacted>", tail)
    return REDACTED_KEY_VALUE_RE.sub(r"\1<redacted>", tail)


def _isolated_env(
    data_dir: Path, database_url: str, auth_secret_key: str
) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("LENS_") and key not in PROXY_ENV_KEYS
    }
    env["LENS_DATA_DIR"] = str(data_dir)
    env["LENS_DATABASE_URL"] = database_url
    env["LENS_AUTH_SECRET_KEY"] = auth_secret_key
    env["PYTHONUNBUFFERED"] = "1"
    return env


class LensServer:
    def __init__(self, work_dir: Path, ui_static_dir: Path) -> None:
        self.work_dir = work_dir
        self.data_dir = work_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "lens-e2e.db"
        self.database_url = f"sqlite+aiosqlite:///{self.db_path.resolve().as_posix()}"
        self.auth_secret_key = secrets.token_urlsafe(32)
        self.ui_static_dir = ui_static_dir.resolve()
        self.log_path = work_dir / "lens-server.log"
        self.migrate_log_path = work_dir / "lens-migrate.log"
        self.admin_password = ""
        self.port = 0
        self.base_url = ""
        self.pid = 0
        self.forced_kill_count = 0
        self._env = _isolated_env(
            self.data_dir, self.database_url, self.auth_secret_key
        )
        self._process: subprocess.Popen[bytes] | None = None
        self._log_file: TextIO | None = None

    def migrate(self) -> str:
        with self.migrate_log_path.open("w", encoding="utf-8") as log_file:
            completed = subprocess.run(
                [sys.executable, "-m", "lens_backend.cli", "migrate"],
                cwd=self.work_dir,
                env=self._env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                timeout=MIGRATE_TIMEOUT_SECONDS,
                check=False,
            )
        if completed.returncode != 0:
            raise RuntimeError(
                f"lens migrate failed with exit code {completed.returncode}:\n"
                f"{_sanitized_log_tail(self.migrate_log_path)}"
            )
        password_file = self.data_dir / "admin-password"
        if not password_file.is_file():
            raise RuntimeError("lens migrate did not create admin-password file")
        self.admin_password = password_file.read_text(encoding="utf-8").strip()
        if not self.admin_password:
            raise RuntimeError("admin-password file is empty")
        return self.admin_password

    def start(self) -> int:
        if not (self.ui_static_dir / "index.html").is_file():
            raise RuntimeError(
                f"Built console assets missing at {self.ui_static_dir}; run pnpm --dir front build first"
            )
        if self._process is not None and self._process.poll() is None:
            raise RuntimeError("Lens server process is already running")
        self.port = _find_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._log_file = self.log_path.open("a", encoding="utf-8")
        try:
            self._process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "lens_backend.cli",
                    "serve",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(self.port),
                    "--ui-static-dir",
                    str(self.ui_static_dir),
                ],
                cwd=self.work_dir,
                env=self._env,
                stdout=self._log_file,
                stderr=subprocess.STDOUT,
            )
            self.pid = self._process.pid
            self._wait_until_ready()
        except Exception:
            self.stop()
            raise
        return self.pid

    def restart(self) -> int:
        self.stop()
        return self.start()

    def stop(self) -> None:
        process = self._process
        self._process = None
        try:
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=STOP_TIMEOUT_SECONDS)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        self.forced_kill_count += 1
                        process.wait(timeout=KILL_TIMEOUT_SECONDS)
                else:
                    process.wait(timeout=KILL_TIMEOUT_SECONDS)
        finally:
            if self._log_file is not None:
                self._log_file.close()
                self._log_file = None

    def _wait_until_ready(self) -> None:
        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        last_error = ""
        with httpx.Client(trust_env=False, timeout=2.0) as client:
            while time.monotonic() < deadline:
                if self._process is not None:
                    exit_code = self._process.poll()
                    if exit_code is not None:
                        raise RuntimeError(
                            f"Lens server exited early with code {exit_code}:\n"
                            f"{_sanitized_log_tail(self.log_path)}"
                        )
                try:
                    response = client.get(f"{self.base_url}/api/public/branding")
                    if response.status_code == 200 and isinstance(
                        response.json(), dict
                    ):
                        return
                    last_error = f"HTTP {response.status_code}"
                except (httpx.HTTPError, ValueError) as exc:
                    last_error = str(exc)
                time.sleep(0.15)
        raise RuntimeError(
            f"Lens server did not become ready within {READY_TIMEOUT_SECONDS}s "
            f"({last_error}):\n{_sanitized_log_tail(self.log_path)}"
        )


@pytest.fixture
def upstream() -> Iterator[LoopbackUpstream]:
    server = LoopbackUpstream(expected_api_key=f"sk-up-{secrets.token_urlsafe(16)}")
    server.start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def lens_server(tmp_path: Path) -> Iterator[LensServer]:
    server = LensServer(work_dir=tmp_path, ui_static_dir=FRONT_DIST_DIR)
    try:
        server.migrate()
        server.start()
        yield server
    finally:
        server.stop()
