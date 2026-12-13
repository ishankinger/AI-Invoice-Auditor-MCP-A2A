import os
from dotenv import load_dotenv
from typing import Literal

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

from app.rag_agent.pipeline.state import AgentState
from app.rag_agent.pipeline.graph_nodes.retrieval import retrieval_agent
from app.rag_agent.pipeline.graph_nodes.augmentation import augmentation_agent
from app.rag_agent.pipeline.graph_nodes.generation import generation_agent
from app.rag_agent.pipeline.graph_nodes.reflection import reflection_agent


load_dotenv()

CHECKPOINT_DB_URL = os.getenv("CHECKPOINT_URL")

if not CHECKPOINT_DB_URL:
    raise ValueError("CHECKPOINT_URL is missing from environment")


def route_decider(state: AgentState) -> Literal["retrieval_agent", "end"]:

    score = state["average_ragas_score"]

    if score > 0.7:
        return "end"

    if state["retry_count"] > state["max_retry_count"]:
        return "end"

    return "retrieval_agent"




def build_graph(checkpointer):

    workflow = StateGraph(AgentState)
    
    workflow.add_node("retrieval_node", retrieval_agent)
    workflow.add_node("augmentation_node", augmentation_agent)
    workflow.add_node("generation_node", generation_agent)
    workflow.add_node("reflection_node", reflection_agent)

    workflow.add_edge(START , "retrieval_node")
    workflow.add_edge("retrieval_node", "augmentation_node")
    workflow.add_edge("augmentation_node", "generation_node")
    workflow.add_edge("generation_node", "reflection_node")

    workflow.add_conditional_edges(
        "reflection_node",
        route_decider,
        {
            "end": END,
            "retrieval_agent": "retrieval_node",
        },
    )

    app = workflow.compile(checkpointer=checkpointer)

    return app


# Create the async PostgreSQL connection pool
pool = AsyncConnectionPool(
    conninfo=CHECKPOINT_DB_URL,
    min_size=1,
    max_size=10,
    kwargs={
        "autocommit": True,
        "prepare_threshold": 0,
    },
    open=False,
)


# Compiled graph and checkpointer, created during startup
app = None
checkpointer = None

# Initialize PostgreSQL during application startup
async def startup():
    global app, checkpointer
    await pool.open()
    
    # Create the PostgreSQL checkpointer
    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()

    app = build_graph(checkpointer)

# Close the pool during application shutdown
async def shutdown():
    global app, checkpointer
    await pool.close()
    app = None
    checkpointer = None
