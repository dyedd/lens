from html import escape
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.responses import FileResponse, HTMLResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

_IMMUTABLE_ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"


def _default_frontend_dir() -> Path:
    for directory in (Path.cwd(), *Path.cwd().parents):
        candidate = directory / "front" / "dist"
        if candidate.is_dir():
            return candidate
    return Path.cwd() / "front" / "dist"


FRONTEND_DIR = _default_frontend_dir()


class _ImmutableStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = _IMMUTABLE_ASSET_CACHE_CONTROL
        if isinstance(response, FileResponse) and Path(path).suffix.lower() in (
            ".js",
            ".mjs",
        ):
            # Windows file associations can map JavaScript modules to text/plain.
            response.headers["Content-Type"] = "text/javascript"
        return response


def register(app: FastAPI, static_dir_value: str = "") -> None:
    static_dir_value = static_dir_value.strip()
    static_dir = Path(static_dir_value) if static_dir_value else FRONTEND_DIR
    if static_dir_value and not static_dir.is_dir():
        raise RuntimeError(f"UI static directory does not exist: {static_dir}")

    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount(
            "/assets",
            _ImmutableStaticFiles(directory=assets_dir),
            name="frontend-assets",
        )
    if static_dir.is_dir():
        app.frontend("/", directory=static_dir, check_dir=False)

    index_file = static_dir / "index.html"
    if index_file.is_file():
        index_html = index_file.read_text(encoding="utf-8")

        async def serve_login(request: Request) -> HTMLResponse:
            canonical_url = escape(str(request.url.replace(query="", fragment="")))
            return HTMLResponse(
                index_html.replace(
                    '<link rel="canonical" />',
                    f'<link rel="canonical" href="{canonical_url}" />',
                    1,
                ),
                headers={"Cache-Control": "no-cache"},
            )

        app.add_api_route(
            "/login", serve_login, methods=["GET", "HEAD"], include_in_schema=False
        )
