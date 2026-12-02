# Failure & Recovery Evidence Log (`RECOVERY_LOG.md`)

## 1. Live Worker `SIGKILL` Crash Recovery (< 30s)

Executed against the live Docker Compose stack (`db`, `qdrant`, `kit`, `api`, `worker`) with `read_fault="timeout_once"` so the worker was actively processing `pay_held` when killed (`results/recovery_drill.json`):

- **Run ID**: `r_b7835cdc447c4f389bcbf88e1f37e059`
- **Action**: `docker compose kill -s SIGKILL worker` while `status == "running"`, followed by `docker compose start worker`.
- **Reclaim Trace Event**: `sequence=5`, `type="run_reclaimed"`, `at="2026-12-02T03:53:54.189484Z"`, `attempt=2`, `reclaimed=true`.
- **Completion**: `status="succeeded"` in **`21.19 seconds`** from `SIGKILL` (within the 30-second recovery SLA, even including the 10-second simulated read timeout!).

## 2. Ambiguous External Write Reconciliation (`commit_then_disconnect`)

Verified via `python3 kit/check_core.py` (12 concurrent approval retries under `write_fault="commit_then_disconnect"`):
- Worker reconciled committed receipt via `GET /v1/followups/{idempotency_key}?tenant_id=atlas`, recorded `ActionReceipt`, marked `status="completed"`, and `kit` audit confirmed **exactly 1** external receipt.

## 3. Fault-Injection Pytest Evidence (`tests/test_kit_faults_live.py` & `tests/test_idempotency_approvals_and_recovery.py`)

Verified via `make test` (`15/15` passed):
- `model_fault=invalid_json_once`: Repaired on attempt 2 (`repair_count=1`), `status="succeeded"`.
- `model_fault=rate_limit_once`: Honoured `Retry-After` header, `status="succeeded"`.
- `model_fault=unknown_tool`: Rejected `create_followup`, logged `GuardrailEvent` + `tool_call_rejected`, recovered cleanly.
- `model_fault=foreign_tenant`: Rejected unauthorized `tenant_id` argument, prevented cross-tenant lookup.
- `model_fault=loop`: Terminated safely at `read_tool_call_count=3`, `status="failed"`, zero actions created.
- `read_fault=rate_limit_once` & `read_fault=timeout_once`: Handled inside FastMCP + LangGraph retry loop within 60s deadline.
- `test_abandoned_job_reclaim_and_budget_persistence`: Verified abandoned `jobs` with `model_call_count=5` reclaim cleanly and fail at `model_budget_exceeded` on call 6 without infinite looping.
