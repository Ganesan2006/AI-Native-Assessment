"""Runs & Chat business service (idempotent admission, status, trace, chat history)."""

from __future__ import annotations

import uuid
from datetime import timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.backend.core.config import Settings
from app.backend.core.redaction import redact_value
from app.backend.core.security import AuthPrincipal
from app.backend.modules.approvals.models import ActionReceipt, ProposedAction
from app.backend.modules.runs.models import Job, Run
from app.backend.modules.runs.repository import RunRepository
from app.backend.modules.runs.validation import ValidatedRunInput


def _utc_iso(dt) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def format_action_out(action: ProposedAction | None, receipt: ActionReceipt | None = None) -> dict[str, Any] | None:
    if action is None:
        return None
    args = action.immutable_arguments or {}
    out: dict[str, Any] = {
        "action_id": action.action_id,
        "payload_hash": action.payload_hash,
        "status": action.status,
        "type": action.action_type,
        "payment_id": action.payment_id,
        "reason": args.get("reason", ""),
    }
    if action.status == "completed" and receipt is not None:
        out["receipt"] = receipt.receipt_data
    if action.error_data is not None:
        out["error"] = action.error_data
    return out


class RunService:
    def __init__(self, repo: RunRepository | None = None) -> None:
        self.repo = repo or RunRepository()

    def admit_run(
        self,
        db: Session,
        *,
        principal: AuthPrincipal,
        validated: ValidatedRunInput,
        settings: Settings,
        record_chat: bool = False,
    ) -> tuple[int, dict[str, Any], dict[str, str] | None]:
        """Admit a run durably with (tenant_id, request_id) idempotency and bounded queue."""
        existing = self.repo.get_run_by_request_id(db, principal.tenant_id, validated.request_id)
        if existing is not None:
            if existing.input_hash != validated.input_fingerprint:
                return (
                    409,
                    {"error": {"code": "idempotency_conflict", "message": "request_id already exists with different business inputs."}},
                    None,
                )
            return 200, {"run_id": existing.run_id, "status": existing.status}, None

        active_depth = db.execute(
            select(func.count()).select_from(Run).where(Run.status.in_(["queued", "running"]))
        ).scalar_one()
        if int(active_depth) >= settings.max_queue_depth:
            return (
                429,
                {"error": {"code": "queue_full", "message": "Admission queue is full; please retry shortly."}},
                {"Retry-After": "2"},
            )

        run_id = f"r_{uuid.uuid4().hex}"
        job_id = f"j_{uuid.uuid4().hex}"
        run_obj = Run(
            run_id=run_id,
            tenant_id=principal.tenant_id,
            submitted_by=principal.user_id,
            request_id=validated.request_id,
            input_hash=validated.input_fingerprint,
            user_message=validated.message,
            payment_id=validated.payment_id,
            has_payment_id=validated.has_payment_id,
            status="queued",
        )
        job_obj = Job(job_id=job_id, run_id=run_id, status="queued")

        try:
            db.add(run_obj)
            db.flush()
            db.add(job_obj)
            self.repo.record_guardrail_event(
                db,
                run_id=run_id,
                rail_type="input",
                check_name="request_schema_and_tenancy",
                decision="allow",
                reason="Validated request body, server-derived tenant, and idempotency fingerprint.",
            )
            self.repo.append_trace_event(
                db,
                run_id=run_id,
                tenant_id=principal.tenant_id,
                event_type="run_created",
                data={
                    "request_id": validated.request_id,
                    "payment_id": validated.payment_id,
                    "actor_label": principal.token_label,
                    "actor_role": principal.role,
                    "tenant_id": principal.tenant_id,
                },
                settings=settings,
            )
            if record_chat and principal.user_id:
                self.repo.add_chat_message(
                    db,
                    tenant_id=principal.tenant_id,
                    user_id=principal.user_id,
                    run_id=run_id,
                    sender_role="customer",
                    content=validated.message,
                    payment_id=validated.payment_id,
                )
            db.commit()
            return 202, {"run_id": run_id, "status": "queued"}, None
        except IntegrityError:
            db.rollback()
            winner = self.repo.get_run_by_request_id(db, principal.tenant_id, validated.request_id)
            if winner is None:
                return (
                    503,
                    {"error": {"code": "admission_unavailable", "message": "Temporary admission conflict; please retry."}},
                    {"Retry-After": "1"},
                )
            if winner.input_hash != validated.input_fingerprint:
                return (
                    409,
                    {"error": {"code": "idempotency_conflict", "message": "request_id already exists with different business inputs."}},
                    None,
                )
            return 200, {"run_id": winner.run_id, "status": winner.status}, None

    def get_run_detail(
        self, db: Session, *, tenant_id: str, run_id: str
    ) -> dict[str, Any] | None:
        run = self.repo.get_run_in_tenant(db, tenant_id, run_id)
        if run is None:
            return None
        job = self.repo.get_job_for_run(db, run_id)
        res = self.repo.get_result_for_run(db, run_id)
        action = db.execute(
            select(ProposedAction).where(
                ProposedAction.run_id == run_id,
                ProposedAction.tenant_id == tenant_id,
            )
        ).scalar_one_or_none()
        receipt = None
        if action is not None:
            receipt = db.execute(
                select(ActionReceipt).where(ActionReceipt.action_id == action.action_id)
            ).scalar_one_or_none()

        return {
            "run_id": run.run_id,
            "status": run.status,
            "result": res.result_data if (res is not None and run.status == "succeeded") else None,
            "action": format_action_out(action, receipt),
            "error": res.error_data if (res is not None and run.status == "failed") else None,
            "metrics": {
                "model_calls_used": int(job.model_call_count) if job else 0,
                "read_calls_used": int(job.read_tool_call_count) if job else 0,
                "rag_calls_used": int(job.rag_call_count) if job else 0,
                "repairs_used": int(job.repair_count) if job else 0,
                "active_ms_used": int(run.active_ms_used),
            },
        }

    def list_runs_for_principal(
        self, db: Session, *, principal: AuthPrincipal
    ) -> list[dict[str, Any]]:
        stmt = select(Run).where(Run.tenant_id == principal.tenant_id)
        if not principal.can_approve and principal.user_id is not None:
            stmt = stmt.where(Run.submitted_by == principal.user_id)
        stmt = stmt.order_by(Run.created_at.desc()).limit(50)
        runs = list(db.execute(stmt).scalars())
        out: list[dict[str, Any]] = []
        for r in runs:
            res = self.repo.get_result_for_run(db, r.run_id)
            action = db.execute(
                select(ProposedAction).where(
                    ProposedAction.run_id == r.run_id,
                    ProposedAction.tenant_id == r.tenant_id,
                )
            ).scalar_one_or_none()
            receipt = None
            if action is not None:
                receipt = db.execute(
                    select(ActionReceipt).where(ActionReceipt.action_id == action.action_id)
                ).scalar_one_or_none()
            out.append(
                {
                    "run_id": r.run_id,
                    "request_id": r.request_id,
                    "payment_id": r.payment_id,
                    "user_message": r.user_message,
                    "submitted_by": r.submitted_by,
                    "status": r.status,
                    "result": res.result_data if (res is not None and r.status == "succeeded") else None,
                    "action": format_action_out(action, receipt),
                    "error": res.error_data if (res is not None and r.status == "failed") else None,
                    "created_at": _utc_iso(r.created_at),
                }
            )
        return out

    def get_trace_events(
        self, db: Session, *, tenant_id: str, run_id: str, settings: Settings
    ) -> list[dict[str, Any]] | None:
        run = self.repo.get_run_in_tenant(db, tenant_id, run_id)
        if run is None:
            return None
        events = self.repo.list_trace_events(db, tenant_id, run_id)
        return [
            {
                "sequence": int(ev.sequence),
                "type": ev.event_type,
                "at": _utc_iso(ev.created_at),
                "data": redact_value(ev.event_data, settings=settings, tenant_id=tenant_id),
            }
            for ev in events
        ]

    def get_chat_history(
        self, db: Session, *, tenant_id: str, user_id: str
    ) -> list[dict[str, Any]]:
        msgs = self.repo.list_chat_messages(db, tenant_id=tenant_id, user_id=user_id)
        out: list[dict[str, Any]] = []
        for m in msgs:
            run_detail = None
            if m.run_id:
                run_detail = self.get_run_detail(db, tenant_id=tenant_id, run_id=m.run_id)
            out.append(
                {
                    "message_id": m.message_id,
                    "run_id": m.run_id,
                    "sender_role": m.sender_role,
                    "content": m.content,
                    "payment_id": m.payment_id,
                    "created_at": _utc_iso(m.created_at),
                    "run": run_detail,
                }
            )
        return out
