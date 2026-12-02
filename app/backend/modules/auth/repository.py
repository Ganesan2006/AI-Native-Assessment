"""Auth database repository."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.backend.modules.auth.models import AuthToken, Tenant, TenantMembership, User


class AuthRepository:
    def upsert_tenant(self, db: Session, tenant_id: str, tenant_name: str) -> Tenant:
        existing = db.get(Tenant, tenant_id)
        if existing is None:
            existing = Tenant(tenant_id=tenant_id, tenant_name=tenant_name, status="active")
            db.add(existing)
        else:
            existing.tenant_name = tenant_name
            existing.status = "active"
        return existing

    def list_active_tenants(self, db: Session) -> list[Tenant]:
        return list(db.execute(select(Tenant).where(Tenant.status == "active").order_by(Tenant.tenant_id)).scalars())

    def get_user_by_email(self, db: Session, email: str) -> User | None:
        return db.execute(select(User).where(func.lower(User.email) == email.strip().lower())).scalar_one_or_none()

    def get_membership_for_user(self, db: Session, user_id: str) -> TenantMembership | None:
        return db.execute(
            select(TenantMembership).where(TenantMembership.user_id == user_id)
        ).scalar_one_or_none()

    def create_user(
        self,
        db: Session,
        *,
        email: str,
        display_name: str,
        password_hash: str,
        role: str,
        tenant_id: str,
    ) -> tuple[User, TenantMembership]:
        user_id = f"u_{uuid.uuid4().hex[:16]}"
        user = User(
            user_id=user_id,
            email=email.strip().lower(),
            display_name=display_name.strip(),
            password_hash=password_hash,
            role=role,
            status="active",
        )
        membership = TenantMembership(
            membership_id=f"m_{uuid.uuid4().hex[:16]}",
            tenant_id=tenant_id,
            user_id=user_id,
            role=role,
        )
        db.add(user)
        db.flush()
        db.add(membership)
        db.flush()
        return user, membership

    def list_customers_for_tenant(self, db: Session, tenant_id: str) -> list[User]:
        stmt = (
            select(User)
            .join(TenantMembership, TenantMembership.user_id == User.user_id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.role == "customer",
                User.status == "active",
            )
            .order_by(User.display_name.asc())
        )
        return list(db.execute(stmt).scalars())

    def get_customer_in_tenant(self, db: Session, tenant_id: str, user_id: str) -> User | None:
        stmt = (
            select(User)
            .join(TenantMembership, TenantMembership.user_id == User.user_id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                User.user_id == user_id,
                User.status == "active",
            )
        )
        return db.execute(stmt).scalar_one_or_none()

    def replace_auth_tokens(self, db: Session, records: list[dict[str, str]]) -> int:
        db.execute(delete(AuthToken))
        now = datetime.now(timezone.utc)
        for rec in records:
            db.add(
                AuthToken(
                    token_hash=rec["token_hash"],
                    token_label=rec["token_label"],
                    tenant_id=rec["tenant_id"],
                    role=rec["role"],
                    updated_at=now,
                )
            )
        return len(records)
