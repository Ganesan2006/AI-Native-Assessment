# AI Tools Used & Verification (`AI_USAGE.md`)

## AI Tools Used

- **Antigravity coding assistant**: Used to design and build the modular `app/backend/` layered architecture, SQLAlchemy + Alembic schema (`alembic/`), Qdrant multi-tenant RAG, FastMCP + LangChain + LangGraph agentic workflow, Pydantic Logfire instrumentation, Atomic `app/frontend/`, and `pytest` suite.
- **`modern-web-guidance` skill**: Consulted (`forms`, `dialog`, `security`, `validate-input-after-interaction`, `tabs`, `responsive-table`) before writing `app/frontend/`.

## Key Bugs Caught & Fixed During Development

1. **Duplicate `trace_events` Sequence Numbers (`uq_trace_run_seq`)**:
   - *Bug*: With SQLAlchemy `autoflush=False`, calling `append_trace_event` multiple times inside a single transaction (`output_validation`, `action_proposed`, `run_completed`) read the same `MAX(sequence)` from PostgreSQL and raised `UniqueViolation`.
   - *Fix*: Added `db.flush()` inside `RunRepository.append_trace_event` so each sequential trace event is flushed within the active transaction before the next `MAX(sequence)` query.
2. **FastMCP Exception Wrapping Bypassing `RateLimitError` Retries**:
   - *Bug*: Raising `RateLimitError` inside `@mcp.tool() get_payment_status` caused `fastmcp.Client.call_tool` to wrap it in `fastmcp.exceptions.ToolError`, bypassing the LangGraph retry handler on `read_fault=rate_limit_once`.
   - *Fix*: Handled `RateLimitError`, `TransientToolError`, and `NonRetryableToolError` inside the MCP tool boundary and returned structured error dicts so `LangGraphRunExecutor` honors `Retry-After` and persists `read_tool_call_count` cleanly.
3. **SQLAlchemy Unit-of-Work Flush Ordering in Tests**:
   - *Bug*: Adding `Run` and `Job` in the same session without `db.flush()` caused `ForeignKeyViolation` in three tests due to mapper flush order when no ORM `relationship()` was declared.
   - *Fix*: Added `db.flush()` after parent `Run` creation in both services and test setup.
4. **Qdrant Host Port Conflict**:
   - *Bug*: Host port `6333` was already bound by an unrelated local container; bound Compose `qdrant` service to `${QDRANT_HOST_PORT:-6335}:6333` while services communicate over `http://qdrant:6333`.

## Verification Performed

- Ran `alembic upgrade head` on container boot and inside isolated `assessment_ai_test` database.
- Ran `make seed` (4 auth tokens, 12 documents, Qdrant `atlas=6, boreal=6`).
- Ran `make test` (`pytest -v /app/tests`): **15/15 passed**.
- Ran `python3 kit/check_core.py`: **14/14 passed**.
- Ran `python3 kit/evaluate.py` (fixture mode): **16/16** dev and **12/12** audit passed.
- Ran `python3 kit/load.py --count 100 --concurrency 10`: **100/100** `202` (`p95_ack_ms=572.95`), 100% drained.
- Executed live `docker compose kill -s SIGKILL worker` drill: reclaimed and completed in **21.19s** (`< 30s`).
