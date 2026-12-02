"""Approvals database repository."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backend.modules.approvals.models import ActionReceipt, Approval, ProposedAction


class ApprovalRepository:
    def get_action_for_run(
        self, db: Session, tenant_id: str, run_id: str, for_update: bool = False
    ) -> ProposedAction | None:
        stmt = select(ProposedAction).where(
            ProposedAction.run_id == run_id,
            ProposedAction.tenant_id == tenant_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return db.execute(stmt).scalar_one_or_none()

    def get_receipt_for_action(self, db: Session, action_id: str) -> ActionReceipt | None:
        return db.execute(
            select(ActionReceipt).where(ActionReceipt.action_id == action_id)
        ).scalar_one_or_none()

    def list_actions_for_tenant(self, db: Session, tenant_id: str) -> list[tuple[ProposedAction, ActionReceipt | None]]:
        stmt = (
            select(ProposedAction, ActionReceipt)
            .outerjoin(ActionReceipt, ActionReceipt.action_id == ProposedAction.action_id)
            .where(ProposedAction.tenant_id == tenant_id)
            .order_by(ProposedAction.created_at.desc())
            .limit(100)
        )
        return list(db.execute(stmt).all())

    def add_approval(self, db: Session, approval: Approval) -> None:
        db.add(approval)
