"""Deterministic guardrails for the Google ADK agents.

The LLM agents choose which tool to call next, but these callbacks bound what
that choice can do:

* the orchestrator may only call the agents of the requested operation, in
  the documented order, and always forwards the canonical request; and
* a specialist agent may only use its tools on the run_id it was asked to
  process, within a fixed tool-call budget.
"""
import json
from typing import Any

from google.genai import types

from app.guardrails.events import record_rai_event
from app.guardrails.policy import guardrails_enabled, section

GUARDRAIL_KEY = "guardrail"
TOOL_BUDGET_KEY = "temp:rai_tool_budget"

INVOICE_OPERATIONS: dict[str, tuple[str, ...]] = {
    "process_invoice": (
        "extraction_agent",
        "translation_agent",
        "validation_agent",
        "reporting_agent",
        "indexing_agent",
    ),
    "revalidate_invoice": ("validation_agent", "reporting_agent", "indexing_agent"),
}
CHAT_OPERATIONS = ("chat", "chat_history", "chat_threads")
OPERATION_PLANS: dict[str, tuple[str, ...]] = {
    **INVOICE_OPERATIONS,
    **{operation: ("rag_agent",) for operation in CHAT_OPERATIONS},
}
REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "process_invoice": ("run_id",),
    "revalidate_invoice": ("run_id",),
    "chat": ("query",),
}


def request_text(context) -> str:
    content = getattr(context, "user_content", None)
    if not content or not content.parts:
        return ""
    return "".join(part.text or "" for part in content.parts)


def parse_request(text: str) -> dict | None:
    try:
        request = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None
    return request if isinstance(request, dict) else None


def validate_orchestrator_request(request: dict | None) -> str | None:
    """Return why a request must be rejected, or ``None`` when it is valid."""
    if request is None:
        return "The request must be a JSON object."
    operation = request.get("operation")
    if operation not in OPERATION_PLANS:
        return f"Unsupported operation {operation!r}."
    missing = [name for name in REQUIRED_FIELDS.get(operation, ()) if not request.get(name)]
    if missing:
        return f"The {operation} request is missing: {', '.join(missing)}."
    return None


def refusal(message: str, **details) -> dict:
    return {"status": "skipped", "error": message, GUARDRAIL_KEY: True, **details}


def plan_violation(
    agent_name: str,
    args: dict[str, Any],
    request: dict,
    raw_request: str,
    completed_agents: list[str],
) -> dict | None:
    """Check one orchestrator tool call against the operation plan.

    Rewrites ``args["request"]`` to the canonical request so the LLM cannot
    alter run IDs or chat payloads. Returns a refusal when the call is not
    the next step of the plan.
    """
    operation = request.get("operation")
    plan = OPERATION_PLANS.get(operation, ())
    if agent_name not in plan:
        return refusal(f"{agent_name} is not part of the {operation} operation.")
    position = len(completed_agents)
    if position >= len(plan):
        return refusal(f"The {operation} operation has already called every agent.")
    expected = plan[position]
    if agent_name != expected:
        return refusal(f"Call {expected} next; {agent_name} is out of order.")

    if operation in INVOICE_OPERATIONS:
        args["request"] = json.dumps({"run_id": request["run_id"]})
    else:
        args["request"] = raw_request
    return None


def completed_plan_agents(calls: list[dict]) -> list[str]:
    """Agents that actually ran, ignoring calls refused by a guardrail."""
    completed = []
    for call in calls:
        response = call.get("response")
        if isinstance(response, dict) and response.get(GUARDRAIL_KEY):
            continue
        completed.append(call.get("agent"))
    return completed


def orchestrator_request_guard(callback_context) -> types.Content | None:
    """``before_agent_callback`` that rejects malformed or unknown operations."""
    if not guardrails_enabled():
        return None
    text = request_text(callback_context)
    request = parse_request(text)
    error = validate_orchestrator_request(request)
    if error is None:
        return None
    record_rai_event(
        "orchestrator_agent", "invalid_request", "blocked", details={"reason": error},
    )
    envelope = {
        "operation": (request or {}).get("operation"),
        "summary": error,
        "agent_calls": [],
        "error": error,
        GUARDRAIL_KEY: True,
    }
    return types.Content(role="model", parts=[types.Part.from_text(text=json.dumps(envelope))])


def run_scope_guard(tool, args: dict[str, Any], tool_context) -> dict | None:
    """``before_tool_callback`` of the specialist agents.

    Pins every tool call to the run_id of the incoming A2A request and caps
    the number of tool calls per request.
    """
    if not guardrails_enabled():
        return None
    agent_name = getattr(tool_context, "agent_name", None) or "specialist_agent"
    invocation_id = getattr(tool_context, "invocation_id", None)
    budget = dict(tool_context.state.get(TOOL_BUDGET_KEY) or {})
    if budget.get("invocation_id") != invocation_id:
        budget = {"invocation_id": invocation_id, "count": 0}
    budget["count"] += 1
    tool_context.state[TOOL_BUDGET_KEY] = budget

    request = parse_request(request_text(tool_context)) or {}
    run_id = request.get("run_id")
    max_calls = int(section("agents").get("max_tool_calls", 15))
    if budget["count"] > max_calls:
        record_rai_event(
            agent_name, "tool_budget_exceeded", "blocked",
            details={"tool": tool.name, "max_tool_calls": max_calls}, run_id=run_id,
        )
        return {
            "status": "failed",
            "error": f"Tool call budget of {max_calls} calls exceeded; stop and report failure.",
        }

    if not run_id:
        record_rai_event(
            agent_name, "missing_run_scope", "blocked", details={"tool": tool.name},
        )
        return {
            "status": "failed",
            "error": "The request has no run_id; tools only run for one workflow run.",
        }

    if "run_id" in args and str(args["run_id"]).strip() != str(run_id).strip():
        record_rai_event(
            agent_name, "run_scope_rewrite", "modified",
            details={"tool": tool.name}, run_id=run_id,
        )
        args["run_id"] = run_id
    return None
