"""FastMCP server exposing ordered, tenant-scoped tools under the MCP protocol."""

from __future__ import annotations

import asyncio
import contextvars
from dataclasses import dataclass
from typing import Any

from fastmcp import Client, FastMCP
from sqlalchemy.orm import Session

from app.backend.core.config import Settings
from app.backend.core.observability import trace_span
from app.backend.modules.payments.gateway_client import (
    GatewayClient,
    NonRetryableToolError,
    RateLimitError,
    TransientToolError,
)
from app.backend.modules.payments.repository import PaymentRepository
from app.backend.modules.policies.rag_qdrant import QdrantMultiTenantRAG


@dataclass
class MCPExecutionContext:
    db: Session
    settings: Settings
    rag: QdrantMultiTenantRAG
    gateway: GatewayClient
    tenant_id: str
    user_id: str | None
    run_id: str
    timeout_s: float


_MCP_CTX: contextvars.ContextVar[MCPExecutionContext | None] = contextvars.ContextVar(
    "mcp_execution_context", default=None
)

mcp = FastMCP("payment-support-tools")


def _require_ctx() -> MCPExecutionContext:
    ctx = _MCP_CTX.get()
    if ctx is None:
        raise RuntimeError("MCP execution context is not bound.")
    return ctx


@mcp.tool()
def get_payment_status(payment_id: str) -> dict[str, Any]:
    """Look up the authoritative status of a payment_id within the authenticated tenant."""
    ctx = _require_ctx()
    with trace_span(
        "mcp.tool.get_payment_status",
        settings=ctx.settings,
        tenant_id=ctx.tenant_id,
        run_id=ctx.run_id,
        payment_id=payment_id,
    ):
        # 1. Check Admin-managed PostgreSQL payments scoped to authenticated tenant
        pg_payment = PaymentRepository().get_in_tenant(ctx.db, ctx.tenant_id, payment_id)
        if pg_payment is not None:
            return {
                "tenant_id": pg_payment.tenant_id,
                "payment_id": pg_payment.payment_id,
                "status": pg_payment.status,
                "purpose": pg_payment.purpose,
                "customer_name": pg_payment.customer_name,
                "for_who_name": pg_payment.for_who_name,
                "description": pg_payment.description,
                "source": "postgres",
                "duration_ms": 1,
            }

        # 2. Fallback to external kit payment gateway with server-injected tenant_id
        try:
            status, duration_ms = ctx.gateway.get_payment_status(
                tenant_id=ctx.tenant_id,
                payment_id=payment_id,
                timeout_s=ctx.timeout_s,
            )
            return {
                "tenant_id": ctx.tenant_id,
                "payment_id": payment_id,
                "status": status,
                "source": "gateway",
                "duration_ms": duration_ms,
            }
        except RateLimitError as rle:
            return {
                "error": "rate_limited",
                "retry_after_s": rle.retry_after,
            }
        except TransientToolError as tte:
            return {
                "error": "transient_error",
                "detail": str(tte),
            }
        except NonRetryableToolError as nrte:
            return {
                "error": "non_retryable",
                "status_code": nrte.status_code,
                "detail": nrte.detail,
            }


@mcp.tool()
def list_customer_payments() -> dict[str, Any]:
    """List payments belonging strictly to the authenticated customer within their tenant."""
    ctx = _require_ctx()
    with trace_span(
        "mcp.tool.list_customer_payments",
        settings=ctx.settings,
        tenant_id=ctx.tenant_id,
        run_id=ctx.run_id,
    ):
        if not ctx.user_id:
            return {"tenant_id": ctx.tenant_id, "payments": []}
        rows = PaymentRepository().list_for_customer(ctx.db, ctx.tenant_id, ctx.user_id)
        return {
            "tenant_id": ctx.tenant_id,
            "payments": [
                {
                    "payment_id": p.payment_id,
                    "status": p.status,
                    "purpose": p.purpose,
                    "customer_name": p.customer_name,
                    "for_who_name": p.for_who_name,
                    "description": p.description,
                }
                for p in rows
            ],
        }


@mcp.tool()
def search_policy(query: str, top_k: int = 3) -> dict[str, Any]:
    """Search active company policy documents in Qdrant strictly scoped to the authenticated tenant."""
    ctx = _require_ctx()
    with trace_span(
        "mcp.tool.search_policy",
        settings=ctx.settings,
        tenant_id=ctx.tenant_id,
        run_id=ctx.run_id,
        query=query[:120],
        top_k=top_k,
    ):
        hits = ctx.rag.search_active_policies(
            ctx.db,
            tenant_id=ctx.tenant_id,
            query=query,
            top_k=top_k,
        )
        return {
            "tenant_id": ctx.tenant_id,
            "active_policies": [
                {
                    "document_id": h.document_id,
                    "version": h.version,
                    "title": h.title,
                    "text": h.text,
                    "score": h.score,
                }
                for h in hits
            ],
        }


async def _async_call_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async with Client(mcp) as client:
        result = await client.call_tool(tool_name, arguments)
        if getattr(result, "structured_content", None) is not None:
            return dict(result.structured_content)
        if getattr(result, "data", None) is not None and isinstance(result.data, dict):
            return dict(result.data)
        # Fallback: parse JSON text content from MCP CallToolResult
        import json

        for item in getattr(result, "content", []) or []:
            txt = getattr(item, "text", None)
            if txt:
                return json.loads(txt)
        return {}


def invoke_mcp_tool(
    ctx: MCPExecutionContext,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Invoke a FastMCP tool over the MCP Client protocol with bound server-side tenant context."""
    token = _MCP_CTX.set(ctx)
    try:
        return asyncio.run(_async_call_mcp_tool(tool_name, arguments))
    finally:
        _MCP_CTX.reset(token)
