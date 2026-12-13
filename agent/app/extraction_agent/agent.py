"""Google ADK extraction agent backed by the extraction MCP server."""
from google.adk.agents import LlmAgent

from app.common.adk import build_agent_model, mcp_toolset
from app.common.settings import EXTRACTION
from app.guardrails.agents import run_scope_guard
from app.prompts.loader import load_prompt

root_agent = LlmAgent(
    name=EXTRACTION.agent_name,
    description=(
        "Extracts raw text from an invoice document (PDF, DOCX, or image with "
        "OCR) for a workflow run. Send a JSON request with the run_id."
    ),
    model=build_agent_model(),
    instruction=load_prompt("extraction_agent_prompt.json"),
    tools=[mcp_toolset(EXTRACTION)],
    before_tool_callback=run_scope_guard,
)
