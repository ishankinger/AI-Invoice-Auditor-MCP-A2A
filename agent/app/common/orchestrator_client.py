"""A2A client used by the monitor and API gateway to call the orchestrator."""
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx
from a2a.client import A2AClientError, ClientConfig, create_client
from a2a.helpers import get_artifact_text, get_message_text, new_text_message
from a2a.types import Role, SendMessageRequest, TaskState

from app.common.observability import span
from app.common.settings import A2A_TIMEOUT_SECONDS, ORCHESTRATOR
from app.guardrails.auth import auth_headers

logger = logging.getLogger(__name__)


class OrchestratorError(RuntimeError):
    """Raised when the orchestrator cannot complete a request."""


@dataclass
class OrchestratorResult:
    operation: str
    summary: str = ""
    agent_calls: list[dict[str, Any]] = field(default_factory=list)

    def called(self, agent_name: str) -> bool:
        """Whether ``agent_name`` actually ran (guardrail refusals excluded)."""
        return any(
            call.get("agent") == agent_name
            and not (isinstance(call.get("response"), dict) and call["response"].get("guardrail"))
            for call in self.agent_calls
        )

    def agent_response(self, agent_name: str) -> Any:
        """Return the latest response of ``agent_name``, decoded when it is JSON.

        Calls refused by an orchestrator guardrail never reached the agent and
        are skipped.
        """
        for call in reversed(self.agent_calls):
            response = call.get("response")
            if isinstance(response, dict) and response.get("guardrail"):
                continue
            if call.get("agent") == agent_name:
                return decode_json(response)
        raise OrchestratorError(f"The orchestrator did not call {agent_name}")


def decode_json(value: Any) -> Any:
    """Decode a JSON document that may be wrapped in prose or a code fence."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        start, end = value.find("{"), value.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(value[start:end + 1])
            except json.JSONDecodeError:
                pass
    return value


def _final_text(response) -> tuple[str, str | None]:
    """Return the final text of an A2A response and an error, if it failed."""
    if response.HasField("message"):
        return get_message_text(response.message), None

    task = response.task
    status_text = (
        get_message_text(task.status.message)
        if task.status.HasField("message") else ""
    )
    if task.status.state != TaskState.TASK_STATE_COMPLETED:
        state = TaskState.Name(task.status.state)
        return "", status_text or f"Orchestrator task ended in state {state}"

    artifact_texts = [get_artifact_text(artifact) for artifact in task.artifacts]
    return (artifact_texts[-1] if artifact_texts else status_text), None


async def call_orchestrator(
    operation: str,
    payload: dict[str, Any],
    *,
    timeout: float = A2A_TIMEOUT_SECONDS,
) -> OrchestratorResult:
    request_text = json.dumps({"operation": operation, **payload}, default=str)
    session_id = payload.get("run_id") or payload.get("thread_id")
    with span(
        f"orchestrator.{operation}",
        as_type="agent",
        session_id=session_id,
        input=payload,
        metadata={"operation": operation},
    ) as observation:
        result = await _send_to_orchestrator(operation, request_text, timeout)
        observation.update(
            output={
                "summary": result.summary,
                "agents_called": [call.get("agent") for call in result.agent_calls],
            },
        )
        return result


async def _send_to_orchestrator(
    operation: str, request_text: str, timeout: float,
) -> OrchestratorResult:
    request = SendMessageRequest(
        message=new_text_message(request_text, role=Role.ROLE_USER),
    )

    final_response = None
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=10.0),
            headers=auth_headers(),
        ) as http_client:
            client = await create_client(
                ORCHESTRATOR.agent_url,
                client_config=ClientConfig(streaming=False, httpx_client=http_client),
            )
            try:
                async for response in client.send_message(request):
                    final_response = response
            finally:
                await client.close()
    except (A2AClientError, httpx.HTTPError) as exc:
        raise OrchestratorError(f"Orchestrator request failed: {exc}") from exc

    if final_response is None:
        raise OrchestratorError("The orchestrator returned no response")

    text, error = _final_text(final_response)
    if error:
        raise OrchestratorError(error)

    envelope = decode_json(text)
    if not isinstance(envelope, dict):
        raise OrchestratorError("The orchestrator returned an invalid result envelope")

    if envelope.get("guardrail") and envelope.get("error"):
        raise OrchestratorError(f"Request rejected by guardrail: {envelope['error']}")

    logger.debug("Orchestrator result for %s: %s", operation, envelope)
    return OrchestratorResult(
        operation=envelope.get("operation", operation),
        summary=str(envelope.get("summary") or ""),
        agent_calls=list(envelope.get("agent_calls") or []),
    )
