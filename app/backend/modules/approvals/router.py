"""Approvals FastAPI router (/v1/runs/{run_id}/approve, /reject, and /v1/approvals)."""

from __future__ import annotations

import json

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.backend.core.config import Settings
from app.backend.core.database import get_session
from app.backend.core.security import authenticate_bearer_header
from app.backend.modules.approvals.service import ApprovalService
from app.backend.modules.runs.service import format_action_out
from app.backend.modules.runs.validation import ValidationError, validate_approve_or_reject_body


def build_approvals_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["approvals"])
    svc = ApprovalService()

    async def _read_decision_body(request: Request):
        raw = await request.body()
        if len(raw) > settings.max_body_bytes:
            return None, JSONResponse(
                status_code=413,
                content={"error": {"code": "payload_too_large", "message": "Request body exceeds 64 KiB."}},
            )
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, JSONResponse(
                status_code=400,
                content={"error": {"code": "invalid_json", "message": "Body must be valid UTF-8 JSON."}},
            )
        try:
            return validate_approve_or_reject_body(body), None
        except ValidationError as ve:
            return None, JSONResponse(
                status_code=400,
                content={"error": {"code": ve.code, "message": ve.message}},
            )

    @router.post("/runs/{run_id}/approve")
    async def approve_run_action(run_id: str, request: Request) -> Response:
        parsed, err = await _read_decision_body(request)
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if err is not None:
                return err
            action_id, payload_hash, comment = parsed
            code, body = svc.decide_action(
                db,
                run_id=run_id,
                principal=principal,
                req_action_id=action_id,
                req_payload_hash=payload_hash,
                decision="approve",
                comment=comment,
                settings=settings,
            )
            return JSONResponse(status_code=code, content=body)

    @router.post("/runs/{run_id}/reject")
    async def reject_run_action(run_id: str, request: Request) -> Response:
        parsed, err = await _read_decision_body(request)
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if err is not None:
                return err
            action_id, payload_hash, comment = parsed
            code, body = svc.decide_action(
                db,
                run_id=run_id,
                principal=principal,
                req_action_id=action_id,
                req_payload_hash=payload_hash,
                decision="reject",
                comment=comment,
                settings=settings,
            )
            return JSONResponse(status_code=code, content=body)

    @router.get("/approvals")
    def list_approvals(request: Request) -> Response:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin or reviewer role required."}})
            rows = svc.repo.list_actions_for_tenant(db, principal.tenant_id)
            return JSONResponse(
                status_code=200,
                content={
                    "tenant_id": principal.tenant_id,
                    "actions": [
                        {"run_id": act.run_id, **format_action_out(act, rec)}
                        for act, rec in rows
                    ],
                },
            )

    return router
