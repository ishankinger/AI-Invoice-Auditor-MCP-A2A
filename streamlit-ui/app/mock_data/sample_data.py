# Dummy / mock data used to populate the Human Review page.
# In a real app this would come from a backend API or database.

# Invoices grouped by their review status, shown as the three sidebar sections.
SIDEBAR_SECTIONS = {
    "approved": {
        "label": "Approved",
        "icon": "✅",
        "color": "#22c55e",
        "invoices": [
            {"id": "INV-1038", "amount": "€1,250.00"},
            {"id": "INV-1037", "amount": "€2,300.00"},
            {"id": "INV-1035", "amount": "€4,120.00"},
            {"id": "INV-1031", "amount": "€890.00"},
            {"id": "INV-1028", "amount": "€7,640.00"},
        ],
    },
    "manual_review": {
        "label": "Manual Review",
        "icon": "⚠️",
        "color": "#f59e0b",
        "invoices": [
            {"id": "INV-1042", "amount": "€4,850.00"},
            {"id": "INV-1041", "amount": "$3,210.00"},
            {"id": "INV-1040", "amount": "€6,720.00"},
            {"id": "INV-1039", "amount": "€1,980.00"},
            {"id": "INV-1036", "amount": "€2,430.00"},
        ],
    },
    "rejected": {
        "label": "Rejected",
        "icon": "⛔",
        "color": "#ef4444",
        "invoices": [
            {"id": "INV-1034", "amount": "€5,120.00"},
            {"id": "INV-1033", "amount": "$1,450.00"},
            {"id": "INV-1032", "amount": "€3,780.00"},
            {"id": "INV-1030", "amount": "€920.00"},
            {"id": "INV-1029", "amount": "€11,300.00"},
        ],
    },
}

# Default / fallback invoice shown when the app first loads.
DEFAULT_INVOICE_ID = "INV-1042"

# Full extracted record (invoice details + line items) for each invoice id.
# Only INV-1042 mirrors the design pixel-for-pixel; the rest reuse a generic
# template so every invoice in the sidebar can still be opened.
_GENERIC_TEMPLATE = {
    "invoice_no": None,  # filled in dynamically per invoice
    "vendor_name": "Global Freight GmbH",
    "amount_total": "4850.00",
    "po_no": "PO-7821",
    "date": "2024-03-15",
    "currency": "EUR",
    "vendor_address": ["Hafenstrasse 12", "20095 Hamburg", "Germany", "VAT: DE123456789"],
    "bill_to": ["ABC Logistics Ltd.", "100 Business Park", "London, UK"],
    "payment_terms": "30 days",
    "line_items": [
        {
            "item_code": "FRT-001",
            "description": "International freight service",
            "quantity": "40",
            "unit_price": "120.00",
            "line_total": "4800.00",
        },
        {
            "item_code": "FRT-002",
            "description": "Fuel surcharge",
            "quantity": "1",
            "unit_price": "50.00",
            "line_total": "50.00",
        },
    ],
}

def get_invoice_record(invoice_id: str) -> dict:
    """Return a fresh copy of the mock extracted record for an invoice id."""
    record = {
        **_GENERIC_TEMPLATE,
        "invoice_no": invoice_id,
        "line_items": [dict(item) for item in _GENERIC_TEMPLATE["line_items"]],
    }
    return record

def get_invoice_status_badge(invoice_id: str) -> str:
    """Return a human readable review status label for the top badge."""
    for section in SIDEBAR_SECTIONS.values():
        if any(inv["id"] == invoice_id for inv in section["invoices"]):
            if section["label"] == "Approved":
                return "Approved"
            if section["label"] == "Rejected":
                return "Rejected"
            return "Needs review"
    return "Needs review"

# Dummy content shown inside the popup dialogs opened from the top nav buttons.
DIALOG_CONTENT = {
    "Reasoning": {
        "icon": "📋",
        "body": (
            "The AI flagged this invoice for manual review because the vendor "
            "name on the document did not exactly match the vendor record on "
            "file, and the PO number required a secondary confirmation. "
            "Confidence score: 82%."
        ),
    },
    "Discrepancies": {
        "icon": "⚠️",
        "body": (
            "- Line total for item FRT-001 differs from quantity x unit price by €0.00 (OK)\n"
            "- Vendor address could not be fully verified against the master vendor list\n"
            "- PO-7821 was last used 45 days ago, flagged for staleness"
        ),
    },
    "Machine Details": {
        "icon": "⚙️",
        "body": (
            "Model: invoice-extractor-v3.2\n"
            "OCR engine: tesseract-5.1\n"
            "Processed at: 2024-03-16 09:42 UTC\n"
            "Processing time: 2.4s"
        ),
    },
    "Audit History": {
        "icon": "🕒",
        "body": (
            "2024-03-16 09:42 - Invoice ingested and auto-extracted\n"
            "2024-03-16 09:43 - Routed to Manual Review (low confidence match)\n"
            "2024-03-16 10:05 - Opened by reviewer for correction"
        ),
    },
}
