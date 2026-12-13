"""Expose the LangGraph RAG pipeline as an A2A agent."""
import os
from contextlib import asynccontextmanager

import redis.asyncio as redis
import uvicorn
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from starlette.applications import Starlette

from app.common.observability import instrument_app
from app.common.settings import BIND_HOST, RAG
from app.guardrails.auth import protect_app
from app.rag_agent.executor import RagAgentExecutor
from app.rag_agent.pipeline import workflow
from app.utilities.logging_config import configure_logging

AGENT_VERSION = "1.0.0"


def build_agent_card() -> AgentCard:
    return AgentCard(
        name=RAG.agent_name,
        description=(
            "LangGraph retrieval-augmented assistant over indexed invoices and "
            "audit reports, with persisted conversation threads."
        ),
        version=AGENT_VERSION,
        supported_interfaces=[
            AgentInterface(
                url=f"{RAG.agent_url}/",
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            ),
        ],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        skills=[
            AgentSkill(
                id="chat",
                name="Invoice chat",
                description=(
                    'Answer a question. Request: {"operation": "chat", '
                    '"query": "...", "thread_id": "chat:..."}'
                ),
                tags=["rag", "invoices", "chat"],
            ),
            AgentSkill(
                id="chat_history",
                name="Conversation history",
                description=(
                    'Return the messages of one thread. Request: '
                    '{"operation": "chat_history", "thread_id": "chat:..."}'
                ),
                tags=["rag", "history"],
            ),
            AgentSkill(
                id="chat_threads",
                name="Conversation threads",
                description=(
                    'List persisted chat threads. Request: '
                    '{"operation": "chat_threads"}'
                ),
                tags=["rag", "history"],
            ),
        ],
    )



def create_app() -> Starlette:
    redis_url = os.getenv("REDIS_URL")
    redis_client = (
        redis.Redis.from_url(redis_url, decode_responses=True) if redis_url else None
    )
    agent_card = build_agent_card()
    handler = DefaultRequestHandler(
        agent_executor=RagAgentExecutor(redis_client),
        task_store=InMemoryTaskStore(),
        agent_card=agent_card,
    )

    @asynccontextmanager
    async def lifespan(_: Starlette):
        await workflow.startup()
        try:
            yield
        finally:
            await workflow.shutdown()
            if redis_client is not None:
                await redis_client.aclose()

    app = Starlette(
        routes=[
            *create_agent_card_routes(agent_card),
            *create_jsonrpc_routes(handler, "/", enable_v0_3_compat=True),
        ],
        lifespan=lifespan,
    )
    protect_app(app)
    instrument_app(app)
    return app



def main() -> None:
    configure_logging()
    uvicorn.run(create_app(), host=BIND_HOST, port=RAG.agent_port)



if __name__ == "__main__":
    main()
