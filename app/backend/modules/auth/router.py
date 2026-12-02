"""Auth FastAPI router."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.backend.core.config import Settings
from app.backend.core.database import get_session
from app.backend.core.security import authenticate_bearer_header
from app.backend.modules.auth.schemas import CustomerRegisterRequest, LoginRequest
from app.backend.modules.auth.service import AuthService


def build_auth_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["auth"])
    svc = AuthService()

    @router.get("/tenants")
    def list_tenants() -> JSONResponse:
        with get_session(settings) as db:
            tenants = svc.repo.list_active_tenants(db)
            return JSONResponse(
                status_code=200,
                content={
                    "tenants": [
                        {"tenant_id": t.tenant_id, "tenant_name": t.tenant_name}
                        for t in tenants
                    ]
                },
            )

    @router.post("/auth/register")
    def register_customer(payload: CustomerRegisterRequest) -> JSONResponse:
        with get_session(settings) as db:
            res = svc.register_customer(
                db,
                email=payload.email,
                display_name=payload.display_name,
                password=payload.password,
                tenant_id=payload.tenant_id,
                settings=settings,
            )
            return JSONResponse(status_code=201, content=res.model_dump())

    @router.post("/auth/login")
    def login(payload: LoginRequest) -> JSONResponse:
        with get_session(settings) as db:
            res = svc.login(
                db,
                email=payload.email,
                password=payload.password,
                settings=settings,
                require_admin=False,
            )
            return JSONResponse(status_code=200, content=res.model_dump())

    @router.post("/auth/admin/login")
    def admin_login(payload: LoginRequest) -> JSONResponse:
        with get_session(settings) as db:
            res = svc.login(
                db,
                email=payload.email,
                password=payload.password,
                settings=settings,
                require_admin=True,
            )
            return JSONResponse(status_code=200, content=res.model_dump())

    @router.get("/auth/me")
    def get_me(request: Request) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": {"code": "unauthorized", "message": "Invalid or missing token."}},
                )
            return JSONResponse(
                status_code=200,
                content={
                    "user_id": principal.user_id,
                    "email": principal.email,
                    "display_name": principal.display_name or principal.token_label,
                    "tenant_id": principal.tenant_id,
                    "role": principal.role,
                    "can_approve": principal.can_approve,
                    "is_admin": principal.is_admin,
                },
            )

    @router.get("/users/customers")
    def list_customers(request: Request) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": {"code": "unauthorized", "message": "Invalid or missing token."}},
                )
            if not principal.can_approve:
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden", "message": "Admin or reviewer role required."}},
                )
            customers = svc.repo.list_customers_for_tenant(db, principal.tenant_id)
            return JSONResponse(
                status_code=200,
                content={
                    "tenant_id": principal.tenant_id,
                    "customers": [
                        {
                            "user_id": c.user_id,
                            "email": c.email,
                            "display_name": c.display_name,
                        }
                        for c in customers
                    ],
                },
            )

    return router
