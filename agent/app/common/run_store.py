"""Durable workflow state shared by the invoice agents.

The orchestrator passes only a ``run_id`` between agents. Each MCP tool loads
the run state from PostgreSQL, applies its step, and stores the update, so the
invoice data never travels through LLM prompts and every step stays auditable.
"""
import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from app.common.observability import span
from app.database import SessionLocal

logger = logging.getLogger(__name__)

PROCESS_INVOICE = "process_invoice"
REVALIDATE_INVOICE = "revalidate_invoice"

RUN_RUNNING = "running"
RUN_COMPLETED = "completed"
RUN_FAILED = "failed"


class RunNotFoundError(LookupError):
    """Raised when a workflow run does not exist."""


class StepBlocked(RuntimeError):
    """Raised by a step handler when the step cannot run in the current state."""


@dataclass
class WorkflowRun:
    run_id: str
    workflow: str
    status: str
    state: dict[str, Any]
    completed_steps: list[str]
    errors: list[dict[str, Any]]

    def has_completed(self, step: str) -> bool:
        return step in self.completed_steps


@dataclass
class StepOutcome:
    """State update and tool response produced by a workflow step."""

    update: dict[str, Any]
    summary: dict[str, Any] = field(default_factory=dict)
    next_tool: str | None = None


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


def _normalize_run_id(run_id: str) -> str:
    try:
        return str(UUID(str(run_id).strip()))
    except (TypeError, ValueError) as exc:
        raise RunNotFoundError(f"Invalid run_id: {run_id!r}") from exc


def _row_to_run(row) -> WorkflowRun:
    return WorkflowRun(
        run_id=str(row["run_id"]),
        workflow=row["workflow"],
        status=row["status"],
        state=_loads(row["state"], {}),
        completed_steps=_loads(row["completed_steps"], []),
        errors=_loads(row["errors"], []),
    )


def create_run(workflow: str, state: dict[str, Any], run_id: str | None = None) -> str:
    run_id = _normalize_run_id(run_id or uuid4())
    with SessionLocal() as db:
        db.execute(
            text("""
                INSERT INTO audit.workflow_runs (run_id, workflow, status, state)
                VALUES (:run_id, :workflow, :status, CAST(:state AS JSONB))
            """),
            {
                "run_id": run_id,
                "workflow": workflow,
                "status": RUN_RUNNING,
                "state": _dumps(state),
            },
        )
        db.commit()
    return run_id


def get_run(run_id: str) -> WorkflowRun:
    run_id = _normalize_run_id(run_id)
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT run_id, workflow, status, state, completed_steps, errors
                FROM audit.workflow_runs
                WHERE run_id = :run_id
            """),
            {"run_id": run_id},
        ).mappings().first()
    if row is None:
        raise RunNotFoundError(f"Workflow run {run_id} was not found")
    return _row_to_run(row)


def _locked_run(db, run_id: str) -> WorkflowRun:
    row = db.execute(
        text("""
            SELECT run_id, workflow, status, state, completed_steps, errors
            FROM audit.workflow_runs
            WHERE run_id = :run_id
            FOR UPDATE
        """),
        {"run_id": run_id},
    ).mappings().first()
    if row is None:
        raise RunNotFoundError(f"Workflow run {run_id} was not found")
    return _row_to_run(row)


def apply_step(run_id: str, step: str, update: dict[str, Any]) -> WorkflowRun:
    """Merge a step's top-level state update and mark the step completed."""
    run_id = _normalize_run_id(run_id)
    with SessionLocal() as db:
        run = _locked_run(db, run_id)
        run.state.update(update)
        if step not in run.completed_steps:
            run.completed_steps.append(step)
        db.execute(
            text("""
                UPDATE audit.workflow_runs
                SET state = CAST(:state AS JSONB),
                    completed_steps = CAST(:completed_steps AS JSONB),
                    updated_at = now()
                WHERE run_id = :run_id
            """),
            {
                "run_id": run_id,
                "state": _dumps(run.state),
                "completed_steps": _dumps(run.completed_steps),
            },
        )
        db.commit()
    return run


def record_error(run_id: str, step: str, message: str) -> None:
    run_id = _normalize_run_id(run_id)
    with SessionLocal() as db:
        run = _locked_run(db, run_id)
        run.errors.append({"step": step, "error": message[:4000]})
        db.execute(
            text("""
                UPDATE audit.workflow_runs
                SET errors = CAST(:errors AS JSONB), updated_at = now()
                WHERE run_id = :run_id
            """),
            {"run_id": run_id, "errors": _dumps(run.errors)},
        )
        db.commit()


def set_status(run_id: str, status: str) -> None:
    with SessionLocal() as db:
        db.execute(
            text("""
                UPDATE audit.workflow_runs
                SET status = :status, updated_at = now()
                WHERE run_id = :run_id
            """),
            {"run_id": _normalize_run_id(run_id), "status": status},
        )
        db.commit()


def run_step(
    run_id: str,
    step: str,
    handler: Callable[[dict[str, Any]], StepOutcome],
    *,
    requires: Iterable[str] = (),
    requires_any: Iterable[str] = (),
    workflow_requires: Mapping[str, Iterable[str]] | None = None,
) -> dict[str, Any]:
    """Execute one idempotent workflow step and return a compact tool result.

    ``workflow_requires`` adds prerequisites that only apply to runs of a
    given workflow. A step that already completed for the run is not executed
    again, which keeps append-only steps such as discrepancy collection safe
    when an agent repeats a tool call. The result is returned to an LLM
    agent, so untrusted strings in it are bounded and neutralized.
    """
    from app.guardrails.invoice import sanitize_tool_response

    return sanitize_tool_response(_run_step(
        run_id, step, handler,
        requires=requires,
        requires_any=requires_any,
        workflow_requires=workflow_requires,
    ))


def _run_step(
    run_id: str,
    step: str,
    handler: Callable[[dict[str, Any]], StepOutcome],
    *,
    requires: Iterable[str] = (),
    requires_any: Iterable[str] = (),
    workflow_requires: Mapping[str, Iterable[str]] | None = None,
) -> dict[str, Any]:
    try:
        run = get_run(run_id)
    except RunNotFoundError as exc:
        return {"status": "failed", "step": step, "error": str(exc)}

    response = {"run_id": run.run_id, "step": step}
    if run.has_completed(step):
        return {**response, "status": "already_completed"}

    required = [*requires, *(workflow_requires or {}).get(run.workflow, ())]
    missing = [name for name in required if not run.has_completed(name)]
    any_of = list(requires_any)
    if any_of and not any(run.has_completed(name) for name in any_of):
        missing.append(" or ".join(any_of))
    if missing:
        return {
            **response,
            "status": "blocked",
            "error": f"Complete these steps first: {', '.join(missing)}",
        }

    with span(
        step,
        as_type="tool",
        session_id=run.run_id,
        input={"run_id": run.run_id, "workflow": run.workflow},
        metadata={"step": step, "workflow": run.workflow},
    ) as observation:
        try:
            outcome = handler(run.state)
        except StepBlocked as exc:
            observation.update(level="WARNING", status_message=str(exc), output={"status": "blocked"})
            return {**response, "status": "blocked", "error": str(exc)}
        except Exception as exc:
            logger.exception("Step %s failed for run %s", step, run.run_id)
            record_error(run.run_id, step, str(exc))
            observation.update(level="ERROR", status_message=str(exc))
            return {**response, "status": "failed", "error": str(exc)}

        apply_step(run.run_id, step, outcome.update)
        response.update({"status": "completed", **outcome.summary})
        if outcome.next_tool:
            response["next_tool"] = outcome.next_tool
        observation.update(output=response)
        return response
