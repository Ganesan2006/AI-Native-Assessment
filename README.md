# Multi-Tenant AI Payment Support & Governance Application

A secure, durable, multi-tenant AI payment-support application built with **FastAPI**, **SQLAlchemy + Alembic**, **PostgreSQL**, **Qdrant (multi-tenant RAG)**, **FastMCP**, **LangChain**, **LangGraph**, **PyJWT**, **Pydantic Logfire**, and an **Atomic Design** HTML/CSS/JS frontend.

## Architecture Layout

```text
app/
├── backend/                     # Modular (Feature-Based) Layered Architecture
│   ├── core/                    # Config, SQLAlchemy engine, PBKDF2 + PyJWT security, Logfire, redaction
│   ├── shared/                  # Enums, canonical SHA-256 payload hashing
│   ├── modules/
│   │   ├── auth/                # Customer signup/login, CLI admin creation, JWT & local assessment tokens
│   │   ├── policies/            # Policy documents/chunks + Qdrant multi-tenant vector RAG (is_tenant=True)
│   │   ├── payments/            # Admin Payment CRUD + external kit gateway adapter
│   │   ├── runs/                # Runs, Jobs, Checkpoints, GuardrailEvents, Citations, Traces, ChatMessages
│   │   ├── approvals/           # ProposedActions, Approve/Reject decisions, ActionReceipts
│   │   └── agent/               # FastMCP server (mcp_server.py), LangChain tools, LangGraph StateGraph
│   ├── main.py                  # FastAPI entrypoint & static Atomic frontend mount
│   ├── worker_main.py           # Durable worker claiming jobs/actions with 10s leases
│   └── cli.py                   # CLI commands: `seed` and `create-admin`
└── frontend/                    # Atomic Design UI (HTML + CSS + ES modules)
    ├── index.html
    ├── styles/main.css
    └── src/
        ├── atoms/               # dom, button, badge, input validation
        ├── molecules/           # formField, citationCard, chatMessage, approvalCard
        ├── organisms/           # authPanel, chatPanel, paymentCrudPanel, adminConversationsPanel, adminApprovalsPanel, adminPoliciesPanel
        ├── templates/           # dashboardLayout (Admin Dashboard vs Customer Dashboard)
        └── pages/app.js         # Session & router controller
alembic/                         # Alembic database migrations (0001_initial_schema)
tests/                           # Comprehensive pytest suite
```

## Key Security & Reliability Guarantees

- **Multi-Tenant Auth & RBAC**: Customers sign up and log in with PBKDF2-HMAC-SHA256 encoded passwords and receive HS256 **JWT** sessions; Admins are provisioned via CLI (`create-admin`). Fixed local assessment tokens (`auth.json`) are supported via SHA-256 hashes in `auth_tokens`. Cross-tenant access returns `404`; unauthorized role actions return `403`.
- **Qdrant Multi-Tenant RAG & Policy Management**: Uses Qdrant collection `policy_chunks` with `KeywordIndexParams(type="keyword", is_tenant=True)` on `tenant_id`, mandatory `Filter` on `(tenant_id, status="active", authority="policy")`, `FastEmbed` (`BAAI/bge-small-en-v1.5`), and PostgreSQL truth verification. Admins can upload `.pdf`, `.doc`, `.docx`, `.md`, `.txt`, and `.json` policy files, view every RAG chunk entry (`GET /v1/policies/entries`), edit documents or individual RAG entries inline with immediate Qdrant re-indexing, and delete entries.
- **FastMCP + LangChain + LangGraph**: Tools (`get_payment_status`, `list_customer_payments`, `search_policy`) are registered under FastMCP (`mcp_server.py`), described with LangChain Pydantic `StructuredTool`s, and orchestrated via a durable LangGraph `StateGraph`.
- **Observability (Logfire)**: FastAPI (with `/healthz` excluded), OpenAI/ChatOpenAI (`logfire.instrument_openai()`), HTTPX, SQLAlchemy, LangGraph nodes (`agent.langgraph.run`, `agent.node.*`), Qdrant RAG (`agent.rag.qdrant_search`), and FastMCP tool calls emit structured Logfire spans with automatic token/secret/marker scrubbing and suppressed idle worker DB polling.
- **Human-in-the-Loop & Idempotency**: Held payments propose `create_followup` with canonical SHA-256 `payload_hash`; only same-tenant admins/reviewers can approve or reject. Worker executes approved follow-ups with stable `Idempotency-Key` and reconciles ambiguous responses.
- **Bounded Execution & Recovery**: Max 6 model calls, 3 payment reads, 1 repair, 10s call timeout, and 60s active deadline persisted in `jobs`; abandoned jobs reclaim within ~10–22s (`< 30s` SLA).

## Setup & Commands

```bash
cp .env.example .env
# Edit .env to set real LLM_BASE_URL, LLM_API_KEY, LLM_MODEL,
# optional LLM_REASONING_EFFORT (auto "low" for gpt-oss/o-series),
# LOGFIRE_TOKEN, LOGFIRE_SEND_TO_LOGFIRE (true|false|if-token-present), and LOGFIRE_SERVICE_NAME.

docker compose up -d --build --wait
make seed
make create-admin   # Create an Admin user interactively (or pass CLI flags below)
docker compose exec -T api pytest -v -k "not live_kit_fault" /app/tests
```

Non-interactive Admin creation:
```bash
docker compose exec -T api python -m app.backend.cli create-admin \
  --email admin@atlas.local --name "Atlas Admin" --tenant atlas --password "StrongPassword123"
```

Open `http://localhost:8090/ui` to access the Login/Sign-up page, Customer Chat Frame, Admin Payment CRUD page, Admin Read-Only Customer Conversation Viewer, Policy Manager, and Approval/Trace Queue.

## Machine & Effort Disclosure

- **Host Machine**: Linux, 12 CPU threads, 15 GiB RAM, 52 GiB free NVMe disk, NVIDIA GeForce RTX 3050 6 GB.
- **Status**: All services (`db`, `qdrant`, `kit`, `api`, `worker`), Alembic migrations, `make seed`, `pytest -k "not live_kit_fault"` (**16/16** passed), `kit/check_core.py` (14/14 fixture mode), live `SIGKILL` recovery (21.19s), and real-model Groq `openai/gpt-oss-20b` evaluations (`results/dev.jsonl` **16/16**, `results/audit.jsonl` **12/12**) are verified.
