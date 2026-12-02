"""Pydantic Logfire observability configuration and safe span helpers."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from typing import Any, Iterator

import logfire
from fastapi import FastAPI
from sqlalchemy import Engine

from app.backend.core.config import Settings
from app.backend.core.redaction import redact_value

_CONFIGURED = False
_HTTPX_INSTRUMENTED = False
_OPENAI_INSTRUMENTED = False


def configure_logfire(settings: Settings, service_name: str = "payment-support-app") -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    send_mode: bool | str = False
    if settings.logfire_token.strip():
        send_mode = True
    elif settings.logfire_send_to_logfire == "if-token-present":
        send_mode = "if-token-present"

    logfire.configure(
        service_name=settings.logfire_service_name or service_name,
        send_to_logfire=send_mode,
        token=settings.logfire_token.strip() or None,
        console=logfire.ConsoleOptions(min_log_level="info") if not send_mode else None,
        scrubbing=logfire.ScrubbingOptions(
            extra_patterns=[
                r"kit-model-token",
                r"kit-tool-token",
                r"kit-admin-token",
                r"Bearer\s+\S+",
                r"[A-Z]+-ONLY-\d+",
            ]
        ),
    )
    _CONFIGURED = True


def instrument_app(
    app: FastAPI | None,
    engine: Engine | None = None,
    *,
    instrument_db: bool = True,
) -> None:
    global _HTTPX_INSTRUMENTED, _OPENAI_INSTRUMENTED
    if app is not None and not getattr(app.state, "_logfire_instrumented", False):
        try:
            logfire.instrument_fastapi(app, excluded_urls="/healthz")
            app.state._logfire_instrumented = True
        except Exception:
            pass
    if not _OPENAI_INSTRUMENTED:
        try:
            logfire.instrument_openai()
            _OPENAI_INSTRUMENTED = True
        except Exception:
            pass
    if not _HTTPX_INSTRUMENTED:
        try:
            logfire.instrument_httpx()
            _HTTPX_INSTRUMENTED = True
        except Exception:
            pass
    if engine is not None and instrument_db:
        try:
            logfire.instrument_sqlalchemy(engine=engine)
        except Exception:
            pass


@contextmanager
def suppress_telemetry() -> Iterator[None]:
    """Suppress noisy telemetry (e.g., /healthz checks and idle worker DB polling)."""
    ctx = getattr(logfire, "suppress_instrumentation", None)
    if callable(ctx):
        with ctx():
            yield
    else:
        with nullcontext():
            yield


@contextmanager
def trace_span(
    span_name: str,
    settings: Settings | None = None,
    tenant_id: str | None = None,
    **attributes: Any,
) -> Iterator[None]:
    safe_attrs = redact_value(attributes, settings=settings, tenant_id=tenant_id)
    with logfire.span(span_name, **safe_attrs):
        yield


def trace_info(
    message: str,
    settings: Settings | None = None,
    tenant_id: str | None = None,
    **attributes: Any,
) -> None:
    safe_attrs = redact_value(attributes, settings=settings, tenant_id=tenant_id)
    logfire.info(message, **safe_attrs)
