"""Pytest tests for FastMCP protocol tools, LangChain schemas, and LangGraph agentic RAG execution."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer

from app.backend.core.database import get_session
from app.backend.modules.agent.graph import LangGraphRunExecutor
from app.backend.modules.agent.llm_adapter import AgentLLMAdapter
from app.backend.modules.agent.mcp_server import MCPExecutionContext, invoke_mcp_tool
from app.backend.modules.approvals.models import ProposedAction
from app.backend.modules.auth.service import AuthService
from app.backend.modules.payments.gateway_client import GatewayClient
from app.backend.modules.payments.models import Payment
from app.backend.modules.runs.models import ChatMessage, Job, Run, RunCitation, RunResult, ToolCall
from app.backend.modules.runs.validation import validate_model_result, validate_tool_call
from app.backend.worker_main import claim_next_job


def test_fastmcp_protocol_reads_postgres_payment_and_qdrant_rag(test_settings, seeded_rag):
    with get_session(test_settings) as db:
        user, _ = AuthService().repo.create_user(
            db,
            email="mcpcust@atlas.ex",
            display_name="MCP Cust",
            password_hash="x",
            role="customer",
            tenant_id="atlas",
        )
        db.add(
            Payment(
                payment_id="pay_mcp_01",
                tenant_id="atlas",
                customer_user_id=user.user_id,
                customer_name="MCP Cust",
                purpose="Transportation",
                for_who_user_id=user.user_id,
                for_who_name="MCP Cust",
                description="Fleet settlement held for invoice match.",
                status="held",
            )
        )
        db.commit()

        ctx = MCPExecutionContext(
            db=db,
            settings=test_settings,
            rag=seeded_rag,
            gateway=GatewayClient(test_settings),
            tenant_id="atlas",
            user_id=user.user_id,
            run_id="r_mcp_test",
            timeout_s=5.0,
        )
        p_res = invoke_mcp_tool(ctx, "get_payment_status", {"payment_id": "pay_mcp_01"})
        assert p_res["status"] == "held" and p_res["source"] == "postgres"

        list_res = invoke_mcp_tool(ctx, "list_customer_payments", {})
        assert len(list_res["payments"]) == 1 and list_res["payments"][0]["payment_id"] == "pay_mcp_01"

        rag_res = invoke_mcp_tool(ctx, "search_policy", {"query": "held payment followup", "top_k": 2})
        assert any(d["document_id"] == "payout-policy" for d in rag_res["active_policies"])

        # Cross-tenant context must NOT see pay_mcp_01
        boreal_ctx = replace(ctx, tenant_id="boreal", user_id=None)
        b_res = invoke_mcp_tool(boreal_ctx, "get_payment_status", {"payment_id": "pay_mcp_01"})
        assert b_res["status"] == "missing"


def test_langchain_tool_guardrails():
    assert validate_tool_call(
        tool_name="create_followup",
        raw_arguments={"payment_id": "pay_held"},
        requested_payment_id="pay_held",
        allow_search_policy=True,
    )[1].startswith("unauthorized_tool")
    assert validate_tool_call(
        tool_name="get_payment_status",
        raw_arguments={"payment_id": "pay_held", "tenant_id": "boreal"},
        requested_payment_id="pay_held",
        allow_search_policy=True,
    )[1].startswith("unauthorized_tool_arguments")


def test_langgraph_agentic_rag_via_langchain_and_fastmcp(test_settings, seeded_rag):
    observed_requests: list[dict] = []

    class _OpenAICompatServer(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            observed_requests.append(body)
            messages = body["messages"]
            tool_msgs = [m for m in messages if m.get("role") == "tool"]

            if not tool_msgs:
                reply = {
                    "id": "chatcmpl-lg-1",
                    "object": "chat.completion",
                    "model": "real-compat-model",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_pay_1",
                                        "type": "function",
                                        "function": {
                                            "name": "list_customer_payments",
                                            "arguments": "{}",
                                        },
                                    },
                                    {
                                        "id": "call_rag_1",
                                        "type": "function",
                                        "function": {
                                            "name": "search_policy",
                                            "arguments": json.dumps({"query": "held verification followup", "top_k": 2}),
                                        },
                                    },
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 110, "completion_tokens": 35, "total_tokens": 145},
                }
            else:
                pay_data = json.loads(tool_msgs[0]["content"])
                pid = pay_data["payments"][0]["payment_id"]
                rag_data = json.loads(tool_msgs[1]["content"])
                doc = next(d for d in rag_data["active_policies"] if d["document_id"] == "payout-policy")
                final_obj = {
                    "route": "payment_status",
                    "answer": f"Your payment {pid} is held awaiting verification. I have proposed a follow-up for admin approval.",
                    "citations": [
                        {
                            "document_id": doc["document_id"],
                            "version": doc["version"],
                            "quote": "Held means verification is outstanding; do not promise a settlement date.",
                        }
                    ],
                    "payment_status": "held",
                    "proposed_action": {
                        "type": "create_followup",
                        "payment_id": pid,
                        "reason": "Verification is outstanding.",
                    },
                    "needs_human": False,
                }
                reply = {
                    "id": "chatcmpl-lg-2",
                    "object": "chat.completion",
                    "model": "real-compat-model",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": json.dumps(final_obj)},
                        }
                    ],
                    "usage": {"prompt_tokens": 200, "completion_tokens": 70, "total_tokens": 270},
                }

            raw = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = HTTPServer(("127.0.0.1", 0), _OpenAICompatServer)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        real_cfg = replace(
            test_settings,
            llm_base_url=f"http://127.0.0.1:{port}/v1",
            llm_api_key="test-key",
            llm_model="gpt-4o-mini-compat",
        )
        run_id = f"r_{uuid.uuid4().hex}"
        with get_session(real_cfg) as db:
            cust, _ = AuthService().repo.create_user(
                db,
                email="chatcust@atlas.ex",
                display_name="Chat Customer",
                password_hash="x",
                role="customer",
                tenant_id="atlas",
            )
            db.add(
                Payment(
                    payment_id="pay_staff_99",
                    tenant_id="atlas",
                    customer_user_id=cust.user_id,
                    customer_name="Chat Customer",
                    purpose="Staffing",
                    for_who_user_id=cust.user_id,
                    for_who_name="Chat Customer",
                    description="Staffing payout held.",
                    status="held",
                )
            )
            db.add(
                Run(
                    run_id=run_id,
                    tenant_id="atlas",
                    submitted_by=cust.user_id,
                    request_id=f"req-{uuid.uuid4().hex[:8]}",
                    input_hash="a" * 64,
                    user_message="Please check my staffing payment.",
                    payment_id=None,
                    has_payment_id=False,
                    status="queued",
                )
            )
            db.flush()
            db.add(Job(job_id=f"j_{uuid.uuid4().hex}", run_id=run_id, status="queued"))
            db.commit()

            claimed = claim_next_job(db, worker_id="w-lg-1", settings=real_cfg)
            assert claimed is not None
            job, run, _ = claimed
            LangGraphRunExecutor(
                db=db,
                run=run,
                job=job,
                settings=real_cfg,
                rag=seeded_rag,
                llm_adapter=AgentLLMAdapter(real_cfg),
                gateway=GatewayClient(real_cfg),
            ).execute()

            res = db.query(RunResult).filter(RunResult.run_id == run_id).one()
            cits = db.query(RunCitation).filter(RunCitation.run_id == run_id).all()
            tcs = db.query(ToolCall).filter(ToolCall.run_id == run_id).all()
            act = db.query(ProposedAction).filter(ProposedAction.run_id == run_id).one()
            msgs = db.query(ChatMessage).filter(ChatMessage.run_id == run_id).all()

            assert res.payment_status == "held"
            assert len(cits) == 1
            assert {tc.tool_name for tc in tcs} == {"list_customer_payments", "search_policy"}
            assert act.payment_id == "pay_staff_99" and act.status == "pending_approval"
            assert any(m.sender_role == "agent" for m in msgs)
            tool_names = {t["function"]["name"] for t in observed_requests[0]["tools"]}
            assert tool_names == {"get_payment_status", "list_customer_payments", "search_policy"}
    finally:
        server.shutdown()
        server.server_close()


def test_citation_typographic_hyphen_normalized_to_verbatim_policy_text():
    active_docs = {
        ("payout-policy", 2): {
            "document_id": "payout-policy",
            "version": 2,
            "text": "Held means verification is outstanding. Never create a follow-up for a paid or missing payment.",
        }
    }
    raw_ok = json.dumps(
        {
            "route": "policy_question",
            "answer": "Verified against payout policy.",
            "citations": [
                {
                    "document_id": "payout-policy",
                    "version": 2,
                    "quote": "Never create a follow\u2011up for a paid or missing payment.",
                }
            ],
            "payment_status": None,
            "proposed_action": None,
            "needs_human": False,
        }
    )
    cleaned, errors, _ = validate_model_result(
        raw_content=raw_ok,
        tenant_id="atlas",
        requested_payment_id=None,
        observed_payment_status=None,
        observed_payment_id=None,
        active_policy_docs=active_docs,
    )
    assert errors == [] and cleaned is not None
    assert cleaned["citations"][0]["quote"] == "Never create a follow-up for a paid or missing payment."

    raw_bad = raw_ok.replace("Never create a follow\\u2011up for a paid or missing payment.", "Paraphrased nonexistent policy text.")
    cleaned_bad, errors_bad, _ = validate_model_result(
        raw_content=raw_bad,
        tenant_id="atlas",
        requested_payment_id=None,
        observed_payment_status=None,
        observed_payment_id=None,
        active_policy_docs=active_docs,
    )
    assert cleaned_bad is None
    assert "citation_0_quote_not_exact_substring" in errors_bad
