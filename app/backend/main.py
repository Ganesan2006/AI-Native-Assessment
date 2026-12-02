"""FastAPI application entrypoint wiring modular routers, Logfire, Qdrant, and Atomic UI."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.backend.core.config import Settings, load_settings
from app.backend.core.database import (
    check_database_ready,
    close_engine,
    get_session,
    init_engine,
)
from app.backend.core.observability import configure_logfire, instrument_app, suppress_telemetry
from app.backend.modules.approvals.router import build_approvals_router
from app.backend.modules.auth.models import AuthToken
from app.backend.modules.auth.router import build_auth_router
from app.backend.modules.auth.service import AuthService
from app.backend.modules.payments.router import build_payments_router
from app.backend.modules.policies.models import PolicyDocument
from app.backend.modules.policies.rag_qdrant import QdrantMultiTenantRAG
from app.backend.modules.policies.router import build_policies_router
from app.backend.modules.policies.service import PolicyService
from app.backend.modules.runs.router import build_runs_router

_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

_UI_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


class _HealthzAccessFilter(logging.Filter):
    """Filter out noisy /healthz probes from uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "/healthz" not in record.getMessage()


def create_app(
    settings: Settings | None = None,
    *,
    rag_store: QdrantMultiTenantRAG | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    configure_logfire(cfg, service_name="payment-support-api")
    uvicorn_access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _HealthzAccessFilter) for f in uvicorn_access.filters):
        uvicorn_access.addFilter(_HealthzAccessFilter())
    rag = rag_store or QdrantMultiTenantRAG(cfg)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        engine = init_engine(cfg)
        instrument_app(None, engine=engine)
        with get_session(cfg) as db:
            if db.query(AuthToken).count() == 0:
                AuthService().sync_tenants_and_auth_tokens(db, cfg.data_dir)
            if db.query(PolicyDocument).count() == 0:
                PolicyService().seed_documents_from_file(db, cfg.data_dir, rag)
        try:
            yield
        finally:
            close_engine()

    app = FastAPI(
        title="Multi-Tenant AI Payment Support (LangGraph + FastMCP + Qdrant + Logfire)",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def add_static_security_headers(request: Request, call_next) -> Response:
        response = await call_next(request)
        if request.url.path.startswith("/frontend/"):
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/healthz")
    def healthz() -> Response:
        with suppress_telemetry():
            ready = check_database_ready(cfg)
        if ready:
            return JSONResponse(status_code=200, content={"ready": True})
        return JSONResponse(status_code=503, content={"ready": False})

    @app.get("/", response_class=HTMLResponse)
    @app.get("/ui", response_class=HTMLResponse)
    def serve_frontend() -> Response:
        index_path = _FRONTEND_DIR / "index.html"
        if not index_path.exists():
            return HTMLResponse("<h1>Frontend not found</h1>", status_code=404)
        return HTMLResponse(
            index_path.read_text(encoding="utf-8"),
            headers=_UI_SECURITY_HEADERS,
        )

    if _FRONTEND_DIR.exists():
        app.mount("/frontend", StaticFiles(directory=str(_FRONTEND_DIR)), name="frontend")

    app.include_router(build_auth_router(cfg))
    app.include_router(build_policies_router(cfg, rag))
    app.include_router(build_payments_router(cfg))
    app.include_router(build_runs_router(cfg))
    app.include_router(build_approvals_router(cfg))

    instrument_app(app)
    return app


app = create_app()
