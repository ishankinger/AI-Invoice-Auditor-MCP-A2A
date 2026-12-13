"""
Right half of the review page: the editable correction form.

Split into two parts as requested:
  1. Invoice details  - extracted header fields (not addable/removable)
  2. Line items        - a list of items, each with 5 fields, individually
                          deletable, plus an "Add item" action.

Ends with reset, revalidate, and reject review actions.
"""

import streamlit as st
from app.api.validation import ValidationAPIError, revalidate_invoice
from app.db.queries import clear_invoice_query_cache, get_invoice_record
from app.utils.state import add_line_item, approve_invoice, delete_line_item, reject_invoice, reset_changes

CURRENCIES = ["EUR", "USD", "GBP"]

def _render_invoice_details(record: dict, form_key: str) -> None:
    """Render the extracted invoice header fields."""
    st.markdown("#### Invoice details")
    st.caption("Extracted fields (you can edit if needed)")

    row1 = st.columns(3)
    with row1[0]:
        record["invoice_no"] = st.text_input("Invoice No.", value=record["invoice_no"], key=f"invoice_no_{form_key}")
    with row1[1]:
        record["vendor_name"] = st.text_input("Vendor name", value=record["vendor_name"], key=f"vendor_name_{form_key}")
    with row1[2]:
        record["amount_total"] = st.text_input("Amount (Total)", value=record["amount_total"], key=f"amount_total_{form_key}")

    row2 = st.columns(3)
    with row2[0]:
        record["po_no"] = st.text_input("PO No.", value=record["po_no"], key=f"po_no_{form_key}")
    with row2[1]:
        record["date"] = st.text_input("Date", value=record["date"], key=f"date_{form_key}")
    with row2[2]:
        current_currency = record["currency"]
        currencies = CURRENCIES if current_currency in CURRENCIES else [current_currency, *CURRENCIES]
        index = currencies.index(current_currency) if current_currency in currencies else 0
        record["currency"] = st.selectbox("Currency", currencies, index=index, key=f"currency_{form_key}")

    row3 = st.columns(3)
    with row3[0]:
        record["vendor_id"] = st.text_input("Vendor ID", value=record["vendor_id"], key=f"vendor_id_{form_key}")
    with row3[1]:
        record["tax_amount"] = st.text_input("Tax amount", value=record["tax_amount"], key=f"tax_amount_{form_key}")
    with row3[2]:
        record["subtotal"] = st.text_input("Subtotal", value=record["subtotal"], key=f"subtotal_{form_key}")

def _render_line_item(index: int, item: dict, record_key: str) -> None:
    """One line item card with its 5 fields + a delete button."""
    with st.container(border=True):
        header_col, delete_col = st.columns([0.85, 0.15])
        with header_col:
            st.markdown(f"**Item {index + 1}**")
        with delete_col:
            st.markdown('<div class="line-item-delete-btn"></div>', unsafe_allow_html=True)
            if st.button(
                "🗑️",
                key=f"delete_item_{record_key}_{index}",
                help="Delete this item",
                use_container_width=True,
            ):
                delete_line_item(index)
                st.rerun()

        top = st.columns(2)
        with top[0]:
            item["item_code"] = st.text_input(
                "Item code", value=item["item_code"], key=f"item_code_{record_key}_{index}"
            )
        with top[1]:
            item["description"] = st.text_input(
                "Description", value=item["description"], key=f"item_desc_{record_key}_{index}"
            )

        bottom = st.columns(3)
        with bottom[0]:
            item["quantity"] = st.text_input(
                "Quantity", value=item["quantity"], key=f"item_qty_{record_key}_{index}"
            )
        with bottom[1]:
            item["unit_price"] = st.text_input(
                "Unit price", value=item["unit_price"], key=f"item_unit_price_{record_key}_{index}"
            )
        with bottom[2]:
            item["line_total"] = st.text_input(
                "Line total", value=item["line_total"], key=f"item_line_total_{record_key}_{index}"
            )

def _render_line_items(record: dict, form_key: str) -> None:
    """Scrollable-by-nature list of editable line items + add-item action."""
    st.markdown(f"#### Line items ({len(record['line_items'])})")
    st.caption("Edit extracted line items from the invoice")

    for index, item in enumerate(record["line_items"]):
        _render_line_item(index, item, form_key)

    if st.button("➕ Add item", key="add_line_item", use_container_width=True):
        add_line_item()
        st.rerun()

def _render_footer_actions() -> None:
    """Render edit actions and reviewer decisions in a two-by-two layout."""
    col1, col2 = st.columns(2)
    with col1:
        if st.button("↩️ Reset changes", use_container_width=True, key="reset_changes_btn"):
            reset_changes()
            st.rerun()
    with col2:
        if st.button("▶ Re-validate", use_container_width=True, key="revalidate_btn"):
            record = st.session_state.invoice_record

            def optional_text(value):
                value = "" if value is None else str(value).strip()
                return value or None

            payload = {
                "source_invoice_id": record["invoice_id"],
                "thread_id": optional_text(record.get("thread_id")),
                "file_path": optional_text(record.get("file_path")),
                "file_checksum": optional_text(record.get("file_checksum")),
                "extraction_method": optional_text(record.get("extraction_method")),
                "source_language": optional_text(record.get("source_language")),
                "raw_extracted_text": record.get("raw_extracted_text") or None,
                "translated_text": record.get("translated_text") or None,
                "translation_confidence": optional_text(record.get("translation_confidence")),
                "extracted_raw": record.get("extracted_raw") or {},
                "invoice_number": optional_text(record.get("invoice_no")),
                "vendor_name": optional_text(record.get("vendor_name")),
                "vendor_id": optional_text(record.get("vendor_id")),
                "po_number": optional_text(record.get("po_no")),
                "invoice_date": optional_text(record.get("date")),
                "currency": optional_text(record.get("currency")),
                "subtotal": optional_text(record.get("subtotal")),
                "tax_amount": optional_text(record.get("tax_amount")),
                "total_amount": optional_text(record.get("amount_total")),
                "lines": [
                    {
                        "line_number": optional_text(item.get("line_number")),
                        "item_code": optional_text(item.get("item_code")),
                        "description": optional_text(item.get("description")),
                        "quantity": optional_text(item.get("quantity")),
                        "unit_price": optional_text(item.get("unit_price")),
                        "line_total": optional_text(item.get("line_total")),
                        "currency": optional_text(item.get("currency")),
                    }
                    for item in record.get("line_items", [])
                ],
                "corrected_by": "Streamlit auditor",
            }

            try:
                with st.spinner("Re-validating the edited invoice…"):
                    result = revalidate_invoice(payload)
                clear_invoice_query_cache()
                st.session_state.selected_invoice_id = (
                    result.get("invoice_number") or result["invoice_id"]
                )
                st.session_state.invoice_record = get_invoice_record(
                    st.session_state.selected_invoice_id
                )
                st.session_state.review_form_revision += 1
                st.session_state.pending_toast = (
                    "Re-validation complete: "
                    f"{result.get('validation_status', 'incomplete')} · "
                    f"{result.get('recommendation', 'manual_review')}"
                )
                st.rerun()
            except ValidationAPIError as exc:
                st.error(str(exc))

    col3, col4 = st.columns(2)
    with col3:
        if st.button("✅ Approve", use_container_width=True, type="primary", key="approve_btn"):
            approve_invoice(st.session_state.selected_invoice_id)
            st.session_state.pending_toast = "Invoice approved."
            st.rerun()
    with col4:
        if st.button("⛔ Reject", use_container_width=True, key="reject_btn"):
            reject_invoice(st.session_state.selected_invoice_id)
            st.session_state.pending_toast = "Invoice moved to Rejected."
            st.rerun()

def render_review_form(record: dict) -> None:
    """Public entry point rendering the whole right-hand editable form."""
    form_key = f"{record.get('invoice_id', 'invoice')}_{st.session_state.review_form_revision}"
    _render_invoice_details(record, form_key)
    st.markdown("<hr class='section-divider'/>", unsafe_allow_html=True)
    _render_line_items(record, form_key)
    st.markdown("<hr class='section-divider'/>", unsafe_allow_html=True)
    _render_footer_actions()
