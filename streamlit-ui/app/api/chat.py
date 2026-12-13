"""HTTP client for the agent API chat endpoints.

The API gateway forwards every call to the orchestrator agent, which delegates
to the RAG agent over A2A, so requests allow for LLM orchestration latency.
"""

import os
import httpx

CHAT_TIMEOUT_SECONDS = 300.0
THREADS_TIMEOUT_SECONDS = 60.0
HISTORY_TIMEOUT_SECONDS = 90.0


class ChatAPIError(RuntimeError):
    """Raised when the chat service cannot fulfill a request."""


def _base_url() -> str:
    return os.getenv("AGENT_BASE_URL", "http://localhost:8000").rstrip("/")


def ask_agent(query: str, thread_id: str) -> str:
    """Submit a user question and return the RAG agent's answer."""
    try:
        response = httpx.post(
            f"{_base_url()}/chat",
            json={"query": query, "thread_id": thread_id},
            timeout=CHAT_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        reply = response.json().get("reply")
        if not isinstance(reply, str) or not reply.strip():
            raise ChatAPIError("The chat agent returned an empty answer.")
        return reply
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text
        try:
            detail = exc.response.json().get("detail", detail)
        except ValueError:
            pass
        raise ChatAPIError(f"Chat service error: {detail}") from exc
    except httpx.HTTPError as exc:
        raise ChatAPIError("Could not connect to the chat service.") from exc


def list_agent_threads() -> list[dict]:
    """List persisted chat threads exposed by the FastAPI service."""
    try:
        response = httpx.get(
            f"{_base_url()}/threads", timeout=THREADS_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json().get("threads", [])
    except (httpx.HTTPError, ValueError):
        return []


def get_agent_history(thread_id: str) -> list[dict]:
    """Fetch the saved messages for one persisted chat thread."""
    try:
        response = httpx.get(
            f"{_base_url()}/history",
            params={"thread_id": thread_id},
            timeout=HISTORY_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json().get("messages", [])
    except httpx.HTTPStatusError as exc:
        raise ChatAPIError("Unable to load this conversation's history.") from exc
    except httpx.HTTPError as exc:
        raise ChatAPIError("Could not connect to the chat service.") from exc
