"""Helpers for hosting MCP tool servers over streamable HTTP."""
import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.common.observability import instrument_app
from app.common.settings import BIND_HOST, AgentService
from app.guardrails.auth import protect_app
from app.utilities.logging_config import configure_logging


def create_mcp_server(service: AgentService, instructions: str) -> MCPServer:
    server = MCPServer(name=f"{service.name}-mcp", instructions=instructions)

    @server.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "server": server.name})

    return server


def run_mcp_server(server: MCPServer, service: AgentService) -> None:
    """Serve the MCP tools on the service port defined in the topology.

    The server is stateless: tool state lives in the workflow run store, so
    any replica can answer any request and restarts do not invalidate the
    sessions held by connected agents.
    """
    configure_logging()
    allowed_hosts = [
        f"{host}:*" for host in {service.mcp_host, "localhost", "127.0.0.1"}
    ]
    app = server.streamable_http_app(
        host=BIND_HOST,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
        ),
    )
    protect_app(app)
    instrument_app(app)
    uvicorn.run(
        app,
        host=BIND_HOST,
        port=service.mcp_port,
        log_level=server.settings.log_level.lower(),
    )
