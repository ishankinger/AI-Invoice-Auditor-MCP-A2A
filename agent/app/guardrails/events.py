"""Audit trail of Responsible AI guardrail decisions.

Every decision is written to the ``rai.audit`` logger and the current trace.
Services attached to the data network (API gateway, RAG agent, MCP servers)
also persist it in ``audit.rai_events``; the A2A-only agent containers cannot
reach PostgreSQL and record to logs and traces only.
"""
import json
import logging
from typing import Any

from app.common.observability import span

logger = logging.getLogger("rai.audit")


def record_rai_event(
    source: str,
    event_type: str,
    action: str,
    *,
    details: dict[str, Any] | None = None,
    run_id: str | None = None,
    thread_id: str | None = None,
    persist: bool = False,
) -> None:
    """Record a guardrail decision. Never raises.

    ``details`` must not contain the raw sensitive text that triggered the
    guardrail; pass pattern names, categories, and counts instead.
    """
    event = {
        "source": source,
        "event_type": event_type,
        "action": action,
        "run_id": run_id,
        "thread_id": thread_id,
        "details": details or {},
    }
    try:
        logger.warning("RAI event %s", json.dumps(event, default=str))
        with span(
            f"rai.{event_type}",
            as_type="guardrail",
            session_id=run_id or thread_id,
            input={"source": source, "action": action},
            metadata=event,
        ):
            pass
    except Exception:
        logger.debug("RAI event trace failed", exc_info=True)

    if persist:
        _persist(event)


def _persist(event: dict[str, Any]) -> None:
    try:
        from sqlalchemy import text

        from app.database import SessionLocal

        with SessionLocal() as db:
            db.execute(
                text("""
                    INSERT INTO audit.rai_events
                        (source, event_type, action, run_id, thread_id, details)
                    VALUES (:source, :event_type, :action, CAST(:run_id AS UUID),
                            :thread_id, CAST(:details AS JSONB))
                """),
                {**event, "details": json.dumps(event["details"], default=str)},
            )
            db.commit()
    except Exception:
        logger.warning("Could not persist RAI event %s", event["event_type"], exc_info=True)
