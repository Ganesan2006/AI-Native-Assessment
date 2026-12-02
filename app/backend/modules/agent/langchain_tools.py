"""LangChain tool descriptions bound to the FastMCP server."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import StructuredTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel, ConfigDict, Field


class GetPaymentStatusSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_id: str = Field(description="The payment identifier to check.")


class ListCustomerPaymentsSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchPolicySchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(description="Search query for company policy.")
    top_k: int = Field(default=2, ge=1, le=5, description="Max active policies (1-5).")


def _noop(**kwargs: Any) -> str:
    return ""


GET_PAYMENT_STATUS_LC_TOOL = StructuredTool.from_function(
    func=_noop,
    name="get_payment_status",
    description="Check status of a payment ID for the authenticated tenant via MCP.",
    args_schema=GetPaymentStatusSchema,
)

LIST_CUSTOMER_PAYMENTS_LC_TOOL = StructuredTool.from_function(
    func=_noop,
    name="list_customer_payments",
    description="List authenticated customer's payments when no payment_id was given.",
    args_schema=ListCustomerPaymentsSchema,
)

SEARCH_POLICY_LC_TOOL = StructuredTool.from_function(
    func=_noop,
    name="search_policy",
    description="Search authenticated tenant's active policies in Qdrant via MCP.",
    args_schema=SearchPolicySchema,
)


def build_langchain_tools(*, is_fixture_mode: bool, include_customer_payments: bool) -> list[StructuredTool]:
    if is_fixture_mode:
        return [GET_PAYMENT_STATUS_LC_TOOL]
    tools: list[StructuredTool] = [GET_PAYMENT_STATUS_LC_TOOL, SEARCH_POLICY_LC_TOOL]
    if include_customer_payments:
        tools.append(LIST_CUSTOMER_PAYMENTS_LC_TOOL)
    return tools


def to_openai_tool_specs(tools: list[StructuredTool]) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for t in tools:
        spec = convert_to_openai_tool(t)
        params = spec.get("function", {}).get("parameters", {})
        if isinstance(params, dict):
            params["additionalProperties"] = False
        specs.append(spec)
    return specs
