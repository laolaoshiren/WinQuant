"""FastAPI application factory, auth middleware, WebSocket endpoint, static SPA serving, and CLI."""

from __future__ import annotations

import argparse
import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import orjson
import uvicorn
from fastapi import FastAPI, Request, WebSocket, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from nt_studio.api.db import now_timestamps
from nt_studio.api.routes import build_api_router
from nt_studio.api.state import StudioAppState
from nt_studio.api.ws import encode_ws_frame
from nt_studio.compat import nautilus as nt_compat
from nt_studio.config.settings import StudioSettings, get_settings

logger = logging.getLogger("nt_studio.api.app")

_PUBLIC_PATHS = frozenset({"/health", "/api/v1/health"})


class ORJSONResponse(JSONResponse):
    """High-speed orjson-backed JSON response without FastAPI deprecation warnings."""

    def render(self, content: Any) -> bytes:
        if isinstance(content, dict):
            return encode_ws_frame(content)
        return orjson.dumps(content, default=str)


def _resolve_frontend_dist() -> Path:
    # <project_root>/backend/src/nt_studio/api/app.py -> <project_root>/frontend/dist
    resolved = Path(__file__).resolve()
    for parent in resolved.parents:
        if (parent / "backend").is_dir() and (parent / "frontend").is_dir():
            return parent / "frontend" / "dist"
    return Path.cwd() / "frontend" / "dist"


def _is_auth_required(settings: StudioSettings) -> bool:
    return bool(settings.api_token) or settings.mode == "production"


def _verify_token(expected: str | None, supplied: str | None) -> bool:
    if not expected or not supplied:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))


class _BearerAuthMiddleware(BaseHTTPMiddleware):
    """Enforces Bearer token auth on `/api/*` when `api_token` is set or `mode == production`."""

    def __init__(self, app: Any, settings: StudioSettings) -> None:
        super().__init__(app)
        self._settings = settings

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        if request.method == "OPTIONS":
            return await call_next(request)

        path = request.url.path
        if not path.startswith("/api/") or path in _PUBLIC_PATHS:
            return await call_next(request)

        if not _is_auth_required(self._settings):
            return await call_next(request)

        if not self._settings.api_token:
            return ORJSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "detail": (
                        "Production mode requires STUDIO_API_TOKEN to be configured "
                        "before accepting API requests."
                    )
                },
            )

        auth_header = request.headers.get("Authorization", "")
        token: str | None = None
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
        elif request.query_params.get("token"):
            token = request.query_params.get("token")

        if not _verify_token(self._settings.api_token, token):
            return ORJSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Invalid or missing bearer token"},
                headers={"WWW-Authenticate": "Bearer"},
            )

        return await call_next(request)


def create_app(
    *,
    settings: StudioSettings | None = None,
    database_url: str | None = None,
    auto_start_engine: bool = False,
    frontend_dist: Path | None = None,
) -> FastAPI:
    """Create the configured Nautilus Quant Studio FastAPI application."""
    cfg = settings or get_settings()
    studio_state = StudioAppState(
        settings=cfg,
        database_url=database_url,
        auto_start_engine=auto_start_engine,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await studio_state.startup()
        try:
            yield
        finally:
            await studio_state.shutdown()

    app = FastAPI(
        title="Nautilus Quant Studio Control Plane",
        version="0.1.0",
        default_response_class=ORJSONResponse,
        lifespan=lifespan,
    )
    app.state.studio = studio_state

    # CORS for Vite dev server & local preview
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:28472",
            "http://127.0.0.1:28472",
            "http://localhost:28473",
            "http://127.0.0.1:28473",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(_BearerAuthMiddleware, settings=cfg)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, Any]:
        ts_ns, ts_iso = now_timestamps()
        return {
            "status": "ok",
            "mode": cfg.mode,
            "nautilus_version": nt_compat.NAUTILUS_VERSION,
            "ws_clients": studio_state.ws_hub.client_count,
            "ts_ns": str(ts_ns),
            "ts_iso": ts_iso,
        }

    # REST API under /api/v1
    app.include_router(build_api_router())

    # 100ms Coalesced Delta WebSocket Hub
    @app.websocket("/ws/telemetry")
    async def ws_telemetry(websocket: WebSocket) -> None:
        if _is_auth_required(cfg):
            token = websocket.query_params.get("token")
            if not token:
                auth_hdr = websocket.headers.get("authorization", "")
                if auth_hdr.startswith("Bearer "):
                    token = auth_hdr[7:].strip()
            if not _verify_token(cfg.api_token, token):
                await websocket.close(code=4401, reason="Unauthorized")
                return

        await studio_state.ws_hub.handle_connection(websocket)

    # Serve built Vite frontend automatically when `studio/frontend/dist` exists
    dist_dir = frontend_dist if frontend_dist is not None else _resolve_frontend_dist()
    if dist_dir.is_dir() and (dist_dir / "index.html").is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

        index_html = dist_dir / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> Any:
            if full_path.startswith("api/") or full_path.startswith("ws/"):
                return ORJSONResponse(
                    status_code=status.HTTP_404_NOT_FOUND,
                    content={"detail": "Not found"},
                )
            candidate = (dist_dir / full_path).resolve()
            if full_path and candidate.is_file() and dist_dir.resolve() in candidate.parents:
                return FileResponse(str(candidate))
            return FileResponse(str(index_html))

    return app


def _parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="nt-api",
        description="Nautilus Quant Studio FastAPI + WebSocket Control Plane",
    )
    parser.add_argument("--host", default=None, help="Bind host (defaults to STUDIO_API_HOST)")
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Bind port (defaults to STUDIO_API_PORT)",
    )
    parser.add_argument("--reload", action="store_true", help="Enable Uvicorn auto-reload")
    parser.add_argument(
        "--auto-start-engine",
        action="store_true",
        help="Automatically start local trading engine on API startup",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _parse_cli_args(argv)
    settings = get_settings()
    host = args.host or settings.api_host
    port = args.port or settings.api_port

    if args.reload:
        uvicorn.run(
            "nt_studio.api.app:create_app",
            factory=True,
            host=host,
            port=port,
            reload=True,
            log_level="info",
        )
        return 0

    app = create_app(settings=settings, auto_start_engine=args.auto_start_engine)
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
