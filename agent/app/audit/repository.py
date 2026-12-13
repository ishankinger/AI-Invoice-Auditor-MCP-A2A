
import json
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session


def _get(obj, key, default=None):
    """Read a value from either a dictionary or an object."""
    if isinstance(obj, dict):
        return obj.get(key, default)

    return getattr(obj, key, default)


def _json_value(value):
    """Convert a value to JSON-compatible data."""
    if value is None:
        return {}

    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {"raw_text": value}

    return value


def get_invoice_id_by_checksum(db: Session, checksum: str):
    return db.execute(
        text("SELECT invoice_id FROM audit.invoice_audit WHERE file_checksum = :checksum ORDER BY processed_at DESC LIMIT 1"),
        {"checksum": checksum},
    ).scalar_one_or_none()


def save_failure(db: Session, file_path, checksum, error: str) -> None:
    """Record a detected invoice that failed before successful audit."""
    invoice_id = uuid4()
    try:
        db.execute(text("""
            ALTER TABLE audit.invoice_audit
            DROP CONSTRAINT IF EXISTS invoice_audit_file_checksum_key
        """))
        db.execute(text("""
            INSERT INTO audit.invoice_audit (
                invoice_id, file_path, file_checksum, validation_status,
                recommendation, error_message, processed_at
            ) VALUES (
                :invoice_id, :file_path, :file_checksum, 'failed',
                'reject', :error_message, NOW()
            )
        """), {
            "invoice_id": invoice_id,
            "file_path": str(file_path),
            "file_checksum": checksum,
            "error_message": error[:4000],
        })
        db.commit()
    except Exception:
        db.rollback()
        raise


def save_result(db: Session, state: dict, report_path=None) -> None:
    """
    Persist invoice data, line items, discrepancies, and human feedback.

    Expected state keys:
        invoice
        validation_status
        recommendation
        discrepancies
        human_feedback (optional)
        thread_id (optional)
    """
    invoice = state.get("invoice", {})

    if not invoice:
        raise ValueError("Invoice data is missing from graph state.")

    supplied_invoice_id = _get(invoice, "invoice_id")
    invoice_id = UUID(str(supplied_invoice_id)) if supplied_invoice_id else uuid4()

    lines = _get(invoice, "lines", []) or []
    discrepancies = (
        state.get("discrepancies")
        or _get(state.get("validation_result", {}), "discrepancies", [])
        or []
    )
    feedback_items = state.get("human_feedback", []) or []

    extracted_raw = _json_value(
        _get(invoice, "extracted_raw", {})
    )
    if not isinstance(extracted_raw, dict):
        extracted_raw = {"extracted_value": extracted_raw}
    extracted_raw = {
        **extracted_raw,
        "pre_translation_fields": _get(invoice, "pre_translation_fields", {}),
        "translated_fields": _get(invoice, "translated_fields", {}),
    }

    # If the report contains the final status, prefer the graph state.
    validation_status = state.get("validation_status", "incomplete")
    recommendation = state.get("recommendation", "review")

    if isinstance(validation_status, dict):
        validation_status = validation_status.get(
            "status", "incomplete"
        )

    if isinstance(recommendation, dict):
        recommendation = recommendation.get("recommendation", "review")
    if validation_status == "failed":
        recommendation = "reject"

    try:
        # Existing PostgreSQL volumes do not rerun the initial schema script.
        # Keep them compatible with the current repository fields.
        db.execute(text("""
            ALTER TABLE audit.invoice_audit
            ADD COLUMN IF NOT EXISTS translation_confidence NUMERIC(4,3)
        """))
        db.execute(text("""
            ALTER TABLE audit.invoice_audit
            ADD COLUMN IF NOT EXISTS report TEXT
        """))
        db.execute(text("""
            ALTER TABLE audit.invoice_audit
            ADD COLUMN IF NOT EXISTS subtotal NUMERIC(16,2)
        """))
        db.execute(text("""
            ALTER TABLE audit.invoice_line_items
            ADD COLUMN IF NOT EXISTS currency CHAR(3)
        """))
        # Backfill line currency for records written before it was included in
        # the invoice_line_items INSERT.
        db.execute(text("""
            UPDATE audit.invoice_line_items AS line
            SET currency = invoice.currency
            FROM audit.invoice_audit AS invoice
            WHERE line.invoice_id = invoice.invoice_id
              AND line.currency IS NULL
              AND invoice.currency IS NOT NULL
        """))
        db.execute(text("""
            ALTER TABLE audit.invoice_audit
            DROP CONSTRAINT IF EXISTS invoice_audit_file_checksum_key
        """))
        # Remove the superseded decision table and its discrepancy link from
        # databases that were initialized with the earlier schema version.
        db.execute(text("DROP TABLE IF EXISTS audit.invoice_decisions CASCADE"))
        db.execute(text("""
            ALTER TABLE audit.discrepancies
            DROP COLUMN IF EXISTS decision_id
        """))
        # Every revalidation is a new invoice_audit history row.
        if db.execute(text("""
            SELECT 1 FROM audit.invoice_audit WHERE invoice_id = :invoice_id
        """), {"invoice_id": invoice_id}).scalar_one_or_none():
            invoice_id = uuid4()

        # 1. Save the main invoice record.
        db.execute(
            text("""
                INSERT INTO audit.invoice_audit (
                    invoice_id,
                    file_path,
                    file_checksum,
                    extraction_method,
                    raw_extracted_text,
                    translated_text,
                    source_language,
                    translation_confidence,
                    invoice_number,
                    vendor_name,
                    vendor_id,
                    po_number,
                    invoice_date,
                    currency,
                    subtotal,
                    tax_amount,
                    total_amount,
                    validation_status,
                    recommendation,
                    report,
                    extracted_raw,
                    thread_id,
                    processed_at
                )
                VALUES (
                    :invoice_id,
                    :file_path,
                    :file_checksum,
                    :extraction_method,
                    :raw_extracted_text,
                    :translated_text,
                    :source_language,
                    :translation_confidence,
                    :invoice_number,
                    :vendor_name,
                    :vendor_id,
                    :po_number,
                    :invoice_date,
                    :currency,
                    :subtotal,
                    :tax_amount,
                    :total_amount,
                    :validation_status,
                    :recommendation,
                    :report,
                    CAST(:extracted_raw AS JSONB),
                    :thread_id,
                    NOW()
                )
            """),
            {
                "invoice_id": invoice_id,
                "file_path": _get(invoice, "file_path"),
                "file_checksum": _get(invoice, "file_checksum"),
                "extraction_method": _get(
                    invoice, "extraction_method"
                ),
                "raw_extracted_text": _get(
                    invoice, "raw_extracted_text"
                ),
                "translated_text": _get(invoice, "translated_text"),
                "source_language": _get(invoice, "source_language"),
                "translation_confidence": _get(
                    invoice, "translation_confidence"
                ),
                "invoice_number": _get(invoice, "invoice_number"),
                "vendor_name": _get(invoice, "vendor_name"),
                "vendor_id": _get(invoice, "vendor_id"),
                "po_number": _get(invoice, "po_number"),
                "invoice_date": _get(invoice, "invoice_date"),
                "currency": _get(invoice, "currency"),
                "subtotal": _get(invoice, "subtotal"),
                "tax_amount": _get(invoice, "tax_amount"),
                "total_amount": _get(invoice, "total_amount"),
                "validation_status": validation_status,
                "recommendation": recommendation,
                "report": state.get("html_report"),
                "extracted_raw": json.dumps(
                    extracted_raw, default=str
                ),
                "thread_id": state.get("thread_id"),
            },
        )

        # 2. Store line items under this immutable history row.
        for line in lines:
            db.execute(
                text("""
                    INSERT INTO audit.invoice_line_items (
                        invoice_id,
                        line_number,
                        item_code,
                        description,
                        quantity,
                        unit_price,
                        line_total,
                        currency
                    )
                    VALUES (
                        :invoice_id,
                        :line_number,
                        :item_code,
                        :description,
                        :quantity,
                        :unit_price,
                        :line_total,
                        :currency
                    )
                """),
                {
                    "invoice_id": invoice_id,
                    "line_number": _get(line, "line_number"),
                    "item_code": _get(line, "item_code"),
                    "description": _get(line, "description"),
                    "quantity": _get(line, "quantity"),
                    "unit_price": _get(line, "unit_price"),
                    "line_total": _get(line, "line_total"),
                    "currency": _get(line, "currency") or _get(invoice, "currency"),
                },
            )

        # 3. Append findings; prior audit rows stay intact.
        for item in discrepancies:
            db.execute(
                text("""
                    INSERT INTO audit.discrepancies (
                        invoice_id,
                        field_name,
                        invoice_value,
                        erp_value,
                        absolute_difference,
                        deviation_pct,
                        severity,
                        message,
                        detected_at
                    )
                    VALUES (
                        :invoice_id,
                        :field_name,
                        :invoice_value,
                        :erp_value,
                        :absolute_difference,
                        :deviation_pct,
                        :severity,
                        :message,
                        NOW()
                    )
                """),
                {
                    "invoice_id": invoice_id,
                    "field_name": _get(item, "field_name"),
                    "invoice_value": (
                        None if _get(item, "invoice_value") is None
                        else str(_get(item, "invoice_value"))
                    ),
                    "erp_value": (
                        None
                        if _get(item, "erp_value", _get(item, "expected_value")) is None
                        else str(_get(item, "erp_value", _get(item, "expected_value")))
                    ),
                    "absolute_difference": _get(item, "absolute_difference"),
                    "deviation_pct": _get(item, "deviation_pct"),
                    "severity": _get(item, "severity", "medium"),
                    "message": _get(item, "message"),
                },
            )

        # 4. Save human corrections as audit-history records.
        # These are appended rather than deleted, preserving feedback history.
        for feedback in feedback_items:
            db.execute(
                text("""
                    INSERT INTO audit.human_feedback (
                        invoice_id,
                        field_name,
                        original_value,
                        corrected_value,
                        corrected_by,
                        corrected_at,
                        revalidated
                    )
                    VALUES (
                        :invoice_id,
                        :field_name,
                        :original_value,
                        :corrected_value,
                        :corrected_by,
                        COALESCE(
                            CAST(:corrected_at AS TIMESTAMPTZ),
                            NOW()
                        ),
                        :revalidated
                    )
                """),
                {
                    "invoice_id": invoice_id,
                    "field_name": _get(feedback, "field_name"),
                    "original_value": _get(
                        feedback, "original_value"
                    ),
                    "corrected_value": _get(
                        feedback, "corrected_value"
                    ),
                    "corrected_by": _get(feedback, "corrected_by"),
                    "corrected_at": _get(feedback, "corrected_at"),
                    "revalidated": _get(
                        feedback, "revalidated", False
                    ),
                },
            )

        # Persist all four groups atomically.
        db.commit()

    except Exception:
        db.rollback()
        raise
