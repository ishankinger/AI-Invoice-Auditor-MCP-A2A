"""Service topology shared by the agents, MCP servers, and API gateway.

Every agent runs in its own container from the same image. Host names default
to the Docker Compose service names and can be overridden per service with
``<NAME>_AGENT_URL`` / ``<NAME>_MCP_URL`` environment variables.
"""
import os
from dataclasses import dataclass
from urllib.parse import urlparse


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class AgentService:
    name: str
    agent_port: int
    mcp_port: int | None = None

    @property
    def agent_name(self) -> str:
        return f"{self.name}_agent"

    @property
    def agent_url(self) -> str:
        default = f"http://{self.name}-agent:{self.agent_port}"
        return os.getenv(f"{self.name.upper()}_AGENT_URL", default).rstrip("/")

    @property
    def agent_host(self) -> str:
        return urlparse(self.agent_url).hostname or f"{self.name}-agent"

    @property
    def mcp_url(self) -> str:
        if self.mcp_port is None:
            raise ValueError(f"The {self.name} agent has no MCP server")
        default = f"http://{self.name}-mcp:{self.mcp_port}/mcp"
        return os.getenv(f"{self.name.upper()}_MCP_URL", default).rstrip("/")

    @property
    def mcp_host(self) -> str:
        return urlparse(self.mcp_url).hostname or f"{self.name}-mcp"


ORCHESTRATOR = AgentService("orchestrator", agent_port=8100)
EXTRACTION = AgentService("extraction", agent_port=8101, mcp_port=9101)
TRANSLATION = AgentService("translation", agent_port=8102, mcp_port=9102)
VALIDATION = AgentService("validation", agent_port=8103, mcp_port=9103)
REPORTING = AgentService("reporting", agent_port=8104, mcp_port=9104)
INDEXING = AgentService("indexing", agent_port=8105, mcp_port=9105)
RAG = AgentService("rag", agent_port=8106)

A2A_TIMEOUT_SECONDS = _float_env("A2A_TIMEOUT_SECONDS", 900.0)
MCP_TIMEOUT_SECONDS = _float_env("MCP_TIMEOUT_SECONDS", 600.0)
BIND_HOST = os.getenv("BIND_HOST", "0.0.0.0")
