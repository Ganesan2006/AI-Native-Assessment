"""Shared constants, enums, and canonical hashing helpers."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum


class UserRole(StrEnum):
    CUSTOMER = "customer"
    ADMIN = "admin"
    READER = "reader"
    REVIEWER = "reviewer"


class PaymentStatus(StrEnum):
    INITIALISED = "initialised"
    HELD = "held"
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    RESULT = "result"
    PAID = "paid"
    MISSING = "missing"


ADMIN_PAYMENT_STATUSES = [
    "initialised",
    "held",
    "queued",
    "running",
    "succeeded",
    "failed",
    "result",
]

DEFAULT_PAYMENT_PURPOSES = [
    "Logistic",
    "Transportation",
    "Staffing",
    "Vendor Settlement",
    "Infrastructure",
    "Consulting",
]


def canonical_action_payload(
    *,
    tenant_id: str,
    payment_id: str,
    reason: str,
    action_type: str = "create_followup",
) -> tuple[str, str]:
    obj = {
        "action_type": action_type,
        "payment_id": payment_id,
        "reason": reason,
        "tenant_id": tenant_id,
    }
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return canonical, digest
