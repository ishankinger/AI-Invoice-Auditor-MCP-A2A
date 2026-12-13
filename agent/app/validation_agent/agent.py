"""Google ADK validation agent backed by the validation MCP server."""
from google.adk.agents import LlmAgent

from app.common.adk import build_agent_model, mcp_toolset
from app.common.settings import VALIDATION
from app.guardrails.agents import run_scope_guard
from app.prompts.loader import load_prompt

root_agent = LlmAgent(
    name=VALIDATION.agent_name,
    description=(
        "Validates an invoice workflow run: required fields, arithmetic, "
        "currency, ERP purchase order/vendor/SKU references, business "
        "tolerances, and the final approve/reject/manual_review "
        "recommendation. Send a JSON request with the run_id."
    ),
    model=build_agent_model(),
    instruction=load_prompt("validation_agent_prompt.json"),
    tools=[mcp_toolset(VALIDATION)],
    before_tool_callback=run_scope_guard,
)
