"""A2A executor that wraps the LangGraph RAG pipeline.

Requests are JSON documents with an ``operation`` of ``chat``,
``chat_history``, or ``chat_threads``. Plain text is treated as a chat query
on the default thread. Results are returned as a JSON text artifact.
"""
import asyncio
import hashlib
import json
import logging
from typing import Any, Literal

import redis.asyncio as redis
from langchain_core.messages import AIMessage
from a2a.helpers import new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from pydantic import BaseModel, ValidationError

from app.guardrails.chat import (
    check_chat_input,
    check_chat_output,
    disclaimer,
    redact_for_display,
)
from app.common.settings import RAG
from app.guardrails.events import record_rai_event
from app.rag_agent.pipeline import workflow

logger = logging.getLogger(__name__)

REPLY_CACHE_TTL_SECONDS = 3600
DEFAULT_THREAD_ID = "default"
CHAT_THREAD_PREFIX = "chat:"


class RagRequest(BaseModel):
    operation: Literal["chat", "chat_history", "chat_threads"] = "chat"
    query: str | None = None
    thread_id: str = DEFAULT_THREAD_ID


def parse_request(text: str) -> RagRequest:
    candidate = text.strip()
    start, end = candidate.find("{"), candidate.rfind("}")
    if start != -1 and end > start:
        try:
            payload = json.loads(candidate[start:end + 1])
            if isinstance(payload, dict) and "operation" in payload:
                return RagRequest.model_validate(payload)
        except (json.JSONDecodeError, ValidationError):
            pass
    return RagRequest(operation="chat", query=candidate)


def _graph_config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def _message_role_and_content(message: Any) -> tuple[str, Any]:
    if isinstance(message, dict):
        return message.get("role", "unknown"), message.get("content", "")
    role = getattr(message, "type", "unknown")
    role = {"human": "user", "ai": "assistant"}.get(role, role)
    return role, getattr(message, "content", "")


class RagAgentExecutor(AgentExecutor):
    def __init__(self, redis_client: redis.Redis | None = None):
        self.redis_client = redis_client

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task
        if task is None:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        await updater.start_work()

        request = parse_request(context.get_user_input())
        try:
            result = await self._dispatch(request)
        except Exception as exc:
            logger.exception("RAG %s request failed", request.operation)
            await updater.failed(
                updater.new_agent_message([new_text_part(f"RAG agent error: {exc}")])
            )
            return

        await updater.add_artifact(
            [new_text_part(json.dumps(result, ensure_ascii=False, default=str))],
            name=f"{request.operation}_result",
        )
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("RAG requests cannot be cancelled")

    async def _dispatch(self, request: RagRequest) -> dict:
        if request.operation == "chat_history":
            return await self.history(request.thread_id)
        if request.operation == "chat_threads":
            return await self.threads()
        if not request.query or not request.query.strip():
            raise ValueError("A chat request needs a non-empty query")
        return await self.chat(request.query, request.thread_id)

    async def chat(self, query: str, thread_id: str) -> dict:
        screened = await asyncio.to_thread(check_chat_input, query)
        if not screened.allowed:
            await self._record("chat_input_blocked", "blocked", screened, thread_id)
            return self._refusal(thread_id, screened)
        if screened.redactions:
            await self._record("chat_input_redacted", "redacted", screened, thread_id)
        query = screened.text

        result = await self._generate(query, thread_id)
        if result.get("cached"):
            return result

        checked = await asyncio.to_thread(check_chat_output, result["reply"])
        if not checked.allowed:
            await self._record("chat_output_blocked", "blocked", checked, thread_id)
            await self._replace_stored_answer(thread_id, checked.message)
            return self._refusal(thread_id, checked)
        if checked.redactions:
            await self._record("chat_output_redacted", "redacted", checked, thread_id)
            await self._replace_stored_answer(thread_id, checked.text)
        reply = checked.text

        if self.redis_client is not None:
            await self.redis_client.setex(
                result["cache_key"], REPLY_CACHE_TTL_SECONDS, reply,
            )
        return {
            "thread_id": thread_id,
            "reply": reply,
            "cached": False,
            "disclaimer": disclaimer(),
        }

    @staticmethod
    async def _record(event_type: str, action: str, result, thread_id: str) -> None:
        await asyncio.to_thread(
            record_rai_event,
            RAG.agent_name, event_type, action,
            details=result.as_dict(), thread_id=thread_id, persist=True,
        )

    @staticmethod
    async def _replace_stored_answer(thread_id: str, text: str) -> None:
        """Overwrite the checkpointed answer so history never shows unsafe text."""
        config = _graph_config(thread_id)
        snapshot = await workflow.app.aget_state(config)
        messages = snapshot.values.get("messages", [])
        if not messages or getattr(messages[-1], "type", None) != "ai":
            return
        await workflow.app.aupdate_state(
            config,
            {"messages": [AIMessage(content=text, id=messages[-1].id)], "answer": text},
        )

    @staticmethod
    def _refusal(thread_id: str, result) -> dict:
        return {
            "thread_id": thread_id,
            "reply": result.message,
            "cached": False,
            "blocked": True,
            "guardrail": result.category,
        }

    async def _generate(self, query: str, thread_id: str) -> dict:
        """Answer ``query`` from the reply cache or the LangGraph pipeline."""
        config = _graph_config(thread_id)
        snapshot = await workflow.app.aget_state(config)
        message_count = len(snapshot.values.get("messages", []))
        query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()
        cache_key = f"cache:{thread_id}:{message_count}:{query_hash}"

        if self.redis_client is not None:
            cached = await self.redis_client.get(cache_key)
            if cached is not None:
                return {
                    "thread_id": thread_id,
                    "reply": cached,
                    "cached": True,
                    "disclaimer": disclaimer(),
                }

        result = await workflow.app.ainvoke(
            {
                "query": query,
                "messages": [{"role": "user", "content": query}],
                "retry_count": 1,
                "max_retry_count": 3,
            },
            config=config,
        )

        messages = result.get("messages", [])
        if result.get("answer"):
            reply = result["answer"]
        elif messages:
            reply = messages[-1].content
        else:
            raise ValueError("The RAG pipeline returned no answer")
        if not isinstance(reply, str):
            reply = json.dumps(reply, ensure_ascii=False, default=str)

        return {"thread_id": thread_id, "reply": reply, "cached": False, "cache_key": cache_key}

    async def history(self, thread_id: str) -> dict:
        snapshot = await workflow.app.aget_state(_graph_config(thread_id))
        messages = [
            {
                "role": role,
                "content": redact_for_display(content) if isinstance(content, str) else content,
            }
            for role, content in map(
                _message_role_and_content, snapshot.values.get("messages", [])
            )
        ]
        return {
            "thread_id": thread_id,
            "messages": messages,
            "message_count": len(messages),
        }

    async def threads(self) -> dict:
        async with workflow.pool.connection() as conn:
            cursor = await conn.execute(
                """
                SELECT thread_id, MAX(checkpoint_id) AS latest_checkpoint
                FROM checkpoints
                WHERE thread_id LIKE %s
                GROUP BY thread_id
                ORDER BY latest_checkpoint DESC
                """,
                (f"{CHAT_THREAD_PREFIX}%",),
            )
            rows = await cursor.fetchall()

        summaries = []
        for (thread_id, _) in rows:
            snapshot = await workflow.app.aget_state(_graph_config(thread_id))
            messages = snapshot.values.get("messages", [])
            first_user_message = next(
                (
                    content
                    for role, content in map(_message_role_and_content, messages)
                    if role in {"user", "human"}
                ),
                "",
            )
            summaries.append({
                "thread_id": thread_id,
                "title": redact_for_display(str(first_user_message))[:40]
                or "Invoice conversation",
                "message_count": len(messages),
            })
        return {"threads": summaries}
