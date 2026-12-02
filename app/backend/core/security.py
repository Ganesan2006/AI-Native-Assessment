"""Password encoding/verification, PyJWT session tokens, and Bearer auth resolution."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backend.core.config import Settings


@dataclass(frozen=True)
class AuthPrincipal:
    tenant_id: str
    role: str  # "customer" | "admin" | "reader" | "reviewer"
    token_label: str
    user_id: str | None = None
    email: str | None = None
    display_name: str | None = None
    auth_type: str = "jwt"  # "jwt" | "api_token"

    @property
    def can_approve(self) -> bool:
        return self.role in ("admin", "reviewer")

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def encode_password(password: str, *, iterations: int = 120_000) -> str:
    """Encode/hash a password using PBKDF2-HMAC-SHA256 + base64 salt/digest."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    digest_b64 = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"pbkdf2_sha256${iterations}${salt_b64}${digest_b64}"


def decode_and_verify_password(plain_password: str, encoded_password: str) -> bool:
    """Decode stored PBKDF2 salt/digest and verify the password in constant time."""
    try:
        algo, iter_str, salt_b64, digest_b64 = encoded_password.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_b64.encode("ascii"))
        candidate = hashlib.pbkdf2_hmac(
            "sha256", plain_password.encode("utf-8"), salt, iterations
        )
        return hmac.compare_digest(candidate, expected)
    except Exception:
        return False


def hash_api_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def make_token_label(tenant_id: str, role: str, token_hash: str) -> str:
    return f"{tenant_id}-{role}#{token_hash[:8]}"


def create_jwt_token(
    *,
    user_id: str,
    email: str,
    display_name: str,
    tenant_id: str,
    role: str,
    settings: Settings,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": user_id,
        "email": email,
        "display_name": display_name,
        "tenant_id": tenant_id,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_jwt_token(token: str, settings: Settings) -> dict[str, Any] | None:
    try:
        decoded = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
        if not isinstance(decoded, dict) or "sub" not in decoded or "tenant_id" not in decoded:
            return None
        return decoded
    except jwt.PyJWTError:
        return None


def authenticate_bearer_header(
    db: Session,
    authorization_header: str | None,
    settings: Settings,
) -> AuthPrincipal | None:
    """Resolve Authorization: Bearer <token> via local assessment tokens OR PyJWT session."""
    if not authorization_header or not isinstance(authorization_header, str):
        return None
    parts = authorization_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    if not token:
        return None

    from app.backend.modules.auth.models import AuthToken, TenantMembership, User

    # 1. Fixed local assessment token check (SHA-256 hash stored in auth_tokens)
    th = hash_api_token(token)
    tok_row = db.execute(select(AuthToken).where(AuthToken.token_hash == th)).scalar_one_or_none()
    if tok_row is not None:
        return AuthPrincipal(
            tenant_id=tok_row.tenant_id,
            role=tok_row.role,
            token_label=tok_row.token_label,
            user_id=tok_row.user_id,
            auth_type="api_token",
        )

    # 2. JWT user/admin session check
    claims = decode_jwt_token(token, settings)
    if claims is None:
        return None
    user_id = str(claims.get("sub", ""))
    tenant_id = str(claims.get("tenant_id", ""))
    user_row = db.execute(select(User).where(User.user_id == user_id)).scalar_one_or_none()
    if user_row is None or user_row.status != "active":
        return None

    membership = db.execute(
        select(TenantMembership).where(
            TenantMembership.user_id == user_id,
            TenantMembership.tenant_id == tenant_id,
        )
    ).scalar_one_or_none()
    if membership is None:
        return None

    effective_role = membership.role
    return AuthPrincipal(
        tenant_id=tenant_id,
        role=effective_role,
        token_label=f"{tenant_id}-{effective_role}:{user_row.email}",
        user_id=user_row.user_id,
        email=user_row.email,
        display_name=user_row.display_name,
        auth_type="jwt",
    )
