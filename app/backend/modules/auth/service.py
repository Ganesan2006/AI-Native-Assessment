"""Auth business logic (signup, login, CLI admin creation, assessment token seeding)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.backend.core.config import Settings
from app.backend.core.security import (
    create_jwt_token,
    decode_and_verify_password,
    encode_password,
    hash_api_token,
    make_token_label,
)
from app.backend.modules.auth.models import User
from app.backend.modules.auth.repository import AuthRepository
from app.backend.modules.auth.schemas import AuthTokenResponse, UserProfileOut


class AuthService:
    def __init__(self, repo: AuthRepository | None = None) -> None:
        self.repo = repo or AuthRepository()

    def register_customer(
        self,
        db: Session,
        *,
        email: str,
        display_name: str,
        password: str,
        tenant_id: str,
        settings: Settings,
    ) -> AuthTokenResponse:
        normalized_email = email.strip().lower()
        if "@" not in normalized_email:
            raise HTTPException(status_code=400, detail={"code": "invalid_email", "message": "Enter a valid email address."})
        tenants = {t.tenant_id for t in self.repo.list_active_tenants(db)}
        if tenant_id not in tenants:
            raise HTTPException(status_code=400, detail={"code": "invalid_tenant", "message": "Unknown tenant_id."})
        if self.repo.get_user_by_email(db, normalized_email) is not None:
            raise HTTPException(status_code=409, detail={"code": "email_exists", "message": "Account with this email already exists."})

        pw_hash = encode_password(password)
        user, membership = self.repo.create_user(
            db,
            email=normalized_email,
            display_name=display_name,
            password_hash=pw_hash,
            role="customer",
            tenant_id=tenant_id,
        )
        db.commit()
        token = create_jwt_token(
            user_id=user.user_id,
            email=user.email,
            display_name=user.display_name,
            tenant_id=membership.tenant_id,
            role=membership.role,
            settings=settings,
        )
        return AuthTokenResponse(
            access_token=token,
            user=UserProfileOut(
                user_id=user.user_id,
                email=user.email,
                display_name=user.display_name,
                tenant_id=membership.tenant_id,
                role=membership.role,
            ),
        )

    def login(
        self,
        db: Session,
        *,
        email: str,
        password: str,
        settings: Settings,
        require_admin: bool = False,
    ) -> AuthTokenResponse:
        user = self.repo.get_user_by_email(db, email)
        if user is None or not decode_and_verify_password(password, user.password_hash):
            raise HTTPException(
                status_code=401,
                detail={"code": "invalid_credentials", "message": "Invalid email or password."},
            )
        if user.status != "active":
            raise HTTPException(
                status_code=403,
                detail={"code": "account_disabled", "message": "User account is disabled."},
            )
        membership = self.repo.get_membership_for_user(db, user.user_id)
        if membership is None:
            raise HTTPException(
                status_code=403,
                detail={"code": "no_tenant_membership", "message": "No active tenant membership."},
            )
        if require_admin and membership.role != "admin":
            raise HTTPException(
                status_code=403,
                detail={"code": "admin_required", "message": "Admin role required for this login portal."},
            )

        token = create_jwt_token(
            user_id=user.user_id,
            email=user.email,
            display_name=user.display_name,
            tenant_id=membership.tenant_id,
            role=membership.role,
            settings=settings,
        )
        return AuthTokenResponse(
            access_token=token,
            user=UserProfileOut(
                user_id=user.user_id,
                email=user.email,
                display_name=user.display_name,
                tenant_id=membership.tenant_id,
                role=membership.role,
            ),
        )

    def create_admin_user(
        self,
        db: Session,
        *,
        email: str,
        display_name: str,
        password: str,
        tenant_id: str,
    ) -> User:
        normalized_email = email.strip().lower()
        self.repo.upsert_tenant(db, tenant_id, tenant_id.capitalize())
        existing = self.repo.get_user_by_email(db, normalized_email)
        pw_hash = encode_password(password)
        if existing is not None:
            existing.display_name = display_name.strip()
            existing.password_hash = pw_hash
            existing.role = "admin"
            existing.status = "active"
            membership = self.repo.get_membership_for_user(db, existing.user_id)
            if membership is not None:
                membership.tenant_id = tenant_id
                membership.role = "admin"
            db.commit()
            return existing

        user, _ = self.repo.create_user(
            db,
            email=normalized_email,
            display_name=display_name,
            password_hash=pw_hash,
            role="admin",
            tenant_id=tenant_id,
        )
        db.commit()
        return user

    def sync_tenants_and_auth_tokens(self, db: Session, data_dir: Path) -> int:
        auth_file = data_dir / "auth.json"
        if not auth_file.exists():
            return 0
        raw = json.loads(auth_file.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("auth.json must be a JSON object")

        records: list[dict[str, str]] = []
        seen_tenants: set[str] = set()
        for token, info in raw.items():
            if not isinstance(token, str) or not token or not isinstance(info, dict):
                continue
            tenant_id = str(info["tenant_id"])
            role = str(info["role"])
            if role not in ("reader", "reviewer"):
                raise ValueError(f"Unsupported role in auth.json: {role}")
            if tenant_id not in seen_tenants:
                self.repo.upsert_tenant(db, tenant_id, tenant_id.capitalize())
                seen_tenants.add(tenant_id)
            th = hash_api_token(token)
            records.append(
                {
                    "token_hash": th,
                    "token_label": make_token_label(tenant_id, role, th),
                    "tenant_id": tenant_id,
                    "role": role,
                }
            )
        db.flush()
        count = self.repo.replace_auth_tokens(db, records)
        db.commit()
        return count
