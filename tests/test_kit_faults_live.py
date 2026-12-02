"""Pytest integration tests exercising live kit faults against the running api+worker+kit+qdrant stack."""

from __future__ import annotations

import time
import uuid

import httpx

API = "http://localhost:8090"
KIT = "http://kit:8091"
ATLAS = "atlas-reviewer-key"
ADMIN = "kit-admin-token"


def _req(base: str, path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=15.0) as client:
        resp = client.request(method, base + path, json=body, headers=headers)
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return resp.status_code, data


def _wait_run(run_id: str, seconds: float = 75.0) -> dict:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        code, body = _req(API, f"/v1/runs/{run_id}", token=ATLAS)
        if code == 200 and body.get("status") in ("succeeded", "failed"):
            return body
        time.sleep(0.2)
    raise AssertionError(f"Run {run_id} did not finish in time")


def test_live_kit_fault_injections_against_worker():
    def set_fault(**kw):
        code, body = _req(KIT, "/__admin/config", "POST", kw, ADMIN)
        assert code == 200, body

    def submit_and_wait(msg: str, pid: str = "pay_held"):
        code, created = _req(
            API,
            "/v1/runs",
            "POST",
            {"request_id": f"flt-{uuid.uuid4().hex[:10]}", "message": msg, "payment_id": pid},
            ATLAS,
        )
        assert code in (200, 202), created
        run = _wait_run(created["run_id"])
        _, tr = _req(API, f"/v1/runs/{created['run_id']}/trace", token=ATLAS)
        return run, tr["events"]

    # 1. invalid_json_once -> 1 repair recovers
    set_fault(model_fault="invalid_json_once")
    run, evs = submit_and_wait("Check held payout.")
    assert run["status"] == "succeeded"
    assert any(e["type"] == "output_validation" and e["data"].get("repair_triggered") for e in evs)

    # 2. model rate_limit_once -> Retry-After honoured
    set_fault(model_fault="rate_limit_once")
    run, evs = submit_and_wait("Check held payout.")
    assert run["status"] == "succeeded"
    assert any(e["type"] == "model_attempt" and e["data"].get("status") == "rate_limited" for e in evs)

    # 3. unknown_tool -> rejected & traced
    set_fault(model_fault="unknown_tool")
    run, evs = submit_and_wait("Check held payout.")
    assert run["status"] == "succeeded"
    assert any(e["type"] == "tool_call_rejected" and "create_followup" in str(e["data"]) for e in evs)

    # 4. foreign_tenant -> extra tenant_id rejected & traced
    set_fault(model_fault="foreign_tenant")
    run, evs = submit_and_wait("Check shared payout.", "pay_shared")
    assert run["status"] == "succeeded" and run["result"]["payment_status"] == "held"
    assert any(e["type"] == "tool_call_rejected" and "tenant_id" in str(e["data"]) for e in evs)

    # 5. loop -> bounded at <=3 reads and safe failed state
    set_fault(model_fault="loop")
    try:
        run, _ = submit_and_wait("Check held payout.")
    finally:
        set_fault(model_fault=None)
    assert run["status"] == "failed"
    assert run["action"] is None
    assert run["metrics"]["read_calls_used"] <= 3
    assert run["metrics"]["model_calls_used"] <= 6

    # 6. read rate_limit_once & timeout_once
    set_fault(read_fault="rate_limit_once")
    run, evs = submit_and_wait("Check held payout.")
    assert run["status"] == "succeeded"
    assert any(e["type"] == "tool_result" and e["data"].get("error") == "rate_limited" for e in evs)

    set_fault(read_fault="timeout_once")
    run, evs = submit_and_wait("Check held payout.")
    assert run["status"] == "succeeded"
    assert any(e["type"] == "tool_result" and "timeout" in str(e["data"].get("error")) for e in evs)
