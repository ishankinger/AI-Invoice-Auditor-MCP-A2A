"""Build revalidation runs from reviewer-edited invoice data."""
import json
import os
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from app.api.schemas import RevalidationRequest
from app.audit.repository import _json_value
from app.database import SessionLocal

HEADER_FIELDS = (
    "invoice_number", "vendor_id", "vendor_name", "po_number",
    "invoice_date", "currency", "subtotal", "tax_amount", "total_amount",
)
LINE_FIELDS = (
    "line_number", "item_code", "description", "quantity",
    "unit_price", "line_total", "currency",
)


class SourceInvoiceNotFound(LookupError):
    """Raised when the audited invoice being corrected does not exist."""


def _string_value(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value).strip()


def _feedback_value(value: Any) -> str:
    if value is None or value == "":
        return "[cleared]"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def _feedback(field_name, original_value, corrected_value, corrected_by) -> dict:
    return {
        "field_name": field_name,
        "original_value": original_value,
        "corrected_value": corrected_value,
        "corrected_by": corrected_by,
        "revalidated": True,
    }


def _pair_lines(original_lines: list[dict], edited_lines: list[dict]):
    """Match edited lines to original lines; return pairs and unmatched indexes."""
    unmatched_old = set(range(len(original_lines)))
    unmatched_new = set(range(len(edited_lines)))
    pairs = []

    def match_by(field: str) -> None:
        for new_index in sorted(unmatched_new):
            value = _string_value(edited_lines[new_index].get(field))
            if not value:
                continue
            old_index = next(
                (
                    index for index in sorted(unmatched_old)
                    if _string_value(original_lines[index].get(field)) == value
                ),
                None,
            )
            if old_index is not None:
                pairs.append((old_index, new_index))
                unmatched_old.remove(old_index)
                unmatched_new.remove(new_index)

    # Stable item codes first, so deleting a row does not make every following
    # row look edited; then line numbers, e.g. for a corrected item code.
    match_by("item_code")
    match_by("line_number")

    # Remaining rows are paired by position to capture edits on records with
    # neither a stable item code nor a line number.
    for old_index, new_index in zip(
        sorted(unmatched_old), sorted(unmatched_new), strict=False
    ):
        pairs.append((old_index, new_index))
        unmatched_old.remove(old_index)
        unmatched_new.remove(new_index)

    return pairs, unmatched_old, unmatched_new


def make_feedback(
    original: dict,
    original_lines: list[dict],
    edited: dict,
    corrected_by: str,
) -> list[dict]:
    feedback = []
    for field in HEADER_FIELDS:
        before = _string_value(original.get(field))
        after = _string_value(edited.get(field))
        if before != after:
            feedback.append(_feedback(field, before, _feedback_value(after), corrected_by))

    edited_lines = edited.get("lines", [])
    pairs, unmatched_old, unmatched_new = _pair_lines(original_lines, edited_lines)

    for old_index, new_index in pairs:
        before_line = original_lines[old_index]
        after_line = edited_lines[new_index]
        for field in LINE_FIELDS:
            before = _string_value(before_line.get(field))
            after = _string_value(after_line.get(field))
            if before != after:
                feedback.append(_feedback(
                    f"lines[{old_index + 1}].{field}", before,
                    _feedback_value(after), corrected_by,
                ))

    for old_index in sorted(unmatched_old):
        feedback.append(_feedback(
            f"lines[{old_index + 1}]",
            _feedback_value(original_lines[old_index]),
            "[deleted]",
            corrected_by,
        ))
    for new_index in sorted(unmatched_new):
        feedback.append(_feedback(
            f"lines[{new_index + 1}]",
            None,
            _feedback_value(edited_lines[new_index]),
            corrected_by,
        ))
    return feedback


def _load_source(source_id) -> tuple[dict, list[dict]]:
    with SessionLocal() as db:
        source = db.execute(text("""
            SELECT invoice_id, file_path, file_checksum, extraction_method,
                   raw_extracted_text, translated_text, source_language,
                   translation_confidence, invoice_number, vendor_name,
                   vendor_id, po_number, invoice_date, currency, subtotal,
                   tax_amount, total_amount, extracted_raw, thread_id
            FROM audit.invoice_audit
            WHERE invoice_id = :invoice_id
        """), {"invoice_id": source_id}).mappings().first()
        if source is None:
            raise SourceInvoiceNotFound(f"Invoice audit record {source_id} was not found")
        lines = [dict(row) for row in db.execute(text("""
            SELECT line_number, item_code, description, quantity,
                   unit_price, line_total, currency
            FROM audit.invoice_line_items
            WHERE invoice_id = :invoice_id
            ORDER BY line_number NULLS LAST, id
        """), {"invoice_id": source_id}).mappings().all()]
    return dict(source), lines


def build_revalidation_state(payload: RevalidationRequest, run_id: str) -> dict:
    """Return the initial workflow-run state for a reviewer revalidation."""
    source_id = payload.source_invoice_id
    source, original_lines = _load_source(source_id)

    source_raw = _json_value(source["extracted_raw"])
    if not isinstance(source_raw, dict):
        source_raw = {}
    raw_subtotal = (
        (source_raw.get("pre_translation_fields") or {}).get("subtotal")
        or (source_raw.get("translated_fields") or {}).get("subtotal")
    )
    original = {
        **source,
        "subtotal": source["subtotal"] if source["subtotal"] is not None else raw_subtotal,
    }
    edited_subtotal = (
        payload.subtotal if "subtotal" in payload.model_fields_set else raw_subtotal
    )
    corrected_by = (payload.corrected_by or "").strip()[:128] or "Streamlit auditor"

    lines = []
    for index, line_model in enumerate(payload.lines, start=1):
        line = line_model.model_dump(mode="json")
        line["line_number"] = line.get("line_number") or index
        line["currency"] = line.get("currency") or payload.currency
        lines.append(line)

    # Revalidations stay on the source invoice's conversation thread so that
    # every audit version of an invoice shares one history.
    thread_id = (
        str(source["thread_id"] or "").strip()
        or f"invoice-review:{source_id}:{run_id}"
    )
    invoice = {
        "invoice_id": str(uuid4()),
        "file_path": source["file_path"],
        "file_name": os.path.basename(source["file_path"] or "invoice"),
        "file_checksum": source["file_checksum"],
        "extraction_method": source["extraction_method"],
        "raw_extracted_text": source["raw_extracted_text"],
        "translated_text": source["translated_text"],
        "source_language": source["source_language"],
        "translation_confidence": source["translation_confidence"],
        "invoice_number": payload.invoice_number,
        "vendor_name": payload.vendor_name,
        "vendor_id": payload.vendor_id,
        "po_number": payload.po_number,
        "invoice_date": payload.invoice_date.isoformat() if payload.invoice_date else None,
        "currency": payload.currency,
        "subtotal": edited_subtotal,
        "tax_amount": payload.tax_amount,
        "total_amount": payload.total_amount,
        "lines": lines,
        "line_items": lines,
        "extracted_raw": source_raw,
        "pre_translation_fields": source_raw.get("pre_translation_fields", {}),
        "translated_fields": source_raw.get("translated_fields", {}),
        "thread_id": thread_id,
    }
    feedback = make_feedback(original, original_lines, invoice, corrected_by)

    return {
        "source_invoice_id": str(source_id),
        "thread_id": thread_id,
        "invoice": invoice,
        "human_feedback": feedback,
    }
