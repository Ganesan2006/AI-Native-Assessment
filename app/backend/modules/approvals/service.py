"""Approvals service for Approve, Reject, and Admin Approval Queue."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.backend.core.config import Settings
from app.backend.core.security import AuthPrincipal
from app.backend.modules.approvals.models import Approval
from app.backend.modules.approvals.repository import ApprovalRepository
from app.backend.modules.runs.repository import RunRepository
from app.backend.modules.runs.service import format_action_out


class ApprovalService:
    def __init__(
        self,
        repo: ApprovalRepository | None = None,
        run_repo: RunRepository | None = None,
    ) -> None:
        self.repo = repo or ApprovalRepository()
        self.run_repo = run_repo or RunRepository()

    def decide_action(
        self,
        db: Session,
        *,
        run_id: str,
        principal: AuthPrincipal,
        req_action_id: str,
        req_payload_hash: str,
        decision: str,  # "approve" | "reject"
        comment: str,
        settings: Settings,
    ) -> tuple[int, dict[str, Any]]:
        run = self.run_repo.get_run_in_tenant(db, principal.tenant_id, run_id)
        if run is None:
            return 404, {"error": {"code": "not_found", "message": "Run not found."}}

        if not principal.can_approve:
            return 403, {"error": {"code": "forbidden", "message": "Only a same-tenant reviewer or admin can approve or reject actions."}}

        action = self.repo.get_action_for_run(db, principal.tenant_id, run_id, for_update=True)
        if action is None:
            return 409, {"error": {"code": "no_approvable_action", "message": "No proposed action exists for this run."}}

        if run.status != "succeeded":
            return 409, {"error": {"code": "run_not_succeeded", "message": "Cannot decide action on a non-succeeded run."}}

        if action.action_id != req_action_id or action.payload_hash != req_payload_hash:
            return 409, {"error": {"code": "approval_mismatch", "message": "Provided action_id or payload_hash does not match stored proposal."}}

        res = self.run_repo.get_result_for_run(db, run_id)
        if action.action_type != "create_followup" or res is None or res.payment_status != "held":
            return 409, {"error": {"code": "ineligible_action", "message": "Action is not eligible for execution."}}

        now = datetime.now(timezone.utc)
        if decision == "approve":
            if action.status == "pending_approval":
                action.status = "approved"
                action.updated_at = now
                self.repo.add_approval(
                    db,
                    Approval(
                        approval_id=f"apr_{uuid.uuid4().hex}",
                        action_id=action.action_id,
                        reviewer_id=principal.user_id,
                        reviewer_label=principal.token_label,
                        decision="approve",
                        reviewer_comment=comment,
                        decided_at=now,
                    ),
                )
                self.run_repo.append_trace_event(
                    db,
                    run_id=run_id,
                    tenant_id=principal.tenant_id,
                    event_type="action_approved",
                    data={
                        "action_id": action.action_id,
                        "payload_hash": action.payload_hash,
                        "idempotency_key": action.idempotency_key,
                        "actor_label": principal.token_label,
                        "actor_role": principal.role,
                    },
                    settings=settings,
                )
                db.commit()
                return 202, {"run_id": run_id, "action": format_action_out(action)}

            if action.status in ("approved", "executing", "completed"):
                receipt = self.repo.get_receipt_for_action(db, action.action_id)
                db.commit()
                return 200, {"run_id": run_id, "action": format_action_out(action, receipt)}

            db.commit()
            return 409, {"error": {"code": "action_terminal_conflict", "message": f"Action is already in status '{action.status}'."}}

        # Reject path (from Diagram 4: Admin Decision -> Reject -> Mark Rejected)
        if action.status == "pending_approval":
            action.status = "rejected"
            action.updated_at = now
            self.repo.add_approval(
                db,
                Approval(
                    approval_id=f"apr_{uuid.uuid4().hex}",
                    action_id=action.action_id,
                    reviewer_id=principal.user_id,
                    reviewer_label=principal.token_label,
                    decision="reject",
                    reviewer_comment=comment,
                    decided_at=now,
                ),
            )
            self.run_repo.append_trace_event(
                db,
                run_id=run_id,
                tenant_id=principal.tenant_id,
                event_type="action_rejected",
                data={
                    "action_id": action.action_id,
                    "payload_hash": action.payload_hash,
                    "actor_label": principal.token_label,
                    "actor_role": principal.role,
                    "comment": comment,
                },
                settings=settings,
            )
            if run.submitted_by:
                self.run_repo.add_chat_message(
                    db,
                    tenant_id=principal.tenant_id,
                    user_id=run.submitted_by,
                    run_id=run_id,
                    sender_role="system",
                    content=f"Follow-up proposal {action.action_id} for payment {action.payment_id} was rejected by reviewer.",
                    payment_id=action.payment_id,
                )
            db.commit()
            return 200, {"run_id": run_id, "action": format_action_out(action)}

        if action.status == "rejected":
            db.commit()
            return 200, {"run_id": run_id, "action": format_action_out(action)}

        db.commit()
        return 409, {"error": {"code": "action_already_decided", "message": f"Cannot reject action in status '{action.status}'."}}
