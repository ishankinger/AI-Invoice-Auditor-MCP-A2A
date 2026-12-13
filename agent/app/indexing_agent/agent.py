"""Google ADK indexing agent backed by the indexing MCP server."""
from google.adk.agents import LlmAgent

from app.common.adk import build_agent_model, mcp_toolset
from app.common.settings import INDEXING
from app.guardrails.agents import run_scope_guard
from app.prompts.loader import load_prompt

root_agent = LlmAgent(
    name=INDEXING.agent_name,
    description=(
        "Indexes a reported invoice and its audit report in the Qdrant vector "
        "store used by the RAG chat. Send a JSON request with the run_id."
    ),
    model=build_agent_model(),
    instruction=load_prompt("indexing_agent_prompt.json"),
    tools=[mcp_toolset(INDEXING)],
    before_tool_callback=run_scope_guard,
)
