"""Queries for the PostgreSQL-backed invoice review UI."""

import json

import streamlit as st
from sqlalchemy import text

from app.db.session import SessionLocal

STATUS_SECTION_META = {
    "approved": {"label": "Approved", "icon": "✅", "color": "#22c55e"},
    "manual_review": {"label": "Manual Review", "icon": "⚠️", "color": "#f59e0b"},
    "rejected": {"label": "Rejected", "icon": "⛔", "color": "#ef4444"},
}

_STATUS_BADGE_LABELS = {
    "approved": "Approved",
    "rejected": "Rejected",
    "manual_review": "Needs review",
}


def _display(value) -> str:
    """Convert database values to strings suitable for editable text fields."""
    return "" if value is None else str(value)


def _json_object(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except json.JSONDecodeError:
            return {"raw_text": value}
    return {}


def _section_for(recommendation, validation_status, human_decision=None) -> str:
    human_decision = str(human_decision or "").strip().lower()
    if human_decision == "accept":
        return "approved"
    if human_decision == "reject":
        return "rejected"
    recommendation = str(recommendation or "").strip().lower()
    validation_status = str(validation_status or "").strip().lower()
    if recommendation in {"approve", "approved"}:
        return "approved"
    if recommendation in {"reject", "rejected"} or validation_status in {"failed", "rejected"}:
        return "rejected"
    return "manual_review"


@st.cache_data(ttl=30)
def get_invoice_record(invoice_id: str) -> dict:
    """Fetch the latest audit run for an invoice number and its line items."""
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT invoice_id, file_path, extraction_method, source_language,
                   translation_confidence, invoice_number, vendor_name, vendor_id,
                   po_number, invoice_date, currency, subtotal, tax_amount, total_amount,
                   validation_status, recommendation, human_decision, human_decided_at,
                   extracted_raw, thread_id,
                   error_message, translated_text, raw_extracted_text,
                   file_checksum, processed_at
            FROM audit.invoice_audit
            WHERE invoice_number = :invoice_id OR invoice_id::text = :invoice_id
            ORDER BY processed_at DESC
            LIMIT 1
        """), {"invoice_id": invoice_id}).mappings().first()
        if row is None:
            return {}

        lines = db.execute(text("""
            SELECT line_number, item_code, description, quantity,
                   unit_price, line_total, currency
            FROM audit.invoice_line_items
            WHERE invoice_id = :record_id
            ORDER BY line_number NULLS LAST, id
        """), {"record_id": row["invoice_id"]}).mappings().all()

    extracted_raw = _json_object(row["extracted_raw"])
    extracted_fields = extracted_raw.get("pre_translation_fields") or extracted_raw.get("translated_fields") or {}
    subtotal = row["subtotal"] if row["subtotal"] is not None else extracted_fields.get("subtotal")

    return {
        "invoice_id": str(row["invoice_id"]),
        "invoice_no": _display(row["invoice_number"]),
        "vendor_name": _display(row["vendor_name"]),
        "vendor_id": _display(row["vendor_id"]),
        "amount_total": _display(row["total_amount"]),
        "tax_amount": _display(row["tax_amount"]),
        "po_no": _display(row["po_number"]),
        "date": _display(row["invoice_date"]),
        "currency": _display(row["currency"]).strip(),
        "subtotal": _display(subtotal),
        "file_path": _display(row["file_path"]),
        "file_checksum": _display(row["file_checksum"]),
        "thread_id": _display(row["thread_id"]),
        "extraction_method": _display(row["extraction_method"]),
        "source_language": _display(row["source_language"]),
        "translation_confidence": _display(row["translation_confidence"]),
        "translated_text": _display(row["translated_text"]),
        "raw_extracted_text": _display(row["raw_extracted_text"]),
        "extracted_raw": extracted_raw,
        "validation_status": _display(row["validation_status"]),
        "recommendation": _display(row["recommendation"]),
        "human_decision": _display(row["human_decision"]),
        "line_items": [
            {
                "line_number": _display(line["line_number"]),
                "item_code": _display(line["item_code"]),
                "description": _display(line["description"]),
                "quantity": _display(line["quantity"]),
                "unit_price": _display(line["unit_price"]),
                "line_total": _display(line["line_total"]),
                "currency": _display(line["currency"]).strip(),
            }
            for line in lines
        ],
    }


def clear_invoice_query_cache() -> None:
    """Clear cached invoice data after an agent revalidation completes."""
    for query in (
        get_invoice_record,
        get_sidebar_sections,
        get_default_invoice_id,
        get_invoice_status_badge,
        get_machine_details,
        get_discrepancies,
        get_reasoning,
        get_audit_history,
    ):
        query.clear()


@st.cache_data(ttl=30)
def get_sidebar_sections() -> dict:
    """Fetch the newest audit run per invoice, grouped by recommendation."""
    with SessionLocal() as db:
        rows = db.execute(text("""
            SELECT DISTINCT ON (COALESCE(invoice_number, invoice_id::text))
                   invoice_id, invoice_number, currency, total_amount,
                   validation_status, recommendation, human_decision, processed_at
            FROM audit.invoice_audit
            ORDER BY COALESCE(invoice_number, invoice_id::text),
                     processed_at DESC, invoice_id DESC
        """)).mappings().all()

    sections = {
        key: {**meta, "invoices": []}
        for key, meta in STATUS_SECTION_META.items()
    }
    for row in rows:
        section_key = _section_for(row["recommendation"], row["validation_status"], row["human_decision"])
        currency = str(row["currency"] or "").strip()
        amount = row["total_amount"]
        formatted_amount = f"{currency} {amount}".strip() if amount is not None else "Amount unavailable"
        sections[section_key]["invoices"].append({
            "id": row["invoice_number"] or str(row["invoice_id"]),
            "invoice_id": str(row["invoice_id"]),
            "amount": formatted_amount,
            "processed_at": row["processed_at"],
        })

    for section in sections.values():
        section["invoices"].sort(key=lambda item: item["processed_at"], reverse=True)
    return sections


@st.cache_data(ttl=30)
def get_invoice_status_badge(invoice_id: str) -> str:
    """Get the label used by the invoice status pill."""
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT validation_status, recommendation, human_decision
            FROM audit.invoice_audit
            WHERE invoice_number = :invoice_id OR invoice_id::text = :invoice_id
            ORDER BY processed_at DESC
            LIMIT 1
        """), {"invoice_id": invoice_id}).mappings().first()
    if row is None:
        return "Unknown"
    section = _section_for(row["recommendation"], row["validation_status"], row["human_decision"])
    return _STATUS_BADGE_LABELS[section]


@st.cache_data(ttl=30)
def get_default_invoice_id() -> str:
    """Select the most recent manual-review invoice, or newest invoice."""
    sections = get_sidebar_sections()
    for key in ("manual_review", "approved", "rejected"):
        invoices = sections[key]["invoices"]
        if invoices:
            return invoices[0]["id"]
    return ""


@st.cache_data(ttl=30)
def get_machine_details(invoice_id: str) -> dict:
    """Fetch extraction and validation metadata for the latest audit run."""
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT extraction_method, source_language, translation_confidence,
                   validation_status, recommendation, thread_id, processed_at,
                   error_message
            FROM audit.invoice_audit
            WHERE invoice_number = :invoice_id OR invoice_id::text = :invoice_id
            ORDER BY processed_at DESC
            LIMIT 1
        """), {"invoice_id": invoice_id}).mappings().first()
    return dict(row) if row else {}


@st.cache_data(ttl=30)
def get_discrepancies(invoice_id: str) -> list[dict]:
    """Fetch findings for the latest audit run of an invoice."""
    with SessionLocal() as db:
        rows = db.execute(text("""
            SELECT d.invoice_id, d.field_name, d.invoice_value, d.erp_value,
                   d.absolute_difference, d.deviation_pct, d.severity,
                   d.message, d.detected_at
            FROM audit.discrepancies AS d
            WHERE d.invoice_id = (
                SELECT invoice_id
                FROM audit.invoice_audit
                WHERE invoice_number = :invoice_id OR invoice_id::text = :invoice_id
                ORDER BY processed_at DESC
                LIMIT 1
            )
            ORDER BY d.detected_at, d.id
        """), {"invoice_id": invoice_id}).mappings().all()
    return [dict(row) for row in rows]


@st.cache_data(ttl=30)
def get_reasoning(invoice_id: str) -> dict:
    """Build an explanation from persisted validation outcome and findings."""
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT validation_status, recommendation, error_message, extracted_raw,
                   report
            FROM audit.invoice_audit
            WHERE invoice_number = :invoice_id OR invoice_id::text = :invoice_id
            ORDER BY processed_at DESC
            LIMIT 1
        """), {"invoice_id": invoice_id}).mappings().first()
    if row is None:
        return {}

    raw = _json_object(row["extracted_raw"])
    return {
        "validation_status": row["validation_status"],
        "recommendation": row["recommendation"],
        "error_message": row["error_message"],
        "report_html": row["report"],
        "context": raw.get("reasoning") or raw.get("validation_reason"),
        "findings": get_discrepancies(invoice_id),
    }


def reject_invoice(invoice_id: str) -> None:
    """Append a reviewer rejection on the latest audit record."""
    _set_review_decision(invoice_id, "reject", "Streamlit auditor", None)


def approve_invoice(invoice_id: str) -> None:
    """Append a reviewer acceptance on the latest audit record."""
    _set_review_decision(invoice_id, "accept", "Streamlit auditor", None)


def _set_review_decision(invoice_id: str, decision: str, decided_by: str, reason: str | None) -> None:
    """Persist human decisions separately from AI validation fields."""
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT invoice_id FROM audit.invoice_audit
            WHERE invoice_number = :invoice_id OR invoice_id::text = :invoice_id
            ORDER BY processed_at DESC
            LIMIT 1
        """), {"invoice_id": invoice_id}).mappings().first()
        if row is None:
            raise ValueError(f"Invoice {invoice_id} was not found.")
        db.execute(text("""
            INSERT INTO audit.human_decisions (invoice_id, decision, decided_by, reason)
            VALUES (:record_id, :decision, :decided_by, :reason)
        """), {
            "record_id": row["invoice_id"],
            "decision": decision,
            "decided_by": decided_by,
            "reason": reason,
        })
        db.execute(text("""
            UPDATE audit.invoice_audit
            SET human_decision = :decision, human_decided_at = now()
            WHERE invoice_id = :record_id
        """), {"record_id": row["invoice_id"], "decision": decision})
        db.commit()
    for query in (
        get_sidebar_sections,
        get_invoice_status_badge,
        get_invoice_record,
        get_default_invoice_id,
        get_machine_details,
        get_discrepancies,
        get_reasoning,
        get_audit_history,
    ):
        query.clear()


@st.cache_data(ttl=30)
def get_audit_history(invoice_id: str) -> dict:
    """Return validation runs and a separate chronological human decision history."""
    with SessionLocal() as db:
        selected = db.execute(text("""
            SELECT invoice_id, file_checksum, invoice_number
            FROM audit.invoice_audit
            WHERE invoice_number = :invoice_id OR invoice_id::text = :invoice_id
            ORDER BY processed_at DESC LIMIT 1
        """), {"invoice_id": invoice_id}).mappings().first()
        if selected is None:
            return {"runs": [], "human_decisions": []}

        if selected["file_checksum"]:
            run_filter = "file_checksum = :identity"
            identity = selected["file_checksum"]
        elif selected["invoice_number"]:
            run_filter = "invoice_number = :identity"
            identity = selected["invoice_number"]
        else:
            run_filter = "invoice_id = :identity"
            identity = selected["invoice_id"]
        runs = db.execute(text(f"""
            SELECT invoice_id, invoice_number, validation_status, recommendation,
                   human_decision, error_message, processed_at
            FROM audit.invoice_audit WHERE {run_filter}
            ORDER BY processed_at, invoice_id
        """), {"identity": identity}).mappings().all()

        history = []
        human_decisions = []
        for run in runs:
            record_id = run["invoice_id"]
            findings = db.execute(text("""
                SELECT field_name, severity, message, invoice_value, erp_value, detected_at
                FROM audit.discrepancies WHERE invoice_id = :record_id ORDER BY detected_at, id
            """), {"record_id": record_id}).mappings().all()
            feedback = db.execute(text("""
                SELECT field_name, original_value, corrected_value, corrected_by,
                       reason, corrected_at, revalidated
                FROM audit.human_feedback WHERE invoice_id = :record_id ORDER BY corrected_at, id
            """), {"record_id": record_id}).mappings().all()
            decisions = db.execute(text("""
                SELECT decision, decided_by, reason, decided_at
                FROM audit.human_decisions WHERE invoice_id = :record_id ORDER BY decided_at, id
            """), {"record_id": record_id}).mappings().all()
            human_decisions.extend({**dict(item), "invoice_number": run["invoice_number"]} for item in decisions)
            history.append({
                "invoice_id": str(record_id),
                "invoice_number": run["invoice_number"],
                "validation_status": run["validation_status"],
                "recommendation": run["recommendation"],
                "human_decision": run["human_decision"],
                "error_message": run["error_message"],
                "processed_at": run["processed_at"],
                "findings": [dict(item) for item in findings],
                "feedback": [dict(item) for item in feedback],
            })
    human_decisions.sort(key=lambda item: item["decided_at"])
    return {"runs": history, "human_decisions": human_decisions}
