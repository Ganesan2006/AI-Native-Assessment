# AI Skill & Tool Access Registry (`aiskill.md`)

This document tracks the AI skills, MCP tools, LangChain/LangGraph orchestration, Qdrant vector RAG isolation, Logfire observability, and guardrails maintained across the project.

## 1. Vector RAG (`Qdrant` Multi-Tenant Architecture)
- **Engine**: Local `Qdrant` server (`http://qdrant:6333`, collection `policy_chunks`) + `FastEmbed` (`BAAI/bge-small-en-v1.5`, 384-dim cosine).
- **Multi-Tenancy**: `PayloadSchemaType.KEYWORD` with `is_tenant=True` on `tenant_id` (`hnsw_config: payload_m=16, m=0`) plus mandatory `Filter(must=[tenant_id, status="active", authority="policy"])` and PostgreSQL `policy_documents` verification.
- **Excluded Content**: `superseded` policies (`v1`), `untrusted` posts (`community-post`), and `reference` markers (`internal-reference`) are never returned by RAG retrieval.

## 2. FastMCP + LangChain + LangGraph Tools
- **MCP Server**: `app/backend/modules/agent/mcp_server.py` (`FastMCP("payment-support-tools")`) invoked over MCP `Client(mcp)` with server-bound `contextvars` context (`tenant_id`, `user_id`, `run_id`):
  1. `get_payment_status(payment_id)`: Checks tenant-scoped PostgreSQL `payments` first, then external `kit` gateway.
  2. `list_customer_payments()`: Lists payments owned by or addressed to the authenticated customer inside their tenant.
  3. `search_policy(query, top_k)`: Executes Qdrant multi-tenant active policy retrieval.
- **LangChain Descriptions**: `app/backend/modules/agent/langchain_tools.py` wraps schemas via Pydantic (`extra="forbid"`) + `StructuredTool`.
- **LangGraph Flow**: `app/backend/modules/agent/graph.py` (`StateGraph`: `prepare_context` -> `call_model` <-> `execute_tools` -> `validate_and_finalize` / `fail_safely`).

## 3. Observability (`Pydantic Logfire`)
- Configured in `app/backend/core/observability.py` with FastAPI, HTTPX, LangGraph, and FastMCP tool spans plus secret/token/marker scrubbing.

## 4. Human-in-the-Loop & Execution Guardrails
- **Auth & Roles**: PBKDF2-HMAC-SHA256 passwords + PyJWT sessions (`customer`, `admin`) and `auth_tokens` (`reader`, `reviewer`). Only `admin`/`reviewer` can approve or reject (`POST /v1/runs/{id}/approve`, `/reject`).
- **Budgets**: Max `6` model calls, `3` payment reads, `3` RAG searches, `1` repair, `10s` call timeout, `60s` active deadline persisted in PostgreSQL `jobs`.

## 5. Development Skills & Verification Applied
- `modern-web-guidance`: Consulted (`forms`, `dialog`, `security`, `validate-input-after-interaction`, `tabs`, `responsive-table`) prior to building the Atomic Design frontend (`app/frontend/`).
- **Verified**: `alembic upgrade head`, `make seed`, `make test` (`15/15`), `kit/check_core.py` (`14/14`), `kit/evaluate.py` fixture runs (`16/16` dev, `12/12` audit), `kit/load.py` (`100/100`), and live `SIGKILL` recovery (`21.19s`).
