"""Payments FastAPI router for Admin CRUD and customer payment view."""

from __future__ import annotations

from datetime import timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.backend.core.config import Settings
from app.backend.core.database import get_session
from app.backend.core.security import authenticate_bearer_header
from app.backend.modules.payments.models import Payment
from app.backend.modules.payments.schemas import PaymentCreateRequest, PaymentUpdateRequest
from app.backend.modules.payments.service import PaymentService
from app.backend.shared.schemas import ADMIN_PAYMENT_STATUSES, DEFAULT_PAYMENT_PURPOSES


def _serialize(p: Payment) -> dict:
    return {
        "payment_id": p.payment_id,
        "tenant_id": p.tenant_id,
        "customer_user_id": p.customer_user_id,
        "customer_name": p.customer_name,
        "purpose": p.purpose,
        "for_who_user_id": p.for_who_user_id,
        "for_who_name": p.for_who_name,
        "description": p.description,
        "status": p.status,
        "created_at": p.created_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "updated_at": p.updated_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def build_payments_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1/payments", tags=["payments"])
    svc = PaymentService()

    @router.get("/meta")
    def get_payment_meta() -> JSONResponse:
        return JSONResponse(
            status_code=200,
            content={
                "purposes": DEFAULT_PAYMENT_PURPOSES,
                "statuses": ADMIN_PAYMENT_STATUSES,
            },
        )

    @router.get("")
    def list_payments(request: Request) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})

            if principal.can_approve:
                items = svc.repo.list_for_tenant(db, principal.tenant_id)
            elif principal.user_id:
                items = svc.repo.list_for_customer(db, principal.tenant_id, principal.user_id)
            else:
                items = []

            return JSONResponse(
                status_code=200,
                content={"tenant_id": principal.tenant_id, "payments": [_serialize(p) for p in items]},
            )

    @router.post("")
    def create_payment(payload: PaymentCreateRequest, request: Request) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden", "message": "Only admins can create payments."}},
                )
            p = svc.create_payment(
                db,
                tenant_id=principal.tenant_id,
                admin_user_id=principal.user_id,
                payload=payload,
            )
            return JSONResponse(status_code=201, content={"payment": _serialize(p)})

    @router.put("/{payment_id}")
    @router.patch("/{payment_id}")
    def update_payment(
        payment_id: str,
        payload: PaymentUpdateRequest,
        request: Request,
    ) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden", "message": "Only admins can update payments."}},
                )
            p = svc.update_payment(
                db,
                tenant_id=principal.tenant_id,
                payment_id=payment_id,
                payload=payload,
            )
            return JSONResponse(status_code=200, content={"payment": _serialize(p)})

    @router.delete("/{payment_id}")
    def delete_payment(payment_id: str, request: Request) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(
                    status_code=403,
                    content={"error": {"code": "forbidden", "message": "Only admins can delete payments."}},
                )
            svc.delete_payment(db, tenant_id=principal.tenant_id, payment_id=payment_id)
            return JSONResponse(status_code=200, content={"deleted": True, "payment_id": payment_id})

    return router
