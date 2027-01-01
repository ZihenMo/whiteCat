"""FastAPI application entry point and CLI runner."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes_library import router as library_router
from app.api.routes_moments import router as moments_router
from app.api.routes_playback import router as playback_router
from app.api.routes_reminders import router as reminders_router
from app.api.routes_settings import router as settings_router
from app.api.routes_sfx import router as sfx_router
from app.api.ws_audio import router as ws_router
from app.audio.player import AudioSink
from app.config import AppConfig, load_config
from app.runtime import AppRuntime, detect_lan_ip

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("baimao")


def _configure_file_logging(cfg: AppConfig) -> None:
    """Mirror backend logs into data/logs/baimao.log for post-hoc QA of dialogue improvements."""
    try:
        log_dir = cfg.data_path / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = (log_dir / "baimao.log").resolve()
        root = logging.getLogger()
        for handler in root.handlers:
            base = getattr(handler, "baseFilename", "")
            if isinstance(handler, RotatingFileHandler) and base and Path(base).resolve() == log_file:
                return
        handler = RotatingFileHandler(
            log_file,
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root.addHandler(handler)
    except Exception as exc:
        logger.warning("Failed to configure file logging: %s", exc)


def create_app(
    config: AppConfig | None = None,
    *,
    audio_sink: AudioSink | None = None,
    runtime_overrides: dict[str, Any] | None = None,
) -> FastAPI:
    cfg = config or load_config()
    overrides = runtime_overrides or {}
    runtime = AppRuntime(cfg, audio_sink=audio_sink, **overrides)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _configure_file_logging(runtime.config)
        await runtime.startup()
        lan_ip = detect_lan_ip()
        logger.info("BaiMao ready! LAN URL: http://%s:%d", lan_ip, cfg.server.port)
        try:
            yield
        finally:
            await runtime.shutdown()

    app = FastAPI(title="白猫儿童 AI 语音伴侣", version="1.0.0", lifespan=lifespan)
    app.state.runtime = runtime

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(playback_router)
    app.include_router(library_router)
    app.include_router(moments_router)
    app.include_router(settings_router)
    app.include_router(sfx_router)
    app.include_router(reminders_router)
    app.include_router(ws_router)

    web_dir = Path(__file__).resolve().parent / "web"
    asset_ver = str(int(__import__("time").time()))

    @app.middleware("http")
    async def no_cache_web_assets(request: Request, call_next):
        response = await call_next(request)
        p = request.url.path
        if p == "/" or p.startswith("/static/") or p == "/manifest.json":
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @app.get("/manifest.json")
        async def manifest() -> FileResponse:
            return FileResponse(str(web_dir / "manifest.json"), media_type="application/manifest+json")

        @app.get("/")
        async def index() -> HTMLResponse:
            html = (web_dir / "index.html").read_text(encoding="utf-8")
            # Inject fresh boot asset version so iOS Home Screen Web Apps never get stuck on stale JS/CSS
            html = html.replace("/static/styles/main.css", f"/static/styles/main.css?v={asset_ver}")
            html = html.replace("/static/js/app.js", f"/static/js/app.js?v={asset_ver}")
            return HTMLResponse(html)

    return app


app = create_app()


def main() -> None:
    import argparse
    import asyncio
    import socket

    import uvicorn

    parser = argparse.ArgumentParser(description="Run BaiMao Companion Server")
    parser.add_argument("--https", action="store_true", help="Serve HTTPS only (disable HTTP port)")
    parser.add_argument("--http-only", action="store_true", help="Serve HTTP only even if certs exist")
    parser.add_argument("--port", type=int, default=None, help="Override HTTP port")
    parser.add_argument("--https-port", type=int, default=None, help="Override HTTPS port")
    args = parser.parse_args()

    cfg = load_config()
    http_port = args.port or cfg.server.port
    https_port = args.https_port or cfg.server.https_port
    cert = cfg.resolve_path(cfg.server.ssl_certfile or "certs/lan.crt")
    key = cfg.resolve_path(cfg.server.ssl_keyfile or "certs/lan.key")
    has_certs = cert.exists() and key.exists()
    lan_ip = detect_lan_ip()
    host_local = f"{socket.gethostname().removesuffix('.local').lower()}.local"

    if args.https:
        if not has_certs:
            raise SystemExit(f"SSL cert/key not found ({cert}); run scripts/setup_lan_https.py first")
        logger.info(
            "Starting HTTPS server on https://%s:%d and https://%s:%d",
            host_local,
            https_port,
            lan_ip,
            https_port,
        )
        uvicorn.run(
            "app.main:app",
            host=cfg.server.host,
            port=https_port,
            ssl_certfile=str(cert),
            ssl_keyfile=str(key),
        )
        return

    # Dual-stack HTTP (:8686) + HTTPS (:8443) when certs exist so Root CA download & Safari HTTPS mic both work
    if has_certs and not args.http_only:
        async def _serve_dual() -> None:
            http_srv = uvicorn.Server(
                uvicorn.Config(app, host=cfg.server.host, port=http_port, lifespan="on")
            )
            https_srv = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host=cfg.server.host,
                    port=https_port,
                    ssl_certfile=str(cert),
                    ssl_keyfile=str(key),
                    lifespan="off",
                )
            )
            logger.info("Dual HTTP  : http://%s:%d  |  http://%s:%d", host_local, http_port, lan_ip, http_port)
            logger.info("Dual HTTPS : https://%s:%d |  https://%s:%d", host_local, https_port, lan_ip, https_port)
            await asyncio.gather(http_srv.serve(), https_srv.serve())

        asyncio.run(_serve_dual())
        return

    uvicorn.run(
        "app.main:app",
        host=cfg.server.host,
        port=http_port,
        reload=False,
    )


if __name__ == "__main__":
    main()
