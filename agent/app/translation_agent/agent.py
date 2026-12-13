"""Google ADK translation agent backed by the translation MCP server."""
from google.adk.agents import LlmAgent

from app.common.adk import build_agent_model, mcp_toolset
from app.common.settings import TRANSLATION
from app.guardrails.agents import run_scope_guard
from app.prompts.loader import load_prompt

root_agent = LlmAgent(
    name=TRANSLATION.agent_name,
    description=(
        "Detects the invoice language, translates extracted invoice text to "
        "English, and parses structured invoice fields for a workflow run. "
        "Send a JSON request with the run_id."
    ),
    model=build_agent_model(),
    instruction=load_prompt("translation_agent_prompt.json"),
    tools=[mcp_toolset(TRANSLATION)],
    before_tool_callback=run_scope_guard,
)
