"""LangChain ChatOpenAI + fixture OpenAI-compatible adapter with Logfire spans."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

import httpx
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI

from app.backend.core.config import Settings
from app.backend.core.observability import trace_span
from app.backend.modules.agent.langchain_tools import to_openai_tool_specs
from app.backend.modules.payments.gateway_client import (
    RateLimitError,
    parse_reset_duration,
    parse_retry_after,
)


class TransientModelError(Exception):
    pass


class FatalModelError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ModelTurnResult:
    content: str | None
    tool_calls: list[dict[str, Any]]
    finish_reason: str | None
    usage: dict[str, Any]
    duration_ms: int
    raw_message: dict[str, Any]


def _dict_messages_to_langchain(messages: list[dict[str, Any]]) -> list[Any]:
    out: list[Any] = []
    for m in messages:
        role = m.get("role")
        content = m.get("content") or ""
        if role == "system":
            out.append(SystemMessage(content=content))
        elif role == "user":
            out.append(HumanMessage(content=content))
        elif role == "assistant":
            tc_list = []
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments", "{}")
                try:
                    parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    parsed_args = {}
                tc_list.append(
                    {
                        "id": tc.get("id"),
                        "name": fn.get("name"),
                        "args": parsed_args,
                    }
                )
            out.append(AIMessage(content=content, tool_calls=tc_list))
        elif role == "tool":
            out.append(ToolMessage(content=content, tool_call_id=m.get("tool_call_id", "")))
    return out


class AgentLLMAdapter:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def invoke(
        self,
        *,
        run_id: str,
        tenant_id: str,
        messages: list[dict[str, Any]],
        tools: list[StructuredTool],
        timeout_s: float,
    ) -> ModelTurnResult:
        if self._settings.is_fixture_mode:
            return self._invoke_fixture(
                run_id=run_id,
                tenant_id=tenant_id,
                messages=messages,
                tools=tools,
                timeout_s=timeout_s,
            )
        return self._invoke_langchain_openai(
            run_id=run_id,
            tenant_id=tenant_id,
            messages=messages,
            tools=tools,
            timeout_s=timeout_s,
        )

    def _invoke_fixture(
        self,
        *,
        run_id: str,
        tenant_id: str,
        messages: list[dict[str, Any]],
        tools: list[StructuredTool],
        timeout_s: float,
    ) -> ModelTurnResult:
        url = f"{self._settings.llm_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._settings.llm_model,
            "messages": messages,
            "tools": to_openai_tool_specs(tools),
            "tool_choice": "auto",
            "temperature": 0,
        }
        start = time.monotonic()
        with trace_span(
            "llm.fixture.chat_completion",
            settings=self._settings,
            tenant_id=tenant_id,
            run_id=run_id,
            model=self._settings.llm_model,
        ):
            try:
                with httpx.Client(timeout=timeout_s) as client:
                    resp = client.post(url, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                raise TransientModelError("model_timeout") from exc
            except httpx.TransportError as exc:
                raise TransientModelError(f"model_transport_error:{type(exc).__name__}") from exc

        elapsed_ms = int((time.monotonic() - start) * 1000)
        if resp.status_code == 429:
            raise RateLimitError(parse_retry_after(resp.headers.get("Retry-After")), "model_rate_limited")
        if resp.status_code >= 500:
            raise TransientModelError(f"model_http_{resp.status_code}")
        if resp.status_code != 200:
            raise FatalModelError(f"model_http_{resp.status_code}", f"Provider returned HTTP {resp.status_code}")

        try:
            body = resp.json()
            choice = body["choices"][0]
            msg = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise TransientModelError("malformed_provider_response") from exc

        tool_calls = msg.get("tool_calls") or []
        if not isinstance(tool_calls, list):
            tool_calls = []

        raw_msg: dict[str, Any] = {"role": "assistant"}
        if msg.get("content") is not None:
            raw_msg["content"] = msg["content"]
        if tool_calls:
            raw_msg["tool_calls"] = tool_calls

        return ModelTurnResult(
            content=msg.get("content"),
            tool_calls=tool_calls,
            finish_reason=choice.get("finish_reason"),
            usage=body.get("usage") if isinstance(body.get("usage"), dict) else {},
            duration_ms=elapsed_ms,
            raw_message=raw_msg,
        )

    def _invoke_langchain_openai(
        self,
        *,
        run_id: str,
        tenant_id: str,
        messages: list[dict[str, Any]],
        tools: list[StructuredTool],
        timeout_s: float,
    ) -> ModelTurnResult:
        start = time.monotonic()
        with trace_span(
            "llm.langchain.chat_openai",
            settings=self._settings,
            tenant_id=tenant_id,
            run_id=run_id,
            model=self._settings.llm_model,
        ):
            llm_kwargs: dict[str, Any] = {
                "model": self._settings.llm_model,
                "api_key": self._settings.llm_api_key,
                "base_url": self._settings.llm_base_url,
                "temperature": 0,
                "timeout": timeout_s,
                "max_retries": 0,
            }
            effort = self._settings.llm_reasoning_effort
            if not effort:
                ml = self._settings.llm_model.lower()
                if any(tag in ml for tag in ("gpt-oss", "o1", "o3", "o4", "r1")):
                    effort = "low"
            if effort and effort not in ("none", "default", "off"):
                llm_kwargs["reasoning_effort"] = effort
            llm = ChatOpenAI(**llm_kwargs).bind_tools(tools)

            lc_messages = _dict_messages_to_langchain(messages)
            try:
                ai_msg = llm.invoke(lc_messages)
            except Exception as exc:
                status_code = getattr(exc, "status_code", None)
                if status_code == 429:
                    resp = getattr(exc, "response", None)
                    headers = resp.headers if resp is not None else {}
                    candidates = [parse_retry_after(headers.get("Retry-After"), default=2.0)]
                    reset_tok = parse_reset_duration(headers.get("x-ratelimit-reset-tokens"))
                    if reset_tok is not None and reset_tok <= 30.0:
                        candidates.append(reset_tok)
                    if headers.get("x-ratelimit-remaining-requests") == "0":
                        reset_req = parse_reset_duration(headers.get("x-ratelimit-reset-requests"))
                        if reset_req is not None and reset_req <= 30.0:
                            candidates.append(reset_req)
                    ra = min(30.0, max(candidates) + 0.5)
                    raise RateLimitError(ra, "model_rate_limited") from exc
                if status_code == 400:
                    resp = getattr(exc, "response", None)
                    body_txt = (getattr(resp, "text", "") or str(exc)).lower()
                    if any(
                        tok in body_txt
                        for tok in ("tool_use_failed", "failed_generation", "json_validate_failed")
                    ):
                        raise TransientModelError("model_generation_400") from exc
                if status_code is not None and 400 <= int(status_code) < 500:
                    raise FatalModelError(f"model_http_{status_code}", f"Model rejected request ({status_code})") from exc
                raise TransientModelError(f"model_error:{type(exc).__name__}") from exc

        elapsed_ms = int((time.monotonic() - start) * 1000)
        openai_tool_calls: list[dict[str, Any]] = []
        for tc in getattr(ai_msg, "tool_calls", None) or []:
            openai_tool_calls.append(
                {
                    "id": tc.get("id") or f"call_{int(time.time()*1000)}",
                    "type": "function",
                    "function": {
                        "name": tc.get("name"),
                        "arguments": json.dumps(tc.get("args") or {}),
                    },
                }
            )
        # Also include raw invalid_tool_calls if provider returned malformed tool args
        for itc in getattr(ai_msg, "invalid_tool_calls", None) or []:
            openai_tool_calls.append(
                {
                    "id": itc.get("id") or f"call_bad_{int(time.time()*1000)}",
                    "type": "function",
                    "function": {
                        "name": itc.get("name") or "",
                        "arguments": itc.get("args") or "",
                    },
                }
            )

        content_str = ai_msg.content if isinstance(ai_msg.content, str) else json.dumps(ai_msg.content)
        raw_msg: dict[str, Any] = {"role": "assistant"}
        if content_str:
            raw_msg["content"] = content_str
        if openai_tool_calls:
            raw_msg["tool_calls"] = openai_tool_calls

        usage = {}
        if getattr(ai_msg, "usage_metadata", None):
            um = ai_msg.usage_metadata
            usage = {
                "prompt_tokens": um.get("input_tokens", 0),
                "completion_tokens": um.get("output_tokens", 0),
                "total_tokens": um.get("total_tokens", 0),
            }

        return ModelTurnResult(
            content=content_str if not openai_tool_calls else None,
            tool_calls=openai_tool_calls,
            finish_reason="tool_calls" if openai_tool_calls else "stop",
            usage=usage,
            duration_ms=elapsed_ms,
            raw_message=raw_msg,
        )
