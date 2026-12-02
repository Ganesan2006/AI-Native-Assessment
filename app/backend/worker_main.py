"""Durable PostgreSQL worker executing LangGraph agent runs and approved followup actions."""

from __future__ import annotations

import os
import signal
import socket
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.backend.core.config import Settings, load_settings
from app.backend.core.database import close_engine, get_engine, get_session, init_engine
from app.backend.core.observability import (
    configure_logfire,
    instrument_app,
    suppress_telemetry,
    trace_span,
)
from app.backend.core.redaction import redact_text
from app.backend.modules.agent.graph import LangGraphRunExecutor
from app.backend.modules.agent.llm_adapter import AgentLLMAdapter
from app.backend.modules.approvals.models import ActionReceipt, ProposedAction
from app.backend.modules.auth.service import AuthService
from app.backend.modules.payments.gateway_client import (
    AmbiguousWriteError,
    GatewayClient,
    NonRetryableToolError,
    RateLimitError,
    TransientToolError,
)
from app.backend.modules.payments.repository import PaymentRepository
from app.backend.modules.policies.models import PolicyDocument
from app.backend.modules.policies.rag_qdrant import QdrantMultiTenantRAG
from app.backend.modules.policies.service import PolicyService
from app.backend.modules.runs.models import Job, Run, RunResult
from app.backend.modules.runs.repository import RunRepository


def _start_lease_heartbeat(
    *,
    table: str,
    id_col: str,
    row_id: str,
    worker_id: str,
    settings: Settings,
) -> tuple[threading.Event, threading.Thread]:
    stop = threading.Event()

    def _beat() -> None:
        while not stop.wait(settings.heartbeat_seconds):
            try:
                with suppress_telemetry():
                    with get_session(settings) as hb_db:
                        hb_db.execute(
                            text(
                                f"""
                                UPDATE {table}
                                SET lease_expires_at = NOW() + (:lease_s || ' seconds')::interval
                                WHERE {id_col} = :rid AND lease_owner = :wid
                                """
                            ),
                            {"lease_s": str(settings.lease_seconds), "rid": row_id, "wid": worker_id},
                        )
                        hb_db.commit()
            except Exception:
                pass

    t = threading.Thread(target=_beat, daemon=True)
    t.start()
    return stop, t


def claim_next_job(
    db: Session,
    *,
    worker_id: str,
    settings: Settings,
) -> tuple[Job, Run, bool] | None:
    row = db.execute(
        text(
            """
            WITH candidate AS (
                SELECT j.job_id, (j.status = 'running') AS was_reclaimed
                FROM jobs j
                WHERE j.status = 'queued'
                   OR (j.status = 'running' AND j.lease_expires_at < NOW())
                ORDER BY j.created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE jobs j
            SET status = 'running',
                lease_owner = :wid,
                lease_expires_at = NOW() + (:lease_s || ' seconds')::interval,
                locked_at = NOW(),
                attempts = j.attempts + 1,
                started_at = COALESCE(j.started_at, NOW())
            FROM candidate c
            WHERE j.job_id = c.job_id
            RETURNING j.job_id, j.run_id, c.was_reclaimed,
                      GREATEST(0, EXTRACT(EPOCH FROM (COALESCE(j.started_at, NOW()) - j.created_at)) * 1000)::bigint AS queue_wait_ms
            """
        ),
        {"wid": worker_id, "lease_s": str(settings.lease_seconds)},
    ).fetchone()

    if row is None:
        db.rollback()
        return None

    job_id = str(row[0])
    run_id = str(row[1])
    was_reclaimed = bool(row[2])
    queue_wait_ms = int(row[3])

    job = db.get(Job, job_id)
    run = db.get(Run, run_id)
    assert job is not None and run is not None
    run.status = "running"
    run.updated_at = datetime.now(timezone.utc)

    RunRepository().append_trace_event(
        db,
        run_id=run.run_id,
        tenant_id=run.tenant_id,
        event_type="run_reclaimed" if was_reclaimed else "run_claimed",
        data={
            "worker_id": worker_id,
            "attempt": int(job.attempts),
            "queue_wait_ms": queue_wait_ms,
            "reclaimed": was_reclaimed,
        },
        settings=settings,
    )
    db.commit()
    db.refresh(job)
    db.refresh(run)
    return job, run, was_reclaimed


def claim_next_action(
    db: Session,
    *,
    worker_id: str,
    settings: Settings,
) -> tuple[ProposedAction, bool] | None:
    row = db.execute(
        text(
            """
            WITH candidate AS (
                SELECT a.action_id, (a.status = 'executing') AS was_reclaimed
                FROM proposed_actions a
                WHERE a.status = 'approved'
                   OR (a.status = 'executing' AND a.lease_expires_at < NOW())
                ORDER BY a.updated_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE proposed_actions a
            SET status = 'executing',
                lease_owner = :wid,
                lease_expires_at = NOW() + (:lease_s || ' seconds')::interval,
                attempts = a.attempts + 1,
                updated_at = NOW()
            FROM candidate c
            WHERE a.action_id = c.action_id
            RETURNING a.action_id, c.was_reclaimed
            """
        ),
        {"wid": worker_id, "lease_s": str(settings.lease_seconds)},
    ).fetchone()

    if row is None:
        db.rollback()
        return None

    action = db.get(ProposedAction, str(row[0]))
    was_reclaimed = bool(row[1])
    db.commit()
    if action is None:
        return None
    db.refresh(action)
    return action, was_reclaimed


def process_action(
    db: Session,
    *,
    action: ProposedAction,
    was_reclaimed: bool,
    settings: Settings,
    gateway: GatewayClient,
) -> None:
    repo = RunRepository()
    run = db.get(Run, action.run_id)
    res = db.query(RunResult).filter(RunResult.run_id == action.run_id).one_or_none()
    if (
        run is None
        or run.status != "succeeded"
        or action.action_type != "create_followup"
        or res is None
        or res.payment_status != "held"
    ):
        _mark_action_failed(
            db,
            action=action,
            run=run,
            code="ineligible_action",
            message="Action failed server-side eligibility check.",
            settings=settings,
        )
        return

    reason = str((action.immutable_arguments or {}).get("reason", "Follow-up requested."))
    with trace_span(
        "worker.process_action",
        settings=settings,
        tenant_id=action.tenant_id,
        run_id=action.run_id,
        action_id=action.action_id,
    ):
        # Check if this payment is an Admin-managed PostgreSQL payment vs external kit payment
        pg_payment = PaymentRepository().get_in_tenant(db, action.tenant_id, action.payment_id)
        if pg_payment is not None:
            if pg_payment.status != "held":
                _mark_action_failed(
                    db,
                    action=action,
                    run=run,
                    code="payment_not_held",
                    message=f"Payment {action.payment_id} status is '{pg_payment.status}', not 'held'.",
                    settings=settings,
                )
                return
            existing_rec = db.query(ActionReceipt).filter(ActionReceipt.action_id == action.action_id).one_or_none()
            receipt = (
                existing_rec.receipt_data
                if existing_rec is not None
                else {
                    "receipt_id": f"pg_followup_{uuid.uuid4().hex}",
                    "tenant_id": action.tenant_id,
                    "payment_id": action.payment_id,
                    "action_id": action.action_id,
                    "idempotency_key": action.idempotency_key,
                    "status": "created",
                    "source": "postgres",
                }
            )
            _mark_action_completed(
                db,
                action=action,
                run=run,
                receipt=receipt,
                reconciled=existing_rec is not None,
                settings=settings,
            )
            return

        # External kit gateway followup execution with idempotent reconciliation
        max_attempts = 6
        for attempt in range(1, max_attempts + 1):
            if was_reclaimed or attempt > 1:
                try:
                    reconciled = gateway.reconcile_followup(
                        tenant_id=action.tenant_id,
                        idempotency_key=action.idempotency_key,
                        timeout_s=settings.call_timeout_seconds,
                    )
                    if reconciled is not None:
                        _mark_action_completed(
                            db,
                            action=action,
                            run=run,
                            receipt=reconciled,
                            reconciled=True,
                            settings=settings,
                        )
                        return
                except RateLimitError as rle:
                    time.sleep(min(rle.retry_after, 5.0))
                    continue
                except TransientToolError:
                    pass

            try:
                receipt, duration_ms = gateway.create_followup(
                    tenant_id=action.tenant_id,
                    payment_id=action.payment_id,
                    reason=reason,
                    action_id=action.action_id,
                    idempotency_key=action.idempotency_key,
                    timeout_s=settings.call_timeout_seconds,
                )
                repo.append_trace_event(
                    db,
                    run_id=action.run_id,
                    tenant_id=action.tenant_id,
                    event_type="action_execution_attempt",
                    data={
                        "action_id": action.action_id,
                        "idempotency_key": action.idempotency_key,
                        "attempt": attempt,
                        "status": "committed",
                        "duration_ms": duration_ms,
                    },
                    settings=settings,
                )
                _mark_action_completed(
                    db,
                    action=action,
                    run=run,
                    receipt=receipt,
                    reconciled=False,
                    settings=settings,
                )
                return
            except AmbiguousWriteError as awe:
                repo.append_trace_event(
                    db,
                    run_id=action.run_id,
                    tenant_id=action.tenant_id,
                    event_type="action_execution_attempt",
                    data={
                        "action_id": action.action_id,
                        "idempotency_key": action.idempotency_key,
                        "attempt": attempt,
                        "status": "ambiguous_reconciling",
                        "error": str(awe),
                    },
                    settings=settings,
                )
                db.commit()
                try:
                    reconciled = gateway.reconcile_followup(
                        tenant_id=action.tenant_id,
                        idempotency_key=action.idempotency_key,
                        timeout_s=settings.call_timeout_seconds,
                    )
                    if reconciled is not None:
                        _mark_action_completed(
                            db,
                            action=action,
                            run=run,
                            receipt=reconciled,
                            reconciled=True,
                            settings=settings,
                        )
                        return
                except (RateLimitError, TransientToolError):
                    pass
                time.sleep(min(0.5 * attempt, 3.0))
            except RateLimitError as rle:
                repo.append_trace_event(
                    db,
                    run_id=action.run_id,
                    tenant_id=action.tenant_id,
                    event_type="action_execution_attempt",
                    data={
                        "action_id": action.action_id,
                        "idempotency_key": action.idempotency_key,
                        "attempt": attempt,
                        "status": "rate_limited",
                        "retry_after_s": rle.retry_after,
                    },
                    settings=settings,
                )
                db.commit()
                time.sleep(min(rle.retry_after, 5.0))
            except NonRetryableToolError as nrte:
                _mark_action_failed(
                    db,
                    action=action,
                    run=run,
                    code=f"external_rejected_{nrte.status_code}",
                    message=nrte.detail,
                    settings=settings,
                )
                return

        _mark_action_failed(
            db,
            action=action,
            run=run,
            code="action_execution_exhausted",
            message="Followup execution exceeded maximum retry attempts.",
            settings=settings,
        )


def _mark_action_completed(
    db: Session,
    *,
    action: ProposedAction,
    run: Run | None,
    receipt: dict[str, Any],
    reconciled: bool,
    settings: Settings,
) -> None:
    now = datetime.now(timezone.utc)
    existing_rec = db.query(ActionReceipt).filter(ActionReceipt.action_id == action.action_id).one_or_none()
    if existing_rec is None:
        db.add(
            ActionReceipt(
                receipt_id=f"rec_{uuid.uuid4().hex}",
                action_id=action.action_id,
                external_receipt_id=str(receipt.get("receipt_id", action.idempotency_key)),
                status=str(receipt.get("status", "created")),
                receipt_data=receipt,
                executed_at=now,
            )
        )
    action.status = "completed"
    action.error_data = None
    action.lease_owner = None
    action.lease_expires_at = None
    action.updated_at = now

    repo = RunRepository()
    repo.append_trace_event(
        db,
        run_id=action.run_id,
        tenant_id=action.tenant_id,
        event_type="action_completed",
        data={
            "action_id": action.action_id,
            "idempotency_key": action.idempotency_key,
            "reconciled": reconciled,
            "receipt": receipt,
        },
        settings=settings,
    )
    if run is not None and run.submitted_by:
        repo.add_chat_message(
            db,
            tenant_id=action.tenant_id,
            user_id=run.submitted_by,
            run_id=action.run_id,
            sender_role="system",
            content=f"Approved follow-up executed for payment {action.payment_id}. Receipt: {receipt.get('receipt_id', action.idempotency_key)}",
            payment_id=action.payment_id,
        )
    db.commit()


def _mark_action_failed(
    db: Session,
    *,
    action: ProposedAction,
    run: Run | None,
    code: str,
    message: str,
    settings: Settings,
) -> None:
    safe_msg = redact_text(message, settings=settings, tenant_id=action.tenant_id)[:300]
    action.status = "failed"
    action.error_data = {"code": code, "message": safe_msg}
    action.lease_owner = None
    action.lease_expires_at = None
    action.updated_at = datetime.now(timezone.utc)

    repo = RunRepository()
    repo.append_trace_event(
        db,
        run_id=action.run_id,
        tenant_id=action.tenant_id,
        event_type="action_failed",
        data={"action_id": action.action_id, "code": code, "message": safe_msg},
        settings=settings,
    )
    if run is not None and run.submitted_by:
        repo.add_chat_message(
            db,
            tenant_id=action.tenant_id,
            user_id=run.submitted_by,
            run_id=action.run_id,
            sender_role="system",
            content=f"Follow-up execution failed ({code}): {safe_msg}",
            payment_id=action.payment_id,
        )
    db.commit()


def run_worker_once(
    *,
    worker_id: str,
    settings: Settings,
    rag: QdrantMultiTenantRAG,
    llm_adapter: AgentLLMAdapter,
    gateway: GatewayClient,
) -> bool:
    with get_session(settings) as db:
        with suppress_telemetry():
            act_claimed = claim_next_action(db, worker_id=worker_id, settings=settings)
        if act_claimed is not None:
            action, was_reclaimed = act_claimed
            hb_stop, hb_thread = _start_lease_heartbeat(
                table="proposed_actions",
                id_col="action_id",
                row_id=action.action_id,
                worker_id=worker_id,
                settings=settings,
            )
            try:
                with trace_span(
                    "agent.action.execute",
                    settings=settings,
                    tenant_id=action.tenant_id,
                    action_id=action.action_id,
                    payment_id=action.payment_id,
                    was_reclaimed=was_reclaimed,
                ):
                    process_action(
                        db,
                        action=action,
                        was_reclaimed=was_reclaimed,
                        settings=settings,
                        gateway=gateway,
                    )
            finally:
                hb_stop.set()
                hb_thread.join(timeout=1.0)
            return True

        with suppress_telemetry():
            job_claimed = claim_next_job(db, worker_id=worker_id, settings=settings)
        if job_claimed is not None:
            job, run, _ = job_claimed
            hb_stop, hb_thread = _start_lease_heartbeat(
                table="jobs",
                id_col="job_id",
                row_id=job.job_id,
                worker_id=worker_id,
                settings=settings,
            )
            try:
                LangGraphRunExecutor(
                    db=db,
                    run=run,
                    job=job,
                    settings=settings,
                    rag=rag,
                    llm_adapter=llm_adapter,
                    gateway=gateway,
                ).execute()
            finally:
                hb_stop.set()
                hb_thread.join(timeout=1.0)
            return True

    return False


def main() -> int:
    settings = load_settings()
    configure_logfire(settings, service_name="payment-support-worker")
    engine = init_engine(settings, pool_size=6, max_overflow=6)
    instrument_app(app=None, engine=engine)  # type: ignore[arg-type]

    worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        print(f"Worker {worker_id} received signal {signum}, shutting down...", flush=True)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    rag = QdrantMultiTenantRAG(settings)
    llm_adapter = AgentLLMAdapter(settings)
    gateway = GatewayClient(settings)

    try:
        # Ensure seeded if DB has no policy documents yet
        with suppress_telemetry():
            with get_session(settings) as db:
                if db.query(PolicyDocument).count() == 0:
                    AuthService().sync_tenants_and_auth_tokens(db, settings.data_dir)
                    PolicyService().seed_documents_from_file(db, settings.data_dir, rag)
        print(f"Worker {worker_id} ready (model={settings.llm_model})", flush=True)

        while not stop_event.is_set():
            try:
                did_work = run_worker_once(
                    worker_id=worker_id,
                    settings=settings,
                    rag=rag,
                    llm_adapter=llm_adapter,
                    gateway=gateway,
                )
                if not did_work:
                    stop_event.wait(settings.worker_poll_interval)
            except Exception as exc:
                print(
                    f"Worker loop error: {redact_text(str(exc), settings=settings)}",
                    file=sys.stderr,
                    flush=True,
                )
                stop_event.wait(1.0)
    finally:
        close_engine()
    return 0


if __name__ == "__main__":
    sys.exit(main())
