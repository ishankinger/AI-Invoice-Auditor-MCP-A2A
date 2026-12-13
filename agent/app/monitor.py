"""Watch the incoming directory and hand stable invoices to the orchestrator agent."""
import os
from dotenv import load_dotenv

from app.monitoring.invoice_monitor import InvoiceMonitor
from app.utilities.logging_config import configure_logging

load_dotenv()


def main() -> None:
    configure_logging()
    monitor = InvoiceMonitor(
        incoming_dir=os.getenv("INCOMING_DIR", "incoming"),
        output_dir=os.getenv("OUTPUT_DIR", "output"),
        poll_seconds=float(os.getenv("POLL_SECONDS", "5")),
        stable_scans=int(os.getenv("FILE_STABILITY_SCANS", "2")),
    )
    monitor.run_forever()


if __name__ == "__main__":
    main()
