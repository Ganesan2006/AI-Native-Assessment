"""HTTP client for external kit payment read and followup write endpoints."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

import httpx

from app.backend.core.config import Settings


class RateLimitError(Exception):
    def __init__(self, retry_after: float, message: str = "Rate limited") -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TransientToolError(Exception):
    pass


class AmbiguousWriteError(Exception):
    """Raised when an external write may have committed before disconnect/timeout."""


class NonRetryableToolError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def parse_retry_after(header_val: str | None, default: float = 1.0) -> float:
    if not header_val:
        return default
    try:
        val = float(header_val.strip())
        return max(0.2, min(val, 30.0))
    except ValueError:
        return default


def parse_reset_duration(header_val: str | None) -> float | None:
    """Parse duration strings such as '697ms', '3.5s', or '1m5s' into seconds."""
    if not header_val:
        return None
    raw = header_val.strip().lower()
    total = 0.0
    matched = False
    import re

    for num_str, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(ms|s|m)", raw):
        matched = True
        val = float(num_str)
        if unit == "ms":
            total += val / 1000.0
        elif unit == "s":
            total += val
        elif unit == "m":
            total += val * 60.0
    if matched:
        return max(0.2, min(total, 60.0))
    try:
        return max(0.2, min(float(raw), 60.0))
    except ValueError:
        return None


class GatewayClient:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self._settings.tool_api_key}",
            "Content-Type": "application/json",
        }
        if extra:
            h.update(extra)
        return h

    def get_payment_status(
        self,
        *,
        tenant_id: str,
        payment_id: str,
        timeout_s: float,
    ) -> tuple[str, int]:
        url = f"{self._settings.tool_base_url}/v1/payments/{quote(payment_id, safe='')}"
        start = time.monotonic()
        try:
            with httpx.Client(timeout=timeout_s) as client:
                resp = client.get(
                    url,
                    params={"tenant_id": tenant_id},
                    headers=self._headers(),
                )
        except httpx.TimeoutException as exc:
            raise TransientToolError("payment_read_timeout") from exc
        except httpx.TransportError as exc:
            raise TransientToolError(f"payment_read_transport_error:{type(exc).__name__}") from exc

        elapsed_ms = int((time.monotonic() - start) * 1000)
        if resp.status_code == 200:
            data = resp.json()
            status = data.get("status")
            if status not in ("held", "paid", "missing"):
                raise TransientToolError(f"unexpected_payment_status:{status}")
            return str(status), elapsed_ms
        if resp.status_code == 404:
            return "missing", elapsed_ms
        if resp.status_code == 429:
            raise RateLimitError(parse_retry_after(resp.headers.get("Retry-After")), "payment_read_rate_limited")
        if resp.status_code >= 500:
            raise TransientToolError(f"payment_read_http_{resp.status_code}")
        raise NonRetryableToolError(resp.status_code, f"payment_read_rejected_{resp.status_code}")

    def create_followup(
        self,
        *,
        tenant_id: str,
        payment_id: str,
        reason: str,
        action_id: str,
        idempotency_key: str,
        timeout_s: float,
    ) -> tuple[dict[str, Any], int]:
        url = f"{self._settings.tool_base_url}/v1/followups"
        payload = {
            "tenant_id": tenant_id,
            "payment_id": payment_id,
            "reason": reason,
            "action_id": action_id,
        }
        start = time.monotonic()
        try:
            with httpx.Client(timeout=timeout_s) as client:
                resp = client.post(
                    url,
                    json=payload,
                    headers=self._headers({"Idempotency-Key": idempotency_key}),
                )
        except (httpx.TimeoutException, httpx.RemoteProtocolError, httpx.TransportError) as exc:
            raise AmbiguousWriteError(f"followup_write_ambiguous:{type(exc).__name__}") from exc

        elapsed_ms = int((time.monotonic() - start) * 1000)
        if resp.status_code in (200, 201):
            return resp.json(), elapsed_ms
        if resp.status_code == 429:
            raise RateLimitError(parse_retry_after(resp.headers.get("Retry-After")), "followup_write_rate_limited")
        if resp.status_code >= 500:
            raise AmbiguousWriteError(f"followup_write_http_{resp.status_code}")
        raise NonRetryableToolError(resp.status_code, resp.text[:300])

    def reconcile_followup(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        timeout_s: float,
    ) -> dict[str, Any] | None:
        encoded_key = quote(idempotency_key, safe="")
        url = f"{self._settings.tool_base_url}/v1/followups/{encoded_key}"
        try:
            with httpx.Client(timeout=timeout_s) as client:
                resp = client.get(
                    url,
                    params={"tenant_id": tenant_id},
                    headers=self._headers(),
                )
        except httpx.TimeoutException as exc:
            raise TransientToolError("reconcile_timeout") from exc
        except httpx.TransportError as exc:
            raise TransientToolError(f"reconcile_transport_error:{type(exc).__name__}") from exc

        if resp.status_code == 200:
            return resp.json()
        if resp.status_code == 404:
            return None
        if resp.status_code == 429:
            raise RateLimitError(parse_retry_after(resp.headers.get("Retry-After")), "reconcile_rate_limited")
        raise TransientToolError(f"reconcile_http_{resp.status_code}")
