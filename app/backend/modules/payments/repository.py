"""Payments SQLAlchemy repository."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.backend.modules.payments.models import Payment


class PaymentRepository:
    def list_for_tenant(self, db: Session, tenant_id: str) -> list[Payment]:
        return list(
            db.execute(
                select(Payment)
                .where(Payment.tenant_id == tenant_id)
                .order_by(Payment.updated_at.desc(), Payment.created_at.desc())
            ).scalars()
        )

    def list_for_customer(self, db: Session, tenant_id: str, user_id: str) -> list[Payment]:
        return list(
            db.execute(
                select(Payment)
                .where(
                    Payment.tenant_id == tenant_id,
                    or_(
                        Payment.customer_user_id == user_id,
                        Payment.for_who_user_id == user_id,
                    ),
                )
                .order_by(Payment.updated_at.desc(), Payment.created_at.desc())
            ).scalars()
        )

    def get_in_tenant(self, db: Session, tenant_id: str, payment_id: str) -> Payment | None:
        return db.execute(
            select(Payment).where(
                Payment.tenant_id == tenant_id,
                Payment.payment_id == payment_id,
            )
        ).scalar_one_or_none()

    def create(self, db: Session, payment: Payment) -> Payment:
        db.add(payment)
        db.commit()
        db.refresh(payment)
        return payment

    def save(self, db: Session, payment: Payment) -> Payment:
        payment.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(payment)
        return payment

    def delete(self, db: Session, payment: Payment) -> None:
        db.delete(payment)
        db.commit()
