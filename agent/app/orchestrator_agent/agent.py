"""Google ADK orchestrator that coordinates the specialist agents over A2A.

The orchestrator is an LLM agent whose tools are the remote A2A agents. A
callback records every agent call so the final A2A artifact is a
deterministic JSON envelope that callers can parse, independent of the
wording of the LLM's own summary.
"""
import json
from typing import Any

import httpx
from a2a.types import AgentCapabilities, AgentCard, AgentInterface
from a2a.utils.constants import PROTOCOL_VERSION_CURRENT
from google.adk.agents import LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.remote_a2a_agent import (
    AGENT_CARD_WELL_KNOWN_PATH,
    RemoteA2aAgent,
)
from google.adk.models import LlmResponse
from google.adk.tools.agent_tool import AgentTool
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from app.common.adk import build_agent_model
from app.common.orchestrator_client import decode_json
from app.common.settings import (
    A2A_TIMEOUT_SECONDS,
    EXTRACTION,
    INDEXING,
    ORCHESTRATOR,
    RAG,
    REPORTING,
    TRANSLATION,
    VALIDATION,
    AgentService,
)
from app.guardrails.agents import (
    completed_plan_agents,
    orchestrator_request_guard,
    parse_request,
    plan_violation,
    request_text,
)
from app.guardrails.auth import auth_headers
from app.guardrails.events import record_rai_event
from app.guardrails.policy import guardrails_enabled
from app.prompts.loader import load_prompt

AGENT_CALLS_KEY = "orchestrator_agent_calls"
SUMMARY_KEY = "orchestrator_summary"


def _service_card(service: AgentService, description: str) -> AgentCard:
    """Agent card for an internal agent reached over plain HTTP.

    ADK only fetches agent cards over https (or http on loopback). Inside the
    private Docker network the agents are addressed by service name over
    http, so their cards are built from the known topology instead.
    """
    return AgentCard(
        name=service.agent_name,
        description=description,
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(
                url=service.agent_url,
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            ),
        ],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
    )


def _authenticated_client() -> httpx.AsyncClient | None:
    """HTTP client that sends the internal service token, when one is set."""
    headers = auth_headers()
    if not headers:
        return None
    return httpx.AsyncClient(
        timeout=httpx.Timeout(A2A_TIMEOUT_SECONDS),
        headers={"A2A-Version": PROTOCOL_VERSION_CURRENT, **headers},
    )


def remote_agent(service: AgentService, description: str) -> RemoteA2aAgent:
    agent_card: AgentCard | str = (
        f"{service.agent_url}{AGENT_CARD_WELL_KNOWN_PATH}"
        if service.agent_url.startswith("https://")
        else _service_card(service, description)
    )
    return RemoteA2aAgent(
        name=service.agent_name,
        description=description,
        agent_card=agent_card,
        timeout=A2A_TIMEOUT_SECONDS,
        httpx_client=_authenticated_client(),
    )


def _request_operation(callback_context: CallbackContext) -> str | None:
    content = callback_context.user_content
    if not content or not content.parts:
        return None
    text = "".join(part.text or "" for part in content.parts)
    try:
        request = json.loads(text)
    except json.JSONDecodeError:
        return None
    return request.get("operation") if isinstance(request, dict) else None


def reset_agent_calls(callback_context: CallbackContext) -> None:
    callback_context.state[AGENT_CALLS_KEY] = []
    callback_context.state[SUMMARY_KEY] = ""


def _call_failed(response: Any) -> bool:
    """Whether an agent call failed, judged from its structured status.

    Specialist agents reply with JSON whose ``status`` reports tool
    execution; plain text only comes back when the call itself errored.
    """
    response = decode_json(response)
    if isinstance(response, str):
        return "error" in response.lower()
    if isinstance(response, dict):
        return str(response.get("status", "")).lower() in {"failed", "blocked"}
    return False


def stop_after_failure(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
) -> dict | None:
    """Refuse further agent calls once an agent in this request has failed."""
    if not isinstance(tool, AgentTool):
        return None
    failed = next(
        (
            call for call in tool_context.state.get(AGENT_CALLS_KEY) or []
            if _call_failed(call.get("response"))
        ),
        None,
    )
    if failed is None:
        return None
    return {
        "status": "skipped",
        "error": f"{failed['agent']} failed; the remaining agents must not run.",
    }


def enforce_operation_plan(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
) -> dict | None:
    """Allow only the next agent of the requested operation, with the canonical request."""
    if not isinstance(tool, AgentTool) or not guardrails_enabled():
        return None
    raw_request = request_text(tool_context)
    request = parse_request(raw_request) or {}
    calls = tool_context.state.get(AGENT_CALLS_KEY) or []
    violation = plan_violation(
        tool.name, args, request, raw_request, completed_plan_agents(calls),
    )
    if violation is not None:
        record_rai_event(
            ORCHESTRATOR.agent_name,
            "plan_violation",
            "blocked",
            details={"agent": tool.name, "reason": violation["error"]},
            run_id=request.get("run_id"),
            thread_id=request.get("thread_id"),
        )
    return violation


def record_agent_call(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: Any,
) -> None:
    if not isinstance(tool, AgentTool):
        return None
    if isinstance(tool_response, dict) and set(tool_response) == {"result"}:
        tool_response = tool_response["result"]
    calls = list(tool_context.state.get(AGENT_CALLS_KEY) or [])
    calls.append({
        "agent": tool.name,
        "request": args.get("request"),
        "response": tool_response,
    })
    tool_context.state[AGENT_CALLS_KEY] = calls
    return None


def record_summary(callback_context: CallbackContext, llm_response: LlmResponse) -> None:
    content = llm_response.content
    if not content or not content.parts:
        return None
    text = "".join(part.text or "" for part in content.parts if not part.thought).strip()
    if text:
        callback_context.state[SUMMARY_KEY] = text
    return None


def build_result_envelope(callback_context: CallbackContext) -> types.Content:
    envelope = {
        "operation": _request_operation(callback_context),
        "summary": callback_context.state.get(SUMMARY_KEY) or "",
        "agent_calls": callback_context.state.get(AGENT_CALLS_KEY) or [],
    }
    return types.Content(
        role="model",
        parts=[types.Part.from_text(text=json.dumps(envelope, default=str))],
    )


extraction_agent = remote_agent(
    EXTRACTION,
    "Step 1 of process_invoice. Extracts the raw text of the invoice document "
    "for a run. Request: JSON with run_id.",
)
translation_agent = remote_agent(
    TRANSLATION,
    "Step 2 of process_invoice. Detects the language, translates the invoice "
    "to English, and parses invoice fields. Request: JSON with run_id.",
)
validation_agent = remote_agent(
    VALIDATION,
    "Validates the invoice against rules and ERP data and decides the "
    "recommendation. Step 3 of process_invoice and step 1 of "
    "revalidate_invoice. Request: JSON with run_id.",
)
reporting_agent = remote_agent(
    REPORTING,
    "Generates the audit report and stores the audit record after "
    "validation. Request: JSON with run_id.",
)
indexing_agent = remote_agent(
    INDEXING,
    "Final step of process_invoice and revalidate_invoice. Indexes the "
    "invoice and its report for chat retrieval. Request: JSON with run_id.",
)
rag_agent = remote_agent(
    RAG,
    "Answers questions about audited invoices (chat) and returns stored chat "
    "conversations (chat_history, chat_threads). Request: the original "
    "request JSON unchanged.",
)

root_agent = LlmAgent(
    name=ORCHESTRATOR.agent_name,
    description=(
        "Coordinates the invoice audit agents (extraction, translation, "
        "validation, reporting, indexing) and the RAG chat agent. Accepts "
        "JSON requests with an operation of process_invoice, "
        "revalidate_invoice, chat, chat_history, or chat_threads."
    ),
    model=build_agent_model(),
    instruction=load_prompt("orchestrator_agent_prompt.json"),
    tools=[
        AgentTool(extraction_agent),
        AgentTool(translation_agent),
        AgentTool(validation_agent),
        AgentTool(reporting_agent),
        AgentTool(indexing_agent),
        AgentTool(rag_agent, skip_summarization=True),
    ],
    before_agent_callback=[reset_agent_calls, orchestrator_request_guard],
    before_tool_callback=[stop_after_failure, enforce_operation_plan],
    after_tool_callback=record_agent_call,
    after_model_callback=record_summary,
    after_agent_callback=build_result_envelope,
)
