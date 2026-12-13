"""Langfuse tracing for the A2A / MCP agent topology.

Every container calls :func:`init_observability` at startup (through
``configure_logging``). Tracing is optional: without ``LANGFUSE_PUBLIC_KEY`` and
``LANGFUSE_SECRET_KEY`` every helper here is a no-op, and a tracing failure
never affects the invoice workflow.

Trace context crosses container boundaries as W3C ``traceparent``/``baggage``
headers, injected by the httpx instrumentation (A2A and MCP clients) and
extracted by the Starlette instrumentation (A2A and MCP servers). The result is
one Langfuse trace per request, grouped into a session by ``run_id``.
"""
import logging
import os
from contextlib import ExitStack, contextmanager
from typing import Any, Iterator

from starlette.applications import Starlette

logger = logging.getLogger(__name__)

_client = None
_initialized = False


def _enabled_by_env() -> bool:
    return bool(
        os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")
    ) and os.getenv("LANGFUSE_TRACING_ENABLED", "true").lower() != "false"


def _instrument(label: str, factory) -> None:
    try:
        factory().instrument()
    except Exception as exc:
        logger.warning("Tracing instrumentation %s unavailable: %s", label, exc)


def init_observability() -> None:
    """Configure Langfuse and the instrumentations. Safe to call repeatedly."""
    global _client, _initialized
    if _initialized:
        return
    _initialized = True
    if not _enabled_by_env():
        logger.info("Langfuse tracing disabled (LANGFUSE_* keys not set)")
        return

    try:
        from langfuse import Langfuse

        _client = Langfuse(
            environment=os.getenv("LANGFUSE_TRACING_ENVIRONMENT", "development"),
            release=os.getenv("LANGFUSE_RELEASE"),
        )
    except Exception as exc:
        logger.warning("Langfuse disabled: %s", exc)
        return

    def adk():
        from openinference.instrumentation.google_adk import GoogleADKInstrumentor
        return GoogleADKInstrumentor()

    def langchain():
        from openinference.instrumentation.langchain import LangChainInstrumentor
        return LangChainInstrumentor()

    def httpx_client():
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        return HTTPXClientInstrumentor()

    _instrument("google-adk", adk)
    _instrument("langchain/langgraph", langchain)
    _instrument("httpx", httpx_client)
    logger.info("Langfuse tracing enabled")


def instrument_app(app: Starlette) -> None:
    """Instrument the actual app, including classes imported before startup."""
    if _client is None:
        return
    try:
        from fastapi import FastAPI
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.starlette import StarletteInstrumentor

        if isinstance(app, FastAPI):
            FastAPIInstrumentor.instrument_app(app)
        else:
            StarletteInstrumentor.instrument_app(app)
    except Exception:
        logger.warning("HTTP server tracing unavailable", exc_info=True)


class _NoopSpan:
    def update(self, **_: Any) -> None:
        return None

    def score(self, *_: Any, **__: Any) -> None:
        return None


class _Span:
    def __init__(self, observation) -> None:
        self._observation = observation

    def update(self, **fields: Any) -> None:
        try:
            self._observation.update(**fields)
        except Exception:
            logger.warning("Langfuse span update failed", exc_info=True)

    def score(self, name: str, value: Any, comment: str | None = None) -> None:
        """Attach a score to the trace this span belongs to."""
        try:
            self._observation.score_trace(
                name=name,
                value=value,
                data_type="CATEGORICAL" if isinstance(value, str) else "NUMERIC",
                comment=comment,
            )
        except Exception:
            logger.warning("Langfuse score failed", exc_info=True)


@contextmanager
def span(
    name: str,
    *,
    as_type: str = "span",
    session_id: str | None = None,
    input: Any = None,
    metadata: dict[str, Any] | None = None,
    **extra: Any,
) -> Iterator[_Span | _NoopSpan]:
    """Open a Langfuse observation; yields a handle with ``update``/``score``.

    Exceptions raised in the body are recorded on the span and re-raised.
    """
    if _client is None:
        yield _NoopSpan()
        return

    stack = ExitStack()
    try:
        if session_id:
            try:
                from langfuse import propagate_attributes

                stack.enter_context(propagate_attributes(
                    session_id=session_id, as_baggage=True,
                ))
            except Exception:
                logger.warning("Langfuse session propagation failed", exc_info=True)

        try:
            observation = stack.enter_context(_client.start_as_current_observation(
                name=name, as_type=as_type, input=input, metadata=metadata, **extra,
            ))
        except Exception:
            logger.warning("Langfuse span %s could not start", name, exc_info=True)
            yield _NoopSpan()
            return

        handle = _Span(observation)
        try:
            yield handle
        except BaseException as exc:
            handle.update(level="ERROR", status_message=str(exc)[:500])
            raise
    finally:
        try:
            stack.close()
        except Exception:
            logger.warning("Langfuse span %s could not end", name, exc_info=True)
