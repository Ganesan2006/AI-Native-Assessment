# System Design & Scaling to 1M Requests/Day (`DESIGN.md`)

## Traffic & Peak Assumptions

One million requests per day averages ~11.6 requests/second (RPS). Customer support traffic is bursty during payout windows; assuming a 10x peak-to-average burst factor yields **~116 RPS peak admission**. Roughly 60% require payment tool lookups plus policy RAG (2–3 model calls, 1 FastMCP payment read, 1–2 Qdrant searches), while 40% are policy or unsupported queries (1–2 model calls, 1 Qdrant search).

## Model Concurrency & Token Cost Arithmetic

At 116 RPS peak with an average of 2.0 LangGraph model calls/run and 1.5s p50 LLM latency:
- Concurrent in-flight model requests at peak = `116 * 2.0 * 1.5 = 348` concurrent LLM calls (requiring ~500 async worker slots to absorb retries and `429` backpressure).
- Assuming ~1,400 input tokens and ~220 output tokens per run (including LangChain tool definitions and retrieved policy chunks): `1M * 1,400 = 1.4B` input tokens/day and `220M` output tokens/day. At illustrative small-model pricing (\$0.15/1M input, \$0.60/1M output), baseline daily model cost is `\$210 + \$132 = \$342/day` before retries. A single provider key's RPM/TPM limits will throttle well below 348 concurrent calls without multi-provider load balancing or dedicated local vLLM replicas.

## What Breaks First & Queue/DB Bottlenecks

1. **Synchronous Worker Throughput**: `worker_main.py` currently runs synchronous `httpx` and `asyncio.run` per FastMCP call inside a single thread per container. At 116 RPS with 1.5–3s LLM calls, you would need ~350–400 OS worker processes/containers.
2. **PostgreSQL Lock & Write Amplification**: Polling `jobs` via `FOR UPDATE SKIP LOCKED` every 200ms across hundreds of workers, combined with `pg_advisory_xact_lock` + `MAX(sequence)+1` inserts per `trace_events` row and `ModelAttempt`/`ToolCall` audit rows, saturates primary DB IOPS and connection limits around 60–100 RPS.
3. **Single-Node Qdrant & FastEmbed CPU**: Embedding queries on CPU inside each worker adds ~15–25ms CPU overhead and contention under heavy concurrency, while single-node Qdrant becomes a network/CPU hotspot without shard replication.

## Metrics to Watch

- **Admission & Queue**: `POST /v1/runs` p95/p99 latency, `429` queue-full rate, queued `jobs` depth, and queue wait duration (`started_at - created_at`).
- **Execution & Budgets**: Active run p95 duration, `model_call_count` / `read_tool_call_count` distributions, `429` retry rate, and `run_reclaimed` rate (lease-loss signal).
- **Storage & Vector**: PostgreSQL connection pool wait, `trace_events` write latency, Qdrant p99 `query_points` latency.
- **AI Safety & Cost**: Logfire trace error rate, `guardrail_events` rejection rate, citation failure rate, and per-tenant token spend.

## Next Architectural Changes

1. **Async LangGraph + Persistent FastMCP Pool**: Convert `worker_main.py` and `LangGraphRunExecutor` to `asyncio` (`ainvoke`, `httpx.AsyncClient`, async `psycopg`) so each worker container handles 100+ concurrent runs with a persistent FastMCP `Client` session.
2. **Database Scaling**: Add PgBouncer connection pooling, partition `runs` and `trace_events` by `created_at`, and buffer per-run trace sequence increments in memory before bulk-flushing per LangGraph superstep.
3. **Qdrant Sharding & Tenant Quotas**: Scale Qdrant with tenant-keyed custom sharding and read replicas, batch/cache query embeddings, and add per-tenant admission rate limits (`429 Retry-After`) so noisy tenants cannot starve others.
