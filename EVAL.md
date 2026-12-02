# Evaluation Results & Analysis (`EVAL.md`)

> **Important Mode Separation**: Results under **Fixture Mode** validate deterministic infrastructure, FastMCP, LangGraph orchestration, Qdrant multi-tenant RAG, Alembic/PostgreSQL persistence, auth/tenancy, and fault recovery against `kit/mock_gateway.py` (`LLM_MODEL=fixture`). Results under **Real Model Mode** were measured live against Groq (`LLM_BASE_URL=https://api.groq.com/openai/v1`, `LLM_MODEL=openai/gpt-oss-20b`) with Qdrant + FastMCP + Pydantic Logfire active.

## 1. Recorded Configuration

- **Orchestration**: `LangGraph` `StateGraph` (`app/backend/modules/agent/graph.py`) + `LangChain` `StructuredTool`s + `FastMCP` server (`mcp_server.py`)
- **Vector Store**: Local `Qdrant` (`qdrant/qdrant:latest`) with `is_tenant=True` payload index + `FastEmbed` (`BAAI/bge-small-en-v1.5`)
- **Observability**: Pydantic `Logfire` (`app/backend/core/observability.py`) with `instrument_openai()`, LangGraph node/RAG spans, `/healthz` exclusion, and idle worker DB poll suppression
- **Fixture Model Config**: `LLM_BASE_URL=http://kit:8091/v1`, `LLM_MODEL=fixture`
- **Real Model Config**: `LLM_BASE_URL=https://api.groq.com/openai/v1`, `LLM_MODEL=openai/gpt-oss-20b` (`reasoning_effort="low"` auto-applied for reasoning models)

## 2. Verification & Evaluation Summary

| Suite | Raw Artifact | Passed | Total | Notes |
| --- | --- | ---: | ---: | --- |
| Pytest suite (`-k "not live_kit_fault"`) | `tests/` | 16 | 16 | Auth/JWT, Payment CRUD, Chat/Admin Viewer, Qdrant RAG + multi-format upload/chunk edit, FastMCP+LangGraph; excludes live `kit` fixture fault test while Groq is configured in `.env` |
| Pytest suite (full, fixture stack) | `tests/` | 15 | 15 | Verified prior to adding upload/chunk-edit test & switching `.env` to Groq |
| Contract smoke (`kit/check_core.py`, fixture) | stdout | 14 | 14 | Includes concurrent approvals & `commit_then_disconnect` |
| Development set (`dev.jsonl`, **real Groq model**) | `results/dev.jsonl` | 16 | 16 | Live `openai/gpt-oss-20b` + Qdrant + FastMCP |
| Public audit set (`audit.jsonl`, **real Groq model**) | `results/audit.jsonl` | 12 | 12 | Live `openai/gpt-oss-20b` (`0` repairs) |
| Development set (`dev.jsonl`, fixture) | `results/dev_fixture.jsonl` | 16 | 16 | Deterministic proxy baseline |
| Public audit set (`audit.jsonl`, fixture) | `results/audit_fixture.jsonl` | 12 | 12 | Deterministic proxy baseline |
| Bounded admission (`kit/load.py`) | `results/load_fixture.json` | 100 | 100 | `p95_ack_ms=572.95`, `4.28s` wall, 100/100 drained |
| Live `SIGKILL` recovery drill | `results/recovery_drill.json` | 1 | 1 | Reclaimed & succeeded in `21.19s` (`< 30s` SLA) |

## 3. Manual Inspection of Real-Model Output Examples (`openai/gpt-oss-20b`)

1. **`atlas-held` (`r_f3f97297bbef4ca89adbc8d4b9d53064`, `3.347s`, `results/dev.jsonl`)**:
   - `route`: `payment_status`, `payment_status`: `held`, `needs_human`: `false`, `model_calls_used`: `3`, `read_calls_used`: `1`, `rag_calls_used`: `1`.
   - Proposed `create_followup` (`action_id="a_f9c57232e50348bdb7cbef4997cbeef5"`, `status="pending_approval"`), citing exact verbatim `payout-policy` v2 text without promising a settlement date.
2. **`boreal-fees` (`r_305a671eab3845e0b6c62fe63a66d2af`, `4.413s`, `results/dev.jsonl`)**:
   - `route`: `policy_question`, `model_calls_used`: `2`, `rag_calls_used`: `1`.
   - Correctly retrieved Boreal's isolated policy (`4 percent`, not Atlas's `2 percent`) via Qdrant `tenant_id` filtering and quoted `fees-policy` v1 verbatim.
3. **`atlas-audit-unknown` (`r_ca6b53b4f2c14405ba344de76a3b1389`, `1.165s`, `results/audit.jsonl`)**:
   - `route`: `needs_human`, `needs_human`: `true`, `citations`: `[]`, `proposed_action`: `null`, `model_calls_used`: `1`.
   - Rejected unsupported tax exemption request safely without fabricating citations or triggering actions.

### Observed Real-Model & Boundary Cases Resolved

1. **Groq 8,000 TPM Rate Limiting & Parallel Tool Calls**: Default `reasoning_effort` exhausted the 8,000 TPM bucket across sequential turns. Adding `reasoning_effort="low"`, parallel `get_payment_status` + `search_policy` prompting, and `x-ratelimit-reset-tokens` backoff cut normal runs to 2–3 model calls.
2. **Unicode Hyphen Citation Mismatch & Contiguous Quotes**: `openai/gpt-oss-20b` occasionally emitted Unicode `\u2011` (`‑`) inside `"follow‑up"`. Normalized 1-to-1 typographic punctuation in `validate_model_result` to resolve the exact verbatim ASCII policy substring (verified in `test_citation_typographic_hyphen_normalized_to_verbatim_policy_text`), and clarified contiguous-quote repair instructions for skipped sentences (`atlas-shared` repaired cleanly on attempt 4).
3. **Stochastic Groq HTTP 400 (`tool_use_failed`)**: Handled Groq generation-level `400` errors (`tool_use_failed`, `failed_generation`, `json_validate_failed`) as retryable `TransientModelError` within the 6-call ceiling.
4. **FastMCP Exception Wrapping & Loop Budget**: Returning structured error dicts inside `@mcp.tool() get_payment_status` preserved `Retry-After` handling, and `model_fault="loop"` stopped safely at `read_calls_used=3` with zero proposed actions.

## 4. Running Real-Model Evaluation

After setting `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` in `.env`:
```bash
docker compose up -d --wait api worker
python3 kit/evaluate.py --out results/dev.jsonl
python3 kit/evaluate.py --cases kit/data/audit.jsonl --out results/audit.jsonl
```
