"""Request and response models of the API gateway."""
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

THREAD_ID_PATTERN = r"^[A-Za-z0-9:_.\-]{1,128}$"


class ChatRequest(BaseModel):
    # The configurable RAI policy applies a stricter limit; this is a hard cap.
    query: str = Field(min_length=1, max_length=8000)
    thread_id: str = Field(default="default", pattern=THREAD_ID_PATTERN)


class InvoiceLine(BaseModel):
    line_number: int | None = None
    item_code: str | None = None
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    line_total: Decimal | None = None
    currency: str | None = None


class RevalidationRequest(BaseModel):
    source_invoice_id: UUID
    thread_id: str | None = None
    file_path: str | None = None
    file_checksum: str | None = None
    extraction_method: str | None = None
    source_language: str | None = None
    raw_extracted_text: str | None = None
    translated_text: str | None = None
    translation_confidence: Decimal | None = None
    extracted_raw: dict[str, Any] | None = None
    invoice_number: str | None = None
    vendor_id: str | None = None
    vendor_name: str | None = None
    po_number: str | None = None
    invoice_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    tax_amount: Decimal | None = None
    total_amount: Decimal | None = None
    lines: list[InvoiceLine] = Field(default_factory=list)
    corrected_by: str | None = None
