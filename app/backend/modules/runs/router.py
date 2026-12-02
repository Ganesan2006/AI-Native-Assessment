"""Runs & Chat FastAPI router implementing API_CONTRACT.md plus chat history routes."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.backend.core.config import Settings
from app.backend.core.database import get_session
from app.backend.core.redaction import redact_text
from app.backend.core.security import authenticate_bearer_header
from app.backend.modules.runs.service import RunService
from app.backend.modules.runs.validation import ValidationError, validate_create_run_body


def build_runs_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["runs"])
    svc = RunService()

    async def _read_json_body(request: Request):
        cl = request.headers.get("content-length")
        if cl is not None:
            try:
                if int(cl) > settings.max_body_bytes:
                    return None, JSONResponse(
                        status_code=413,
                        content={"error": {"code": "payload_too_large", "message": "Request body exceeds 64 KiB limit."}},
                    )
            except ValueError:
                return None, JSONResponse(
                    status_code=400,
                    content={"error": {"code": "invalid_content_length", "message": "Invalid Content-Length header."}},
                )
        raw = await request.body()
        if len(raw) > settings.max_body_bytes:
            return None, JSONResponse(
                status_code=413,
                content={"error": {"code": "payload_too_large", "message": "Request body exceeds 64 KiB limit."}},
            )
        try:
            return json.loads(raw.decode("utf-8")), None
        except (UnicodeDecodeError, ValueError):
            return None, JSONResponse(
                status_code=400,
                content={"error": {"code": "invalid_json", "message": "Request body must be valid UTF-8 JSON."}},
            )

    @router.post("/runs")
    async def create_run(request: Request) -> Response:
        body, err = await _read_json_body(request)
        try:
            with get_session(settings) as db:
                principal = authenticate_bearer_header(
                    db, request.headers.get("Authorization"), settings
                )
                if principal is None:
                    return JSONResponse(
                        status_code=401,
                        content={"error": {"code": "unauthorized", "message": "Missing or invalid Bearer token."}},
                    )
                if err is not None:
                    return err
                try:
                    validated = validate_create_run_body(body)
                except ValidationError as ve:
                    return JSONResponse(
                        status_code=400,
                        content={"error": {"code": ve.code, "message": ve.message}},
                    )
                code, resp_body, headers = svc.admit_run(
                    db,
                    principal=principal,
                    validated=validated,
                    settings=settings,
                    record_chat=bool(principal.user_id),
                )
                return JSONResponse(status_code=code, content=resp_body, headers=headers or {})
        except SQLAlchemyError as exc:
            safe = redact_text(str(exc), settings=settings)
            return JSONResponse(
                status_code=503,
                content={"error": {"code": "database_unavailable", "message": f"Service unavailable: {safe[:120]}"}},
                headers={"Retry-After": "2"},
            )

    @router.get("/runs")
    def list_runs(request: Request) -> Response:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": {"code": "unauthorized", "message": "Invalid Bearer token."}},
                )
            items = svc.list_runs_for_principal(db, principal=principal)
            return JSONResponse(
                status_code=200,
                content={"tenant_id": principal.tenant_id, "role": principal.role, "runs": items},
            )

    @router.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request) -> Response:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": {"code": "unauthorized", "message": "Invalid Bearer token."}},
                )
            detail = svc.get_run_detail(db, tenant_id=principal.tenant_id, run_id=run_id)
            if detail is None:
                return JSONResponse(
                    status_code=404,
                    content={"error": {"code": "not_found", "message": "Run not found."}},
                )
            return JSONResponse(status_code=200, content=detail)

    @router.get("/runs/{run_id}/trace")
    def get_trace(run_id: str, request: Request) -> Response:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": {"code": "unauthorized", "message": "Invalid Bearer token."}},
                )
            events = svc.get_trace_events(
                db, tenant_id=principal.tenant_id, run_id=run_id, settings=settings
            )
            if events is None:
                return JSONResponse(
                    status_code=404,
                    content={"error": {"code": "not_found", "message": "Run not found."}},
                )
            return JSONResponse(status_code=200, content={"run_id": run_id, "events": events})

    @router.post("/chat/messages")
    async def post_chat_message(request: Request) -> Response:
        body, err = await _read_json_body(request)
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": {"code": "unauthorized", "message": "Invalid Bearer token."}},
                )
            if err is not None:
                return err
            if not isinstance(body, dict):
                return JSONResponse(
                    status_code=400,
                    content={"error": {"code": "invalid_json", "message": "Body must be JSON object."}},
                )
            req_id = body.get("request_id") or f"chat-{uuid.uuid4().hex[:16]}"
            normalized = {"request_id": req_id, "message": body.get("message")}
            if "payment_id" in body and body["payment_id"] is not None:
                normalized["payment_id"] = body["payment_id"]
            try:
                validated = validate_create_run_body(normalized)
            except ValidationError as ve:
                return JSONResponse(
                    status_code=400,
                    content={"error": {"code": ve.code, "message": ve.message}},
                )
            code, resp_body, headers = svc.admit_run(
                db,
                principal=principal,
                validated=validated,
                settings=settings,
                record_chat=True,
            )
            return JSONResponse(status_code=code, content=resp_body, headers=headers or {})

    @router.get("/chat/customers")
    def list_chat_customers(request: Request) -> Response:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": {"code": "unauthorized", "message": "Invalid Bearer token."}},
                )
            if not principal.can_approve:
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden", "message": "Only admins can list customer conversations."}},
                )
            customers = svc.repo.list_chat_customers_for_tenant(db, principal.tenant_id)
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

    @router.get("/chat/history")
    def get_chat_history(request: Request, user_id: str | None = None) -> Response:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(
                    status_code=401,
                    content={"error": {"code": "unauthorized", "message": "Invalid Bearer token."}},
                )
            target_user_id = principal.user_id
            if user_id:
                if not principal.can_approve and user_id != principal.user_id:
                    return JSONResponse(
                        status_code=403,
                        content={"error": {"code": "forbidden", "message": "Customers can view only their own conversation."}},
                    )
                target_user_id = user_id

            if not target_user_id:
                return JSONResponse(status_code=200, content={"messages": [], "read_only": not principal.can_approve})

            # Ensure target customer belongs to principal's tenant
            if principal.can_approve and target_user_id != principal.user_id:
                customers = {c.user_id for c in svc.repo.list_chat_customers_for_tenant(db, principal.tenant_id)}
                if target_user_id not in customers:
                    return JSONResponse(
                        status_code=404,
                        content={"error": {"code": "not_found", "message": "Customer not found in this tenant."}},
                    )

            messages = svc.get_chat_history(
                db, tenant_id=principal.tenant_id, user_id=target_user_id
            )
            return JSONResponse(
                status_code=200,
                content={
                    "tenant_id": principal.tenant_id,
                    "user_id": target_user_id,
                    "read_only": bool(principal.can_approve and target_user_id != principal.user_id),
                    "messages": messages,
                },
            )

    return router
