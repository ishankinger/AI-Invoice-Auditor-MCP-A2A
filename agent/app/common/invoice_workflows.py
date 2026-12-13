"""Run invoice workflows through the orchestrator and verify their outcome."""
import asyncio
import logging

from app.common.observability import span
from app.common.orchestrator_client import OrchestratorError, call_orchestrator
from app.common.run_store import (
    RUN_COMPLETED,
    RUN_FAILED,
    WorkflowRun,
    get_run,
    record_error,
    set_status,
)

logger = logging.getLogger(__name__)

REPORT_STEP = "generate_report"
INDEX_STEP = "index_invoice"


class WorkflowFailedError(RuntimeError):
    """Raised when an invoice workflow ends without a persisted audit report."""

    def __init__(self, run: WorkflowRun, message: str):
        super().__init__(message)
        self.run = run


def _describe_errors(run: WorkflowRun) -> str:
    return "; ".join(
        f"{item.get('step')}: {item.get('error')}" for item in run.errors
    )


async def execute_invoice_workflow(workflow: str, run_id: str) -> WorkflowRun:
    """Run ``workflow`` as one traced unit and score its outcome."""
    with span(
        f"invoice.{workflow}",
        as_type="chain",
        session_id=run_id,
        input={"workflow": workflow, "run_id": run_id},
        metadata={"workflow": workflow},
    ) as observation:
        try:
            run = await _execute_invoice_workflow(workflow, run_id)
        except WorkflowFailedError as exc:
            observation.update(output={"status": "failed", "errors": exc.run.errors})
            observation.score("workflow_success", 0, comment=str(exc)[:500])
            raise
        state = run.state
        observation.update(
            output={
                "status": "completed",
                "validation_status": state.get("validation_status"),
                "recommendation": state.get("recommendation"),
                "completed_steps": run.completed_steps,
                "errors": run.errors,
            },
        )
        observation.score("workflow_success", 1)
        if state.get("recommendation"):
            observation.score("recommendation", str(state["recommendation"]))
        return run


async def _execute_invoice_workflow(workflow: str, run_id: str) -> WorkflowRun:
    """Ask the orchestrator to run ``workflow`` and return the final run state.

    Success is decided from the persisted run state rather than the LLM's
    summary: the audit report must have been generated and stored.
    """
    try:
        result = await call_orchestrator(workflow, {"run_id": run_id})
        logger.info("Orchestrator finished %s run %s: %s", workflow, run_id, result.summary)
    except OrchestratorError as exc:
        logger.error("Orchestrator failed for %s run %s: %s", workflow, run_id, exc)
        await asyncio.to_thread(record_error, run_id, "orchestrator", str(exc))

    run = await asyncio.to_thread(get_run, run_id)
    if not run.has_completed(REPORT_STEP):
        await asyncio.to_thread(set_status, run_id, RUN_FAILED)
        raise WorkflowFailedError(
            run,
            _describe_errors(run)
            or "The workflow stopped before the audit report was generated",
        )

    if not run.has_completed(INDEX_STEP):
        logger.warning(
            "Run %s produced an audit report but was not indexed for chat: %s",
            run_id,
            _describe_errors(run) or "indexing step was not executed",
        )
    await asyncio.to_thread(set_status, run_id, RUN_COMPLETED)
    return run
