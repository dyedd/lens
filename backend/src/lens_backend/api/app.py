from fastapi import FastAPI
from starlette.middleware.gzip import GZipMiddleware

from lens_backend.api.route_table import include_routes
from lens_backend.service.app_state import AppState, lifespan
from lens_backend.service.http_handlers import (
    dynamic_cors_middleware,
    register_exception_handlers,
)


def create_app(ui_static_dir: str = "", *, state: AppState | None = None) -> FastAPI:
    app = FastAPI(title="Lens", lifespan=lifespan)
    app.state.app_state = state or AppState()

    app.middleware("http")(dynamic_cors_middleware)
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
    register_exception_handlers(app)
    include_routes(app, ui_static_dir=ui_static_dir)
    return app
