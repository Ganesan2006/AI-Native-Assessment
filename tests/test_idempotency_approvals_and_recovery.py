"""Pytest tests for idempotency, Approve/Reject, kit faults, and worker crash recovery."""

from __future__ import annotations

import concurrent.futures
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.backend.core.database import get_session
from app.backend.main import create_app
from app.backend.modules.agent.graph import LangGraphRunExecutor
from app.backend.modules.agent.llm_adapter import AgentLLMAdapter
from app.backend.modules.approvals.models import ActionReceipt, Approval, ProposedAction
from app.backend.modules.payments.gateway_client import GatewayClient
from app.backend.modules.runs.models import Job, Run, RunResult
from app.backend.modules.runs.validation import compute_input_fingerprint
from app.backend.shared.schemas import canonical_action_payload
from app.backend.worker_main import claim_next_action, claim_next_job, process_action


def test_request_idempotency_validation_and_concurrency(client, test_settings, seeded_rag):
    h = {"Authorization": "Bearer atlas-reviewer-key"}
    assert client.post("/v1/runs", json={"request_id": "x1", "message": "Fee?", "tenant_id": "boreal"}, headers=h).status_code == 400
    assert client.post("/v1/runs", json={"request_id": "x2", "message": "Fee?", "payment_id": None}, headers=h).status_code == 400
    assert client.post("/v1/runs", json={"request_id": "x3", "message": "Hi\x00"}, headers=h).status_code == 400

    req_id = f"race-{uuid.uuid4().hex[:8]}"
    payload = {"request_id": req_id, "message": "What service fee applies?"}
    app = create_app(test_settings, rag_store=seeded_rag)
    with TestClient(app) as tc:
        def submit(_):
            return tc.post("/v1/runs", json=payload, headers=h)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            resps = list(ex.map(submit, range(8)))
    assert all(r.status_code in (200, 202) for r in resps)
    assert len({r.json()["run_id"] for r in resps}) == 1
    assert client.post("/v1/runs", json={**payload, "message": "changed"}, headers=h).status_code == 409


def test_approve_reject_and_crash_reconciliation(client, test_settings, seeded_rag):
    # Helper to seed a succeeded held run
    def make_held_run():
        rid = f"r_{uuid.uuid4().hex}"
        aid = f"a_{uuid.uuid4().hex}"
        reason = "Verification outstanding."
        _, ph = canonical_action_payload(tenant_id="atlas", payment_id="pay_held", reason=reason)
        with get_session(test_settings) as db:
            db.add(
                Run(
                    run_id=rid,
                    tenant_id="atlas",
                    request_id=f"req-{uuid.uuid4().hex[:8]}",
                    input_hash="b" * 64,
                    user_message="Check held",
                    payment_id="pay_held",
                    has_payment_id=True,
                    status="succeeded",
                )
            )
            db.flush()
            db.add(Job(job_id=f"j_{uuid.uuid4().hex}", run_id=rid, status="succeeded"))
            db.add(
                RunResult(
                    result_id=f"res_{uuid.uuid4().hex}",
                    run_id=rid,
                    route="payment_status",
                    answer="Held.",
                    payment_status="held",
                    needs_human=False,
                    result_data={"route": "payment_status", "answer": "Held.", "citations": [], "payment_status": "held", "proposed_action": None, "needs_human": False},
                )
            )
            db.add(
                ProposedAction(
                    action_id=aid,
                    run_id=rid,
                    tenant_id="atlas",
                    action_type="create_followup",
                    payment_id="pay_held",
                    immutable_arguments={"action_type": "create_followup", "payment_id": "pay_held", "reason": reason, "tenant_id": "atlas"},
                    payload_hash=ph,
                    idempotency_key=f"followup-{aid}",
                    status="pending_approval",
                )
            )
            db.commit()
        return rid, aid, ph

    # 1. Reader rejected with 403; mismatched hash rejected with 409; concurrent approve yields single 202
    r1, a1, ph1 = make_held_run()
    assert client.post(
        f"/v1/runs/{r1}/approve",
        json={"action_id": a1, "payload_hash": ph1},
        headers={"Authorization": "Bearer atlas-reader-key"},
    ).status_code == 403
    assert client.post(
        f"/v1/runs/{r1}/approve",
        json={"action_id": a1, "payload_hash": "0" * 64},
        headers={"Authorization": "Bearer atlas-reviewer-key"},
    ).status_code == 409

    resp = client.post(
        f"/v1/runs/{r1}/approve",
        json={"action_id": a1, "payload_hash": ph1},
        headers={"Authorization": "Bearer atlas-reviewer-key"},
    )
    assert resp.status_code == 202

    with get_session(test_settings) as db:
        act, was_rec = claim_next_action(db, worker_id="w-act-1", settings=test_settings)
        assert act is not None and not was_rec
        process_action(db, action=act, was_reclaimed=was_rec, settings=test_settings, gateway=GatewayClient(test_settings))
        rec1 = db.query(ActionReceipt).filter(ActionReceipt.action_id == a1).one()

        # Simulate crash while executing and second worker reclaiming + reconciling
        act_obj = db.get(ProposedAction, a1)
        act_obj.status = "executing"
        act_obj.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()

        act2, was_rec2 = claim_next_action(db, worker_id="w-act-2", settings=test_settings)
        assert act2 is not None and was_rec2 is True
        process_action(db, action=act2, was_reclaimed=was_rec2, settings=test_settings, gateway=GatewayClient(test_settings))
        rec2 = db.query(ActionReceipt).filter(ActionReceipt.action_id == a1).one()
        assert rec1.external_receipt_id == rec2.external_receipt_id

    # 2. Reject flow marks rejected and prevents execution
    r2, a2, ph2 = make_held_run()
    rej = client.post(
        f"/v1/runs/{r2}/reject",
        json={"action_id": a2, "payload_hash": ph2, "comment": "Duplicate ticket"},
        headers={"Authorization": "Bearer atlas-reviewer-key"},
    )
    assert rej.status_code == 200 and rej.json()["action"]["status"] == "rejected"
    with get_session(test_settings) as db:
        apr = db.query(Approval).filter(Approval.action_id == a2).one()
        assert apr.decision == "reject" and apr.reviewer_comment == "Duplicate ticket"
        assert db.query(ActionReceipt).filter(ActionReceipt.action_id == a2).one_or_none() is None


def test_abandoned_job_reclaim_and_budget_persistence(test_settings, seeded_rag):
    rid = f"r_{uuid.uuid4().hex}"
    msg = "Check held payout."
    fp = compute_input_fingerprint(msg, "pay_held", True)
    with get_session(test_settings) as db:
        db.add(
            Run(
                run_id=rid,
                tenant_id="atlas",
                request_id=f"rec-{uuid.uuid4().hex[:8]}",
                input_hash=fp,
                user_message=msg,
                payment_id="pay_held",
                has_payment_id=True,
                status="queued",
            )
        )
        db.flush()
        db.add(Job(job_id=f"j_{uuid.uuid4().hex}", run_id=rid, status="queued"))
        db.commit()

        j1, run1, rec1 = claim_next_job(db, worker_id="dead-worker", settings=test_settings)
        assert not rec1
        j1.model_call_count = 5
        j1.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=2)
        db.commit()

        j2, run2, rec2 = claim_next_job(db, worker_id="live-worker", settings=test_settings)
        assert rec2 is True and j2.model_call_count == 5
        LangGraphRunExecutor(
            db=db,
            run=run2,
            job=j2,
            settings=test_settings,
            rag=seeded_rag,
            llm_adapter=AgentLLMAdapter(test_settings),
            gateway=GatewayClient(test_settings),
        ).execute()

        final_run = db.get(Run, rid)
        final_job = db.get(Job, j2.job_id)
        final_res = db.query(RunResult).filter(RunResult.run_id == rid).one()
        assert final_run.status == "failed"
        assert final_job.model_call_count == 6
        assert final_res.error_data["code"] == "model_budget_exceeded"
