"""Runs, jobs, trace events, citations, guardrails, and chat repository."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.backend.core.config import Settings
from app.backend.core.redaction import redact_value
from app.backend.modules.auth.models import TenantMembership, User
from app.backend.modules.runs.models import (
    ChatMessage,
    GuardrailEvent,
    Job,
    ModelAttempt,
    Run,
    RunCitation,
    RunResult,
    ToolCall,
    TraceEvent,
)


class RunRepository:
    def append_trace_event(
        self,
        db: Session,
        *,
        run_id: str,
        tenant_id: str,
        event_type: str,
        data: dict[str, Any],
        settings: Settings | None = None,
    ) -> int:
        safe_data = redact_value(data, settings=settings, tenant_id=tenant_id)
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:rid))"), {"rid": run_id})
        max_seq = db.execute(
            select(func.coalesce(func.max(TraceEvent.sequence), 0)).where(TraceEvent.run_id == run_id)
        ).scalar_one()
        seq = int(max_seq) + 1
        db.add(
            TraceEvent(
                event_id=f"ev_{uuid.uuid4().hex}",
                run_id=run_id,
                tenant_id=tenant_id,
                sequence=seq,
                event_type=event_type,
                event_data=safe_data,
            )
        )
        db.flush()
        return seq

    def record_guardrail_event(
        self,
        db: Session,
        *,
        run_id: str,
        rail_type: str,
        check_name: str,
        decision: str,
        reason: str,
    ) -> None:
        db.add(
            GuardrailEvent(
                guardrail_event_id=f"gr_{uuid.uuid4().hex}",
                run_id=run_id,
                rail_type=rail_type,
                check_name=check_name,
                decision=decision,
                reason=reason[:1000],
            )
        )

    def record_model_attempt(
        self,
        db: Session,
        *,
        run_id: str,
        attempt_number: int,
        model_name: str,
        status: str,
        request_metadata: dict[str, Any],
        response_metadata: dict[str, Any],
        error_code: str | None = None,
    ) -> None:
        db.add(
            ModelAttempt(
                attempt_id=f"ma_{uuid.uuid4().hex}",
                run_id=run_id,
                attempt_number=attempt_number,
                model_name=model_name,
                status=status,
                request_metadata=request_metadata,
                response_metadata=response_metadata,
                error_code=error_code,
            )
        )

    def record_tool_call(
        self,
        db: Session,
        *,
        run_id: str,
        tool_name: str,
        payment_id: str | None,
        status: str,
        validated_arguments: dict[str, Any],
        result_data: dict[str, Any],
    ) -> None:
        db.add(
            ToolCall(
                tool_call_id=f"tc_{uuid.uuid4().hex}",
                run_id=run_id,
                tool_name=tool_name,
                payment_id=payment_id,
                status=status,
                validated_arguments=validated_arguments,
                result_data=result_data,
            )
        )

    def record_citations(
        self,
        db: Session,
        *,
        run_id: str,
        tenant_id: str,
        citations: list[dict[str, Any]],
    ) -> None:
        for c in citations:
            db.add(
                RunCitation(
                    citation_id=f"cit_{uuid.uuid4().hex}",
                    run_id=run_id,
                    tenant_id=tenant_id,
                    document_id=str(c["document_id"]),
                    document_version=int(c["version"]),
                    exact_quote=str(c["quote"]),
                )
            )

    def add_chat_message(
        self,
        db: Session,
        *,
        tenant_id: str,
        user_id: str | None,
        run_id: str | None,
        sender_role: str,
        content: str,
        payment_id: str | None = None,
    ) -> ChatMessage:
        msg = ChatMessage(
            message_id=f"msg_{uuid.uuid4().hex}",
            tenant_id=tenant_id,
            user_id=user_id,
            run_id=run_id,
            sender_role=sender_role,
            content=content,
            payment_id=payment_id,
        )
        db.add(msg)
        return msg

    def get_run_in_tenant(self, db: Session, tenant_id: str, run_id: str) -> Run | None:
        return db.execute(
            select(Run).where(Run.run_id == run_id, Run.tenant_id == tenant_id)
        ).scalar_one_or_none()

    def get_run_by_request_id(self, db: Session, tenant_id: str, request_id: str) -> Run | None:
        return db.execute(
            select(Run).where(Run.tenant_id == tenant_id, Run.request_id == request_id)
        ).scalar_one_or_none()

    def get_job_for_run(self, db: Session, run_id: str) -> Job | None:
        return db.execute(select(Job).where(Job.run_id == run_id)).scalar_one_or_none()

    def get_result_for_run(self, db: Session, run_id: str) -> RunResult | None:
        return db.execute(select(RunResult).where(RunResult.run_id == run_id)).scalar_one_or_none()

    def list_trace_events(self, db: Session, tenant_id: str, run_id: str) -> list[TraceEvent]:
        return list(
            db.execute(
                select(TraceEvent)
                .where(TraceEvent.tenant_id == tenant_id, TraceEvent.run_id == run_id)
                .order_by(TraceEvent.sequence.asc())
            ).scalars()
        )

    def list_chat_customers_for_tenant(self, db: Session, tenant_id: str) -> list[User]:
        # Customers in this tenant who have chatted OR all active customers in tenant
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

    def list_chat_messages(
        self, db: Session, *, tenant_id: str, user_id: str
    ) -> list[ChatMessage]:
        return list(
            db.execute(
                select(ChatMessage)
                .where(ChatMessage.tenant_id == tenant_id, ChatMessage.user_id == user_id)
                .order_by(ChatMessage.created_at.asc())
            ).scalars()
        )
