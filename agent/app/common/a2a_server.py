"""Expose Google ADK agents as A2A servers."""
import uvicorn
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.agents import BaseAgent

from app.common.observability import instrument_app
from app.common.settings import BIND_HOST, AgentService
from app.guardrails.auth import protect_app
from app.utilities.logging_config import configure_logging


def serve_agent(agent: BaseAgent, service: AgentService) -> None:
    """Run ``agent`` as an A2A service that advertises its compose URL."""
    configure_logging()
    app = to_a2a(agent, host=service.agent_host, port=service.agent_port)
    protect_app(app)
    instrument_app(app)
    uvicorn.run(app, host=BIND_HOST, port=service.agent_port)
