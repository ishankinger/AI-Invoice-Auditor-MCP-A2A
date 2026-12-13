"""Apply the idempotent audit schema before the agent services start."""
import logging
from pathlib import Path

from app.database import engine
from app.utilities.logging_config import configure_logging

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent / "audit_schema.sql"


def migrate() -> None:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with engine.begin() as connection:
        connection.exec_driver_sql(sql)
    logger.info("Audit schema is up to date")


if __name__ == "__main__":
    configure_logging()
    migrate()
