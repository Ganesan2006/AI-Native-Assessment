"""Redaction helpers to remove sensitive tokens, secrets, DB URLs, and cross-tenant markers."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.backend.core.config import Settings

_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b")
_PG_URI_RE = re.compile(r"postgres(?:ql)?(?:\+psycopg)?://[^\s\"']+", re.IGNORECASE)
_API_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}\b")
_MARKER_RE = re.compile(r"\b[A-Z]+-ONLY-\d+\b")

_SENSITIVE_KEYS = {
    "authorization",
    "x-api-key",
    "api-key",
    "cookie",
    "set-cookie",
    "password",
    "password_hash",
    "access_token",
    "jwt_secret_key",
    "database_url",
    "llm_api_key",
    "tool_api_key",
}

_STATIC_SECRETS = {
    "kit-model-token",
    "kit-tool-token",
    "kit-admin-token",
}


def collect_known_secrets(settings: Settings | None) -> list[str]:
    secrets = set(_STATIC_SECRETS)
    if settings is not None:
        for val in (
            settings.llm_api_key,
            settings.tool_api_key,
            settings.database_url,
            settings.sqlalchemy_database_url,
            settings.jwt_secret_key,
            settings.logfire_token,
        ):
            if val and len(val) >= 6:
                secrets.add(val)
        auth_path = Path(settings.data_dir) / "auth.json"
        if auth_path.exists():
            try:
                data = json.loads(auth_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for tok in data.keys():
                        if isinstance(tok, str) and len(tok) >= 6:
                            secrets.add(tok)
            except Exception:
                pass
    return sorted(secrets, key=len, reverse=True)


def redact_text(text: str, settings: Settings | None = None, tenant_id: str | None = None) -> str:
    if not text:
        return text
    out = _BEARER_RE.sub("Bearer [REDACTED]", text)
    out = _JWT_RE.sub("[REDACTED_JWT]", out)
    out = _PG_URI_RE.sub("postgresql://[REDACTED]", out)
    out = _API_KEY_RE.sub("[REDACTED_KEY]", out)
    out = _MARKER_RE.sub("[REDACTED_MARKER]", out)
    for secret in collect_known_secrets(settings):
        if secret in out:
            out = out.replace(secret, "[REDACTED]")
    return out


def redact_value(value: Any, settings: Settings | None = None, tenant_id: str | None = None) -> Any:
    if isinstance(value, str):
        return redact_text(value, settings=settings, tenant_id=tenant_id)
    if isinstance(value, list):
        return [redact_value(v, settings=settings, tenant_id=tenant_id) for v in value]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).lower() in _SENSITIVE_KEYS:
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_value(v, settings=settings, tenant_id=tenant_id)
        return cleaned
    return value
