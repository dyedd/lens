from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lens_backend.api import create_app, ui_static
from lens_backend.service.app_state import AppState
from starlette import responses


@pytest.fixture
def client(app_state: AppState, tmp_path: Path) -> Iterator[TestClient]:
    static_dir = tmp_path / "ui"
    for relative_path, content in {
        "index.html": "<h1>Lens home</h1>",
        "reports/index.html": "<h1>Lens reports</h1>",
        "readme.txt": "Lens static resource",
        "_next/static/chunks/app.js": "console.log('Lens');",
        "api/private/index.html": "<h1>Reserved path must stay hidden</h1>",
    }.items():
        file_path = static_dir / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")
    (tmp_path / "outside.txt").write_text("Outside the UI root", encoding="utf-8")

    with TestClient(
        create_app(ui_static_dir=str(static_dir), state=app_state),
        raise_server_exceptions=False,
    ) as test_client:
        yield test_client


def test_custom_ui_serves_pages_and_cached_assets_within_its_root(
    client: TestClient,
) -> None:
    for path, content in (
        ("/", "<h1>Lens home</h1>"),
        ("/reports", "<h1>Lens reports</h1>"),
        ("/readme.txt", "Lens static resource"),
    ):
        response = client.get(path)
        assert response.status_code == 200, response.text
        assert response.text == content

    asset = client.get("/_next/static/chunks/app.js")
    assert asset.status_code == 200, asset.text
    assert asset.text == "console.log('Lens');"
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"

    cached_asset = client.get(
        "/_next/static/chunks/app.js", headers={"If-None-Match": asset.headers["etag"]}
    )
    assert cached_asset.status_code == 304
    assert cached_asset.headers["cache-control"] == asset.headers["cache-control"]

    for path in ("/api/private", "/%2e%2e%2foutside.txt", "/%2e%2e%5coutside.txt"):
        response = client.get(path)
        assert response.status_code == 404, response.text


def test_bundled_login_has_an_absolute_canonical_in_its_initial_html(
    app_state: AppState, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "index.html").write_text('<link rel="canonical" />', encoding="utf-8")
    monkeypatch.setattr(ui_static, "FRONTEND_DIR", tmp_path)

    with TestClient(
        create_app(state=app_state), base_url="https://lens.test"
    ) as client:
        response = client.get("/login?utm_source=test")
        alternate_origin = client.get("http://local.test:18080/login")
        head = client.head("/login")

    assert response.status_code == 200
    assert response.text == '<link rel="canonical" href="https://lens.test/login" />'
    assert response.headers["cache-control"] == "no-cache"
    assert alternate_origin.status_code == 200
    assert alternate_origin.text == (
        '<link rel="canonical" href="http://local.test:18080/login" />'
    )
    assert head.status_code == 200
    assert head.headers["content-type"] == response.headers["content-type"]
    assert head.content == b""


def test_vite_module_uses_javascript_content_type_when_system_reports_plain_text(
    app_state: AppState, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    (assets_dir / "index.js").write_text("export {};", encoding="utf-8")
    monkeypatch.setattr(ui_static, "FRONTEND_DIR", tmp_path)
    monkeypatch.setattr(responses, "guess_type", lambda _path: ("text/plain", None))

    with TestClient(create_app(state=app_state)) as client:
        asset = client.get("/assets/index.js")

    assert asset.status_code == 200, asset.text
    assert asset.headers["content-type"] == "text/javascript"
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_custom_vite_ui_static_dir_serves_spa_routes_and_js_mime(
    app_state: AppState, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    static_dir = tmp_path / "vite-ui"
    assets_dir = static_dir / "assets"
    assets_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text(
        '<link rel="canonical" /><div id="root"></div>', encoding="utf-8"
    )
    (assets_dir / "app.js").write_text("export default 1;", encoding="utf-8")
    monkeypatch.setattr(responses, "guess_type", lambda _path: ("text/plain", None))

    with TestClient(
        create_app(ui_static_dir=str(static_dir), state=app_state),
        base_url="https://lens.test",
    ) as client:
        login = client.get("/login")
        spa_route = client.get("/channels")
        asset = client.get("/assets/app.js")

    assert login.status_code == 200
    assert '<link rel="canonical" href="https://lens.test/login" />' in login.text
    assert spa_route.status_code == 200
    assert '<div id="root"></div>' in spa_route.text
    assert asset.status_code == 200
    assert asset.headers["content-type"] == "text/javascript"
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_custom_next_bundle_direct_js_uses_javascript_content_type(
    app_state: AppState, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    static_dir = tmp_path / "next-ui"
    (static_dir / "_next" / "static").mkdir(parents=True)
    (static_dir / "index.html").write_text("<h1>Home</h1>", encoding="utf-8")
    (static_dir / "worker.mjs").write_text("export {};", encoding="utf-8")
    monkeypatch.setattr(responses, "guess_type", lambda _path: ("text/plain", None))

    with TestClient(
        create_app(ui_static_dir=str(static_dir), state=app_state),
    ) as client:
        worker = client.get("/worker.mjs")

    assert worker.status_code == 200
    assert worker.headers["content-type"].split(";")[0] == "text/javascript"
