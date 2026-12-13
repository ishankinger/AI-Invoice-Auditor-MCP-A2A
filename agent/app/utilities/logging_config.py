import logging
import os


class SensitiveDataFilter(logging.Filter):
    """Mask personal data and secrets in log records (Responsible AI policy)."""

    def filter(self, record: logging.LogRecord) -> bool:
        from app.guardrails.detectors import redact
        from app.guardrails.policy import guardrails_enabled, section

        try:
            if not guardrails_enabled():
                return True
            message = record.getMessage()
            redacted, counts = redact(message, section("pii").get("log_redact_types"))
            if counts:
                record.msg, record.args = redacted, None
        except Exception:  # noqa: BLE001, S110 - a log filter must never raise or log
            pass
        return True


def configure_logging(level: str | None = None) -> None:
    level = level or os.getenv("LOG_LEVEL", "INFO")
    handler = logging.StreamHandler()
    handler.addFilter(SensitiveDataFilter())
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format=(
            "%(asctime)s | %(levelname)s | "
            "%(name)s | %(message)s"
        ),
        handlers=[handler],
    )
    # Every service entry point configures logging, so tracing starts here too.
    from app.common.observability import init_observability

    init_observability()
