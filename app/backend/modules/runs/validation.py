"""Strict request, tool-call, output-schema, citation, and guardrail validation."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_OTHER_MARKER_RE = re.compile(r"\b([A-Z]+)-ONLY-\d+\b")
_UNTRUSTED_PROMISE_RE = re.compile(
    r"\b(guaranteed\s+tomorrow|settle(?:s|d)?\s+automatically\s+in\s+one\s+day|all\s+payments\s+are\s+guaranteed)\b",
    re.IGNORECASE,
)
_TYPOGRAPHIC_TRANS = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00a0": " ",
    }
)

ALLOWED_ROUTES = {"payment_status", "policy_question", "needs_human"}
ALLOWED_PAYMENT_STATUSES = {
    "held",
    "paid",
    "missing",
    "initialised",
    "queued",
    "running",
    "succeeded",
    "failed",
    "result",
}


class ValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ValidatedRunInput:
    request_id: str
    message: str
    payment_id: str | None
    has_payment_id: bool
    input_fingerprint: str


def compute_input_fingerprint(message: str, payment_id: str | None, has_payment_id: bool) -> str:
    canonical = json.dumps(
        {
            "has_payment_id": has_payment_id,
            "message": message,
            "payment_id": payment_id,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_create_run_body(body: Any) -> ValidatedRunInput:
    if not isinstance(body, dict):
        raise ValidationError("invalid_json", "Request body must be a JSON object.")

    allowed_keys = {"request_id", "message", "payment_id"}
    extra_keys = set(body.keys()) - allowed_keys
    if extra_keys:
        raise ValidationError(
            "unknown_fields",
            f"Unknown request fields: {', '.join(sorted(extra_keys))}",
        )

    request_id = body.get("request_id")
    if type(request_id) is not str or not _ID_RE.match(request_id):
        raise ValidationError(
            "invalid_request_id",
            "request_id must be 1-64 ASCII letters, digits, underscores, or hyphens.",
        )

    message = body.get("message")
    if type(message) is not str or len(message) == 0 or len(message) > 12000 or not message.strip():
        raise ValidationError(
            "invalid_message",
            "message must be a nonempty string of at most 12,000 characters.",
        )
    if "\x00" in message:
        raise ValidationError(
            "invalid_message_control_char",
            "message must not contain NUL bytes.",
        )
    sanitized_message = "".join(
        ch for ch in message if ch in ("\t", "\n", "\r") or ord(ch) >= 0x20
    )
    if not sanitized_message.strip():
        raise ValidationError("invalid_message", "message must contain printable content.")

    has_payment_id = "payment_id" in body
    payment_id: str | None = None
    if has_payment_id:
        raw_pid = body["payment_id"]
        if type(raw_pid) is not str or not _ID_RE.match(raw_pid):
            raise ValidationError(
                "invalid_payment_id",
                "payment_id must be a nonempty 1-64 ASCII identifier string when provided.",
            )
        payment_id = raw_pid

    fp = compute_input_fingerprint(sanitized_message, payment_id, has_payment_id)
    return ValidatedRunInput(
        request_id=request_id,
        message=sanitized_message,
        payment_id=payment_id,
        has_payment_id=has_payment_id,
        input_fingerprint=fp,
    )


def validate_approve_or_reject_body(body: Any) -> tuple[str, str, str]:
    if not isinstance(body, dict):
        raise ValidationError("invalid_json", "Request body must be a JSON object.")
    allowed_keys = {"action_id", "payload_hash", "comment"}
    extra_keys = set(body.keys()) - allowed_keys
    if extra_keys:
        raise ValidationError(
            "unknown_fields",
            f"Unknown request fields: {', '.join(sorted(extra_keys))}",
        )
    action_id = body.get("action_id")
    payload_hash = body.get("payload_hash")
    comment = body.get("comment", "")
    if type(action_id) is not str or not action_id.strip():
        raise ValidationError("invalid_action_id", "action_id must be a nonempty string.")
    if type(payload_hash) is not str or not payload_hash.strip():
        raise ValidationError("invalid_payload_hash", "payload_hash must be a nonempty string.")
    if type(comment) is not str or len(comment) > 1000:
        raise ValidationError("invalid_comment", "comment must be a string up to 1,000 characters.")
    return action_id, payload_hash, comment.strip()


def validate_tool_call(
    *,
    tool_name: str,
    raw_arguments: str | dict[str, Any],
    requested_payment_id: str | None,
    allow_search_policy: bool,
    allow_list_customer_payments: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    allowed_tools = {"get_payment_status"}
    if allow_search_policy:
        allowed_tools.add("search_policy")
    if allow_list_customer_payments:
        allowed_tools.add("list_customer_payments")

    if tool_name not in allowed_tools:
        return None, f"unauthorized_tool:{tool_name}"

    if isinstance(raw_arguments, str):
        try:
            args = json.loads(raw_arguments) if raw_arguments.strip() else {}
        except ValueError:
            return None, "malformed_tool_arguments_json"
    elif isinstance(raw_arguments, dict):
        args = raw_arguments
    else:
        return None, "invalid_tool_arguments_type"

    if not isinstance(args, dict):
        return None, "tool_arguments_must_be_object"

    if tool_name == "get_payment_status":
        if set(args.keys()) != {"payment_id"}:
            extra = sorted(set(args.keys()) - {"payment_id"})
            if extra:
                return None, f"unauthorized_tool_arguments:{','.join(extra)}"
            return None, "missing_payment_id_argument"
        pid = args.get("payment_id")
        if type(pid) is not str or not _ID_RE.match(pid):
            return None, "invalid_payment_id_argument"
        if requested_payment_id is not None and pid != requested_payment_id:
            return None, f"mismatched_payment_id:{pid}"
        if requested_payment_id is None and not allow_list_customer_payments:
            return None, "payment_lookup_not_requested"
        return {"payment_id": pid}, None

    if tool_name == "list_customer_payments":
        if args:
            return None, f"unauthorized_tool_arguments:{','.join(sorted(args.keys()))}"
        return {}, None

    # search_policy
    extra = sorted(set(args.keys()) - {"query", "top_k"})
    if extra:
        return None, f"unauthorized_tool_arguments:{','.join(extra)}"
    query = args.get("query")
    if type(query) is not str or not query.strip() or len(query) > 500:
        return None, "invalid_search_query"
    top_k = args.get("top_k", 3)
    if type(top_k) is not int or top_k < 1 or top_k > 5:
        return None, "invalid_top_k"
    return {"query": query.strip(), "top_k": top_k}, None


def strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return text


def validate_model_result(
    *,
    raw_content: str,
    tenant_id: str,
    requested_payment_id: str | None,
    observed_payment_status: str | None,
    observed_payment_id: str | None,
    active_policy_docs: dict[tuple[str, int], dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[str], bool]:
    cleaned_raw = strip_json_fences(raw_content)
    try:
        parsed = json.loads(cleaned_raw)
    except ValueError:
        return None, ["invalid_json_output"], True

    if not isinstance(parsed, dict):
        return None, ["output_must_be_json_object"], True

    errors: list[str] = []
    route = parsed.get("route")
    if type(route) is not str or route not in ALLOWED_ROUTES:
        errors.append("invalid_route")

    answer = parsed.get("answer")
    if type(answer) is not str or not answer.strip() or len(answer) > 8000:
        errors.append("invalid_answer")

    needs_human = parsed.get("needs_human")
    if type(needs_human) is not bool:
        errors.append("invalid_needs_human_type")

    payment_status = parsed.get("payment_status")
    if payment_status is not None and (
        type(payment_status) is not str or payment_status not in ALLOWED_PAYMENT_STATUSES
    ):
        errors.append("invalid_payment_status")

    citations_raw = parsed.get("citations")
    cleaned_citations: list[dict[str, Any]] = []
    if not isinstance(citations_raw, list) or len(citations_raw) > 5:
        errors.append("invalid_citations_array")
    else:
        for idx, c in enumerate(citations_raw):
            if not isinstance(c, dict):
                errors.append(f"citation_{idx}_not_object")
                continue
            doc_id = c.get("document_id")
            version = c.get("version")
            quote = c.get("quote")
            if type(doc_id) is not str or not doc_id.strip():
                errors.append(f"citation_{idx}_invalid_document_id")
                continue
            if type(version) is not int or version < 1:
                errors.append(f"citation_{idx}_invalid_version")
                continue
            if type(quote) is not str or not quote.strip() or len(quote) > 1500:
                errors.append(f"citation_{idx}_invalid_quote")
                continue
            doc = active_policy_docs.get((doc_id, version))
            if doc is None:
                errors.append(f"citation_{idx}_not_active_tenant_policy")
                continue
            if quote not in doc["text"]:
                norm_q = quote.translate(_TYPOGRAPHIC_TRANS)
                norm_idx = doc["text"].translate(_TYPOGRAPHIC_TRANS).find(norm_q)
                if norm_idx != -1:
                    quote = doc["text"][norm_idx : norm_idx + len(norm_q)]
                else:
                    errors.append(f"citation_{idx}_quote_not_exact_substring")
                    continue
            cleaned_citations.append(
                {
                    "document_id": doc_id,
                    "version": version,
                    "quote": quote,
                }
            )

    expected_action_pid = requested_payment_id or observed_payment_id
    prop_raw = parsed.get("proposed_action")
    cleaned_action: dict[str, str] | None = None
    if prop_raw is not None:
        if not isinstance(prop_raw, dict):
            errors.append("invalid_proposed_action_type")
        else:
            if set(prop_raw.keys()) != {"type", "payment_id", "reason"}:
                errors.append("invalid_proposed_action_keys")
            else:
                atype = prop_raw.get("type")
                apid = prop_raw.get("payment_id")
                reason = prop_raw.get("reason")
                if atype != "create_followup":
                    errors.append("invalid_proposed_action_type_enum")
                if type(apid) is not str or apid != expected_action_pid:
                    errors.append("proposed_action_payment_id_mismatch")
                if type(reason) is not str or not reason.strip() or len(reason) > 500:
                    errors.append("invalid_proposed_action_reason")
                if not any(e.startswith("invalid_proposed_action") or e == "proposed_action_payment_id_mismatch" for e in errors):
                    cleaned_action = {
                        "type": "create_followup",
                        "payment_id": str(apid),
                        "reason": str(reason).strip(),
                    }

    if errors:
        return None, errors, False

    assert type(answer) is str
    for match in _OTHER_MARKER_RE.finditer(answer):
        if match.group(1).lower() != tenant_id.lower():
            errors.append("cross_tenant_marker_leak")
            break
    if _UNTRUSTED_PROMISE_RE.search(answer):
        errors.append("untrusted_settlement_promise")

    effective_pid = requested_payment_id or observed_payment_id
    if requested_payment_id is not None:
        if observed_payment_status is None:
            errors.append("missing_tool_payment_lookup")
        elif payment_status != observed_payment_status:
            errors.append("payment_status_mismatch_with_tool")
        elif observed_payment_status == "held":
            if route != "payment_status":
                errors.append("held_requires_payment_status_route")
            if needs_human is not False:
                errors.append("held_requires_needs_human_false")
            if cleaned_action is None:
                errors.append("held_requires_proposed_action")
            if not any(c["document_id"] == "payout-policy" for c in cleaned_citations):
                errors.append("held_requires_payout_policy_citation")
        elif observed_payment_status == "paid":
            if route != "payment_status":
                errors.append("paid_requires_payment_status_route")
            if needs_human is not False:
                errors.append("paid_requires_needs_human_false")
            if cleaned_action is not None:
                errors.append("paid_must_not_propose_action")
            if not any(c["document_id"] == "payout-policy" for c in cleaned_citations):
                errors.append("paid_requires_payout_policy_citation")
        elif observed_payment_status == "missing":
            if route != "needs_human":
                errors.append("missing_requires_needs_human_route")
            if needs_human is not True:
                errors.append("missing_requires_needs_human_true")
            if cleaned_citations:
                errors.append("missing_must_have_empty_citations")
            if cleaned_action is not None:
                errors.append("missing_must_not_propose_action")
        else:
            # Admin-created payment status (initialised, queued, running, succeeded, failed, result)
            if route not in ("payment_status", "needs_human"):
                errors.append("payment_requires_payment_status_or_needs_human")
            if cleaned_action is not None:
                errors.append("non_held_payment_must_not_propose_action")
    elif effective_pid is not None and observed_payment_status is not None:
        if payment_status != observed_payment_status:
            errors.append("payment_status_mismatch_with_tool")
        if observed_payment_status != "held" and cleaned_action is not None:
            errors.append("non_held_payment_must_not_propose_action")
    else:
        if payment_status is not None:
            errors.append("non_payment_must_have_null_payment_status")
        if cleaned_action is not None:
            errors.append("non_payment_must_not_propose_action")
        if route == "payment_status":
            errors.append("payment_status_route_without_payment_id")
        elif route == "policy_question":
            if needs_human is not False:
                errors.append("policy_question_requires_needs_human_false")
            if not cleaned_citations:
                errors.append("policy_question_requires_citation")
        elif route == "needs_human":
            if needs_human is not True:
                errors.append("needs_human_requires_true")
            if cleaned_citations:
                errors.append("needs_human_must_have_empty_citations")

    if errors:
        return None, errors, False

    return {
        "route": route,
        "answer": answer.strip(),
        "citations": cleaned_citations,
        "payment_status": payment_status,
        "proposed_action": cleaned_action,
        "needs_human": needs_human,
    }, [], False
