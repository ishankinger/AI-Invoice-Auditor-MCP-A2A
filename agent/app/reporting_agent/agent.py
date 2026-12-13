"""Google ADK reporting agent backed by the reporting MCP server."""
from google.adk.agents import LlmAgent

from app.common.adk import build_agent_model, mcp_toolset
from app.common.settings import REPORTING
from app.guardrails.agents import run_scope_guard
from app.prompts.loader import load_prompt

root_agent = LlmAgent(
    name=REPORTING.agent_name,
    description=(
        "Generates the JSON and HTML audit report for a validated invoice "
        "workflow run and stores the audit record. Send a JSON request with "
        "the run_id."
    ),
    model=build_agent_model(),
    instruction=load_prompt("reporting_agent_prompt.json"),
    tools=[mcp_toolset(REPORTING)],
    before_tool_callback=run_scope_guard,
)
