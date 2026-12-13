"""Google ADK building blocks shared by the LLM agents."""
import os

from google.adk.models.lite_llm import LiteLlm
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

from app.common.settings import MCP_TIMEOUT_SECONDS, AgentService
from app.guardrails.auth import auth_headers


def build_agent_model() -> LiteLlm:
    """Return the LiteLLM-backed model used by every ADK agent.

    ``AGENT_MODEL`` accepts any LiteLLM model string. When it is not set the
    agents use the Bedrock chat model configured by ``CHAT_MODEL_ID``.
    """
    model = os.getenv("AGENT_MODEL")
    if not model:
        chat_model_id = os.getenv("CHAT_MODEL_ID")
        if not chat_model_id:
            raise RuntimeError("Set AGENT_MODEL or CHAT_MODEL_ID for the ADK agents")
        model = f"bedrock/{chat_model_id}"

    options: dict = {"temperature": 0}
    region = (
        os.getenv("AGENT_MODEL_REGION")
        or os.getenv("CHAT_REGION_NAME")
        or os.getenv("AWS_REGION")
    )
    if model.startswith("bedrock/") and region:
        options["aws_region_name"] = region
    return LiteLlm(model=model, **options)


def mcp_toolset(service: AgentService) -> McpToolset:
    """Connect an agent to the tools published by its MCP server."""
    return McpToolset(
        connection_params=StreamableHTTPConnectionParams(
            url=service.mcp_url,
            headers=auth_headers() or None,
            timeout=30.0,
            sse_read_timeout=MCP_TIMEOUT_SECONDS,
        ),
    )
