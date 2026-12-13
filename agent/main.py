"""FastAPI gateway of the AI Invoice Auditor agents.

Every request is delegated to the orchestrator agent over A2A, which calls the
invoice audit agents or the RAG agent.
"""
import json
import logging
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import redis.asyncio as redis
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text

from app.api.revalidation import SourceInvoiceNotFound, build_revalidation_state
from app.api.schemas import THREAD_ID_PATTERN, ChatRequest, RevalidationRequest
from app.common.invoice_workflows import WorkflowFailedError, execute_invoice_workflow
from app.common.observability import instrument_app
from app.common.orchestrator_client import (
    OrchestratorError,
    OrchestratorResult,
    call_orchestrator,
)
from app.common.run_store import REVALIDATE_INVOICE, create_run
from app.common.settings import ORCHESTRATOR, RAG
from app.database import SessionLocal
from app.guardrails.chat import check_chat_input, disclaimer, refusal_message
from app.guardrails.events import record_rai_event
from app.utilities.logging_config import configure_logging

load_dotenv()
configure_logging()

logger = logging.getLogger(__name__)

THREADS_CACHE_KEY = "api:chat_threads"
THREADS_CACHE_TTL_SECONDS = int(os.getenv("THREADS_CACHE_TTL_SECONDS", "30"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis_url = os.getenv("REDIS_URL")
    if not redis_url:
        raise ValueError("REDIS_URL is missing from environment")
    app.state.redis = redis.Redis.from_url(redis_url, decode_responses=True)
    try:
        yield
    finally:
        await app.state.redis.aclose()


app = FastAPI(title="AI Invoice Auditor", lifespan=lifespan)
instrument_app(app)


def _check_database() -> None:
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))


def _rag_result(result: OrchestratorResult) -> dict:
    response = result.agent_response(RAG.agent_name)
    if not isinstance(response, dict):
        raise OrchestratorError("The RAG agent returned an invalid response")
    return response


async def _ask_orchestrator(operation: str, **payload) -> OrchestratorResult:
    try:
        return await call_orchestrator(operation, payload)
    except OrchestratorError as exc:
        logger.error("Orchestrator %s request failed: %s", operation, exc)
        raise HTTPException(
            status_code=503,
            detail="Agent temporarily unavailable",
        ) from exc


async def _ask_rag(operation: str, **payload) -> dict:
    return _rag_response(operation, await _ask_orchestrator(operation, **payload))


def _rag_response(operation: str, result: OrchestratorResult) -> dict:
    try:
        return _rag_result(result)
    except OrchestratorError as exc:
        logger.error("Orchestrator %s request failed: %s", operation, exc)
        raise HTTPException(
            status_code=503,
            detail="Agent temporarily unavailable",
        ) from exc


@app.get("/health")
async def health():
    try:
        await app.state.redis.ping()
        await run_in_threadpool(_check_database)
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(
                f"{ORCHESTRATOR.agent_url}/.well-known/agent-card.json"
            )
            response.raise_for_status()
    except Exception as exc:
        logger.error("Health check failed: %r", exc)
        raise HTTPException(
            status_code=503,
            detail="Agent dependencies are unavailable",
        ) from exc
    return {"status": "ok"}


@app.post("/chat")
async def chat(req: ChatRequest):
    # Screen the question before it reaches the orchestrator LLM. The RAG
    # agent repeats the full check, including Bedrock Guardrails.
    screened = await run_in_threadpool(check_chat_input, req.query, use_bedrock=False)
    if not screened.allowed:
        await run_in_threadpool(
            record_rai_event, "agent_api", "chat_input_blocked", "blocked",
            details=screened.as_dict(), thread_id=req.thread_id, persist=True,
        )
        return {
            "thread_id": req.thread_id,
            "reply": screened.message,
            "cached": False,
            "blocked": True,
            "guardrail": screened.category,
        }

    orchestrated = await _ask_orchestrator("chat", query=screened.text, thread_id=req.thread_id)
    if not orchestrated.called(RAG.agent_name) and orchestrated.summary.strip():
        # The orchestrator model declined to forward the question (its own
        # safety refusal). That is a refusal, not an outage.
        await run_in_threadpool(
            record_rai_event, "orchestrator_agent", "chat_model_refusal", "blocked",
            details={"reason": "orchestrator model did not forward the question"},
            thread_id=req.thread_id, persist=True,
        )
        return {
            "thread_id": req.thread_id,
            "reply": refusal_message(),
            "cached": False,
            "blocked": True,
            "guardrail": "model_refusal",
        }

    result = _rag_response("chat", orchestrated)
    reply = result.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        raise HTTPException(status_code=502, detail="The agent returned an empty response")

    await app.state.redis.delete(THREADS_CACHE_KEY)
    blocked = bool(result.get("blocked", False))
    return {
        "thread_id": result.get("thread_id", req.thread_id),
        "reply": reply,
        "cached": bool(result.get("cached", False)),
        "blocked": blocked,
        "guardrail": result.get("guardrail"),
        "disclaimer": None if blocked else result.get("disclaimer") or disclaimer(),
    }


@app.get("/threads")
async def threads():
    """List persisted chat threads for the Streamlit history sidebar."""
    cached = await app.state.redis.get(THREADS_CACHE_KEY)
    if cached is not None:
        return {"threads": json.loads(cached)}

    thread_summaries = (await _ask_rag("chat_threads")).get("threads", [])
    await app.state.redis.setex(
        THREADS_CACHE_KEY, THREADS_CACHE_TTL_SECONDS, json.dumps(thread_summaries),
    )
    return {"threads": thread_summaries}


@app.get("/history")
async def history(thread_id: str = Query("default", pattern=THREAD_ID_PATTERN)):
    result = await _ask_rag("chat_history", thread_id=thread_id)
    messages = result.get("messages", [])
    return {
        "thread_id": result.get("thread_id", thread_id),
        "messages": messages,
        "message_count": len(messages),
    }


@app.post("/validate")
async def revalidate_invoice(payload: RevalidationRequest):
    """Revalidate reviewer-edited invoice fields through the agent workflow."""
    run_id = str(uuid4())
    try:
        state = await run_in_threadpool(build_revalidation_state, payload, run_id)
    except SourceInvoiceNotFound as exc:
        raise HTTPException(status_code=404, detail="Invoice audit record not found.") from exc

    await run_in_threadpool(create_run, REVALIDATE_INVOICE, state, run_id)
    try:
        run = await execute_invoice_workflow(REVALIDATE_INVOICE, run_id)
    except WorkflowFailedError as exc:
        logger.error("Invoice revalidation failed for %s: %s", payload.source_invoice_id, exc)
        raise HTTPException(
            status_code=500,
            detail=f"Invoice revalidation failed: {exc}",
        ) from exc

    final_state = run.state
    invoice = final_state.get("invoice", {})
    return {
        "invoice_id": invoice.get("invoice_id"),
        "invoice_number": invoice.get("invoice_number"),
        "thread_id": final_state.get("thread_id"),
        "run_id": run_id,
        "validation_status": final_state.get("validation_status", "incomplete"),
        "recommendation": final_state.get("recommendation", "manual_review"),
        "feedback_count": len(final_state.get("human_feedback", [])),
        "report_path": final_state.get("report_path"),
    }
