"""MCP server exposing the audit report generation tools."""
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.audit.repository import save_result
from app.common.mcp_server import create_mcp_server, run_mcp_server
from app.common.run_store import StepOutcome, get_run, run_step
from app.common.settings import REPORTING
from app.database import SessionLocal
from app.guardrails.invoice import responsible_ai_report, sanitize_tool_response
from app.reporting_agent.report_template import render_html_report

load_dotenv()

logger = logging.getLogger(__name__)

REPORT_STEP = "generate_report"
VALIDATION_OUTCOME_STEPS = (
    "calculate_outcome",
    "record_missing_reference",
    "record_technical_failure",
)

mcp = create_mcp_server(
    REPORTING,
    instructions=(
        "Generates the JSON and HTML audit report for a validated invoice "
        "workflow run and persists the audit record in PostgreSQL."
    ),
)


def to_dict(value: Any) -> dict:
    """Convert dictionaries, Pydantic models, or plain objects to dictionaries."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return value.copy()
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "__dict__"):
        return {key: val for key, val in vars(value).items() if not key.startswith("_")}
    return {}


def _reports_dir(rules: dict) -> Path:
    report_settings = rules.get("reporting", rules.get("report", {})) or {}
    configured_dir = os.getenv("REPORTS_DIR")
    output_dir = Path(
        configured_dir
        or report_settings.get("output_dir", report_settings.get("directory", "reports"))
    )
    if not output_dir.is_absolute():
        output_dir = Path.cwd() / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def _report_stem(invoice: dict, invoice_id: str) -> str:
    source_name = invoice.get("file_name") or invoice.get("file_path")
    stem = Path(str(source_name)).stem if source_name else invoice_id
    if not stem or stem in {".", ".."}:
        stem = invoice_id
    return re.sub(r"[^A-Za-z0-9_.-]", "_", stem)


def _severity_counts(discrepancies: list[dict]) -> dict[str, int]:
    counts = {"low": 0, "medium": 0, "high": 0}
    for discrepancy in discrepancies:
        severity = str(discrepancy.get("severity", "medium")).lower()
        counts[severity if severity in counts else "medium"] += 1
    return counts


def _invoice_section(invoice: dict, invoice_id: str) -> dict:
    section = {
        "invoice_id": invoice_id,
        "file_path": invoice.get("file_path"),
        "file_checksum": invoice.get("file_checksum"),
        "extraction_method": invoice.get("extraction_method"),
        "raw_extracted_text": invoice.get("raw_extracted_text"),
        "translated_text": invoice.get("translated_text"),
        "source_language": invoice.get("source_language"),
        "translation_confidence": invoice.get("translation_confidence"),
        "invoice_number": invoice.get("invoice_number"),
        "vendor_name": invoice.get("vendor_name"),
        "po_number": invoice.get("po_number"),
        "invoice_date": invoice.get("invoice_date"),
        "currency": invoice.get("currency"),
        "subtotal": invoice.get("subtotal"),
        "tax_amount": invoice.get("tax_amount"),
        "total_amount": invoice.get("total_amount"),
        "lines": [to_dict(line) for line in invoice.get("lines", [])],
        "extracted_raw": invoice.get("extracted_raw", {}),
        "pre_translation_fields": invoice.get("pre_translation_fields", {}),
        "translated_fields": invoice.get("translated_fields", {}),
    }
    for key, value in invoice.items():
        section.setdefault(key, value)
    return section


def _generate_report(state: dict) -> StepOutcome:
    invoice = to_dict(state.get("invoice"))
    if not invoice:
        raise ValueError("Invoice data is missing from the workflow run.")

    thread_id = state.get("thread_id") or invoice.get("thread_id")
    discrepancies = [to_dict(item) for item in state.get("discrepancies", []) or []]
    human_feedback = [to_dict(item) for item in state.get("human_feedback", []) or []]
    erp = state.get("erp") or {}
    invoice_id = str(invoice.get("invoice_id", "unknown"))
    output_dir = _reports_dir(state.get("rules", {}) or {})
    stem = _report_stem(invoice, invoice_id)
    counts = _severity_counts(discrepancies)
    invoice_section = _invoice_section(invoice, invoice_id)

    report = {
        "report_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "thread_id": thread_id,
        "invoice": invoice_section,
        "validation": {
            "status": state.get("validation_status", "incomplete"),
            "recommendation": state.get("recommendation", "review"),
            "discrepancy_counts": counts,
            "discrepancies": discrepancies,
            "missing_fields": state.get("missing_fields", []),
            "internal_errors": state.get("internal_errors", []),
            "technical_failure": state.get("technical_failure", False),
        },
        "erp": {
            "request": state.get("reference_request", {}),
            "request_succeeded": state.get("erp_request_succeeded"),
            "error": state.get("erp_error"),
            "purchase_order": erp.get("purchase_order"),
            "vendor": erp.get("vendor"),
            "sku_records": erp.get("sku_records", {}),
            "reference_errors": state.get("reference_errors", []),
        },
        "human_feedback": human_feedback,
        "responsible_ai": responsible_ai_report(state),
    }

    report_path = output_dir / f"{stem}_report.json"
    report_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    html_report = render_html_report(
        invoice, invoice_section["lines"], discrepancies, counts,
        {**state, "responsible_ai": report["responsible_ai"]},
    )
    html_path = output_dir / f"{stem}_report.html"
    html_path.write_text(html_report, encoding="utf-8")

    db = SessionLocal()
    try:
        save_result(
            db=db,
            state={
                **state,
                "thread_id": thread_id,
                "report": report,
                "html_report": html_report,
            },
            report_path=report_path,
        )
    except Exception:
        db.rollback()
        logger.exception("Could not persist audit data for invoice %s", invoice_id)
        raise
    finally:
        db.close()

    return StepOutcome(
        update={
            "report": report,
            "report_path": str(report_path),
            "html_report_path": str(html_path),
        },
        summary={
            "invoice_id": invoice_id,
            "validation_status": report["validation"]["status"],
            "recommendation": report["validation"]["recommendation"],
            "discrepancy_counts": counts,
            "report_path": str(report_path),
            "html_report_path": str(html_path),
            "human_review_required": report["responsible_ai"]["human_review_required"],
        },
    )


@mcp.tool()
def generate_report(run_id: str) -> dict:
    """Generate the JSON and HTML audit reports and persist the audit record.

    Requires a completed validation outcome for the run. Stores the invoice,
    line items, discrepancies, and human feedback in the audit database.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(
        run_id, REPORT_STEP, _generate_report, requires_any=VALIDATION_OUTCOME_STEPS,
    )


@mcp.tool()
def get_report_summary(run_id: str) -> dict:
    """Return the report paths and validation outcome recorded for a run.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    run = get_run(run_id)
    validation = (run.state.get("report") or {}).get("validation", {})
    return sanitize_tool_response({
        "run_id": run.run_id,
        "report_generated": run.has_completed(REPORT_STEP),
        "validation_status": validation.get("status"),
        "recommendation": validation.get("recommendation"),
        "report_path": run.state.get("report_path"),
        "html_report_path": run.state.get("html_report_path"),
    })


def main() -> None:
    run_mcp_server(mcp, REPORTING)


if __name__ == "__main__":
    main()
