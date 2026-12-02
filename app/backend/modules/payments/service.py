"""Payments CRUD business service."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.backend.modules.auth.repository import AuthRepository
from app.backend.modules.payments.models import Payment
from app.backend.modules.payments.repository import PaymentRepository
from app.backend.modules.payments.schemas import PaymentCreateRequest, PaymentUpdateRequest


class PaymentService:
    def __init__(
        self,
        repo: PaymentRepository | None = None,
        auth_repo: AuthRepository | None = None,
    ) -> None:
        self.repo = repo or PaymentRepository()
        self.auth_repo = auth_repo or AuthRepository()

    def create_payment(
        self,
        db: Session,
        *,
        tenant_id: str,
        admin_user_id: str | None,
        payload: PaymentCreateRequest,
    ) -> Payment:
        customer = self.auth_repo.get_customer_in_tenant(db, tenant_id, payload.customer_user_id)
        if customer is None:
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_customer", "message": "Selected customer does not belong to this tenant."},
            )
        for_who = self.auth_repo.get_customer_in_tenant(db, tenant_id, payload.for_who_user_id)
        if for_who is None:
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_for_who", "message": "Selected recipient customer does not belong to this tenant."},
            )
        pid = payload.payment_id or f"pay_{uuid.uuid4().hex[:10]}"
        if self.repo.get_in_tenant(db, tenant_id, pid) is not None or db.get(Payment, pid) is not None:
            raise HTTPException(
                status_code=409,
                detail={"code": "payment_exists", "message": f"Payment ID '{pid}' already exists."},
            )
        p = Payment(
            payment_id=pid,
            tenant_id=tenant_id,
            customer_user_id=customer.user_id,
            customer_name=customer.display_name,
            purpose=payload.purpose.strip(),
            for_who_user_id=for_who.user_id,
            for_who_name=for_who.display_name,
            description=payload.description.strip(),
            status=payload.status,
            created_by_user_id=admin_user_id,
        )
        return self.repo.create(db, p)

    def update_payment(
        self,
        db: Session,
        *,
        tenant_id: str,
        payment_id: str,
        payload: PaymentUpdateRequest,
    ) -> Payment:
        payment = self.repo.get_in_tenant(db, tenant_id, payment_id)
        if payment is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Payment not found."})

        if payload.customer_user_id is not None:
            c = self.auth_repo.get_customer_in_tenant(db, tenant_id, payload.customer_user_id)
            if c is None:
                raise HTTPException(status_code=400, detail={"code": "invalid_customer", "message": "Invalid customer."})
            payment.customer_user_id = c.user_id
            payment.customer_name = c.display_name

        if payload.for_who_user_id is not None:
            fw = self.auth_repo.get_customer_in_tenant(db, tenant_id, payload.for_who_user_id)
            if fw is None:
                raise HTTPException(status_code=400, detail={"code": "invalid_for_who", "message": "Invalid recipient."})
            payment.for_who_user_id = fw.user_id
            payment.for_who_name = fw.display_name

        if payload.purpose is not None:
            payment.purpose = payload.purpose.strip()
        if payload.description is not None:
            payment.description = payload.description.strip()
        if payload.status is not None:
            payment.status = payload.status

        return self.repo.save(db, payment)

    def delete_payment(self, db: Session, *, tenant_id: str, payment_id: str) -> None:
        payment = self.repo.get_in_tenant(db, tenant_id, payment_id)
        if payment is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Payment not found."})
        self.repo.delete(db, payment)
