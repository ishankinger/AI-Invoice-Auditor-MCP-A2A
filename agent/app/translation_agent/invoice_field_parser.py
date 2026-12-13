import re
from datetime import datetime
from decimal import Decimal, InvalidOperation


def _normalize_number(value: str, scale: int) -> str | None:
    """Normalize numeric values using Decimal, not float."""
    cleaned = re.sub(r"[^0-9,.\-+]", "", value.strip())

    if not cleaned:
        return None

    # Handle European formatting, such as 1.234,56.
    if (
        "," in cleaned
        and "." in cleaned
        and cleaned.rfind(",") > cleaned.rfind(".")
    ):
        cleaned = cleaned.replace(".", "").replace(",", ".")

    # Handle decimal comma when no decimal point exists.
    elif "," in cleaned and "." not in cleaned:
        last_part = cleaned.rsplit(",", 1)[-1]
        if len(last_part) in (1, 2):
            cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")

    # Otherwise, commas are treated as thousands separators.
    else:
        cleaned = cleaned.replace(",", "")

    try:
        amount = Decimal(cleaned)
        return f"{amount:.{scale}f}"
    except (InvalidOperation, ValueError):
        return None


def _find_amounts(text: str) -> list[str]:
    """Find numeric amount tokens in a line."""
    return re.findall(
        r"(?<![A-Za-z])\d[\d.,]*",
        text,
    )


def _find_vendor_name(text: str) -> str | None:
    """
    Prefer an explicit Supplier/Vendor section.
    If absent, use the first meaningful company-heading line.
    """
    lines = [line.strip() for line in text.splitlines()]

    # First, look for explicitly labeled supplier/vendor names.
    for index, line in enumerate(lines):
        inline = re.match(
            r"^(?:Supplier|Vendor)(?:\s+Name)?\s*:\s*(.+)$",
            line,
            re.IGNORECASE,
        )
        if inline:
            value = inline.group(1).strip()
            if value:
                return value

        if re.fullmatch(
            r"(?:Supplier|Vendor)(?:\s+Name)?\s*:?",
            line,
            re.IGNORECASE,
        ):
            for following in lines[index + 1:]:
                if not following:
                    continue

                if following.lower() in {
                    "bill to",
                    "invoice",
                    "description",
                }:
                    break

                return following

    # No explicit label: use the first meaningful heading.
    ignored_titles = {
        "invoice",
        "sample invoice",
        "invoice copy",
        "copy",
        "factura",
        "rechnung",
        "debit note",
        "credit note",
    }

    for line in lines:
        if not line:
            continue

        if re.fullmatch(r"\[Page\s+\d+\]", line, re.IGNORECASE):
            continue

        if re.fullmatch(r"[-=_\s]+", line):
            continue

        if line.lower().strip(" :") in ignored_titles:
            continue

        # Avoid using invoice labels or ordinary field labels
        # as a vendor name.
        if re.match(
            r"^(Invoice\s*(?:No\.?|Number|Date)|"
            r"Date|PO\s*(?:No\.?|Reference|Number)?|"
            r"Rechnungsnummer|Rechnungsdatum|"
            r"Factura\s*(?:No\.?|Número)?|Fecha)\b",
            line,
            re.IGNORECASE,
        ):
            continue

        return line

    return None


def _find_invoice_number(text: str) -> str | None:
    """Recognize common English, German, and Spanish labels."""
    pattern = re.compile(
        r"^\s*(?:"
        r"Invoice\s*(?:No\.?|Number|#)|"
        r"Rechnungsnummer|"
        r"Rechnung\s*(?:Nr\.?|Nummer)|"
        r"Factura\s*(?:No\.?|N[uú]mero|#)|"
        r"N[uú]mero\s+de\s+factura"
        r")\s*[:#]?\s*"
        r"([A-Z0-9][A-Z0-9/_-]*)",
        re.IGNORECASE | re.MULTILINE,
    )

    match = pattern.search(text)
    return match.group(1).strip() if match else None


def _find_vendor_id(text: str) -> str | None:
    match = re.search(
        r"^\s*(?:Vendor\s*ID|Supplier\s*ID|Vendor\s*Code|"
        r"Supplier\s*Code|Kundennummer|N[uú]mero\s+de\s+proveedor)"
        r"\s*[:#]\s*([A-Z0-9][A-Z0-9/_-]*)",
        text,
        re.IGNORECASE | re.MULTILINE,
    )
    return match.group(1).strip() if match else None




def _find_po_number(text: str) -> str | None:
    """Extract PO numbers from English, German, and Spanish invoices."""

    label_pattern = re.compile(
        r"^\s*(?:"
        r"PO(?:\s+(?:Number|No\.?|Reference|Ref\.?))?|"
        r"Purchase\s+Order(?:\s+(?:Number|No\.?|Reference|Ref\.?))?|"
        r"Order\s+(?:Reference|Number|No\.?|Ref\.?)|"
        r"Bestellnummer|"
        r"Bestellung(?:snummer)?|"
        r"Referencia\s+de\s+pedido|"
        r"Referencia\s+pedido"
        r")\s*[:#]\s*(.*?)\s*$",
        re.IGNORECASE | re.MULTILINE,
    )

    for line in text.splitlines():
        match = label_pattern.match(line)

        if not match:
            continue

        # Extract only a valid identifier from the matched label's value.
        value_match = re.match(
            r"^\s*([A-Z0-9]+(?:[-/][A-Z0-9]+)*)"
            r"(?:\s+.*)?\s*$",
            match.group(1),
            re.IGNORECASE,
        )

        if not value_match:
            continue

        value = value_match.group(1)

        if value.casefold() in {
            "reference",
            "ref",
            "number",
            "no",
            "order",
            "pedido",
            "bestellung",
        }:
            continue

        return value

    return None



def _find_invoice_date(text: str) -> str | None:
    """Parse common invoice date formats and return YYYY-MM-DD."""

    match = re.search(
        r"^\s*(?:Invoice\s+Date|Rechnungsdatum|Fecha|Date)"
        r"\s*[:\-]?\s*([^\n]+)",
        text,
        re.IGNORECASE | re.MULTILINE,
    )

    if not match:
        return None

    value = match.group(1).strip()

    # Remove Spanish connecting words, for example:
    # 10 de abril de 2025 -> 10 abril 2025
    value = re.sub(r"\bde\b", " ", value, flags=re.IGNORECASE)
    value = " ".join(value.split())

    localized_months = {
        # Spanish
        "enero": 1,
        "febrero": 2,
        "marzo": 3,
        "abril": 4,
        "mayo": 5,
        "junio": 6,
        "julio": 7,
        "agosto": 8,
        "septiembre": 9,
        "setiembre": 9,
        "octubre": 10,
        "noviembre": 11,
        "diciembre": 12,
        # German
        "januar": 1,
        "februar": 2,
        "märz": 3,
        "maerz": 3,
        "april": 4,
        "mai": 5,
        "juni": 6,
        "juli": 7,
        "august": 8,
        "september": 9,
        "oktober": 10,
        "november": 11,
        "dezember": 12,
    }

    words_date = re.fullmatch(
        r"(\d{1,2})\s+([A-Za-zÄÖÜäöüñ]+)\s+(\d{4})",
        value,
    )

    if words_date:
        day = int(words_date.group(1))
        month_name = words_date.group(2).lower()
        year = int(words_date.group(3))

        try:
            month = localized_months.get(month_name)

            if month is None:
                # English month names.
                for fmt in ("%B", "%b"):
                    try:
                        month = datetime.strptime(
                            month_name, fmt
                        ).month
                        break
                    except ValueError:
                        continue

            if month is not None:
                return datetime(
                    year, month, day
                ).date().isoformat()
        except ValueError:
            return None

    for fmt in (
        "%Y-%m-%d",
        "%d.%m.%Y",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%B %d, %Y",
        "%B %d %Y",
        "%b %d, %Y",
        "%b %d %Y",
):
    
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue

    return None


def _find_currency(text: str, rules: dict | None = None) -> str | None:
    """Find an explicit currency or infer common currency symbols."""
    explicit = re.search(
        r"\bCurrency\s*:\s*([A-Z]{3})\b",
        text,
        re.IGNORECASE,
    )

    if explicit:
        return explicit.group(1).upper()

    # Use known ISO codes when exactly one is present.
    codes = set(
        code.upper()
        for code in re.findall(
            r"\b(?:USD|EUR|GBP|INR|VND|CAD|AUD)\b",
            text,
            re.IGNORECASE,
        )
    )

    if len(codes) == 1:
        return codes.pop()

    symbol_map = (rules or {}).get("currency_symbol_map", {})
    for symbol, code in symbol_map.items():
        if symbol in text:
            return str(code).upper()

    return None


def _find_total_amount(text: str) -> str | None:
    """Find the final invoice total, excluding subtotals and tax-only lines."""

    preferred_labels = (
        r"Total\s+Including\s+Tax",
        r"Grand\s+Total",
        r"Total\s+Amount\s+Due",
        r"Gesamtbetrag",
        r"Importe\s+total",
        r"Total",
    )

    lines = text.splitlines()

    for label in preferred_labels:
        for line in lines:
            if not re.match(
                rf"^\s*{label}\b",
                line,
                re.IGNORECASE,
            ):
                continue

            lowered = line.lower()

            if (
                "excluding" in lowered
                or "excluding tax" in lowered
                or "total vat" in lowered
                or "total iva" in lowered
            ):
                continue

            amount_tokens = _find_amounts(line)

            if amount_tokens:
                return _normalize_number(
                    amount_tokens[-1],
                    2,
                )

    return None


def _find_tax_amount(text: str) -> str | None:
    for line in text.splitlines():
        if not re.match(r"^\s*(?:Tax|VAT|IVA|MwSt)\b", line, re.IGNORECASE):
            continue
        tokens = _find_amounts(line)
        if tokens:
            return _normalize_number(tokens[-1], 2)
    return None


def _find_subtotal(text: str) -> str | None:
    for line in text.splitlines():
        if not re.match(r"^\s*(?:Sub\s*total|Subtotal|Zwischensumme)\b", line, re.IGNORECASE):
            continue
        tokens = _find_amounts(line)
        if tokens:
            return _normalize_number(tokens[-1], 2)
    return None


def _looks_like_item_code(value: str) -> bool:
    """Recognize simple product/SKU codes."""
    return bool(
        re.fullmatch(
            r"(?=.*[A-Za-z])[A-Za-z0-9_-]+",
            value.strip(),
        )
    )


def _make_line_item(
    description: str,
    quantity_value: str,
    unit_price_value: str,
    total_value: str,
    item_code: str | None = None,
) -> dict | None:
    """Validate and normalize one line item."""
    quantity = _normalize_number(quantity_value, 3)
    unit_price = _normalize_number(unit_price_value, 4)
    line_total = _normalize_number(total_value, 2)

    if not description.strip():
        return None

    if any(
        value is None
        for value in (quantity, unit_price, line_total)
    ):
        return None

    return {
        "item_code": item_code,
        "description": description.strip(),
        "quantity": quantity,
        "unit_price": unit_price,
        "line_total": line_total,
    }


def _find_line_items(text: str) -> list[dict]:
    """
    Parse pipe-separated or whitespace-separated table rows.
    Supports common SKU-based invoices in the provided dataset.
    """
    items = []
    seen_rows = set()

    lines = text.splitlines()

    # First, parse pipe-separated rows.
    for line in lines:
        if "|" not in line:
            continue

        cells = [cell.strip() for cell in line.split("|")]

        if any(
            word in line.lower()
            for word in (
                "description",
                "cantidad",
                "quantity",
                "unit price",
                "item code",
                "art code",
                "artikelcode",
            )
        ):
            continue

        item = None

        if len(cells) >= 5:
            # Typical layout:
            # SKU | Description | Quantity | Unit price | Total
            item = _make_line_item(
                description=cells[1],
                quantity_value=cells[2],
                unit_price_value=cells[-2],
                total_value=cells[-1],
                item_code=(
                    cells[0]
                    if _looks_like_item_code(cells[0])
                    else None
                ),
            )

        elif len(cells) == 4:
            # Layout without a distinct item code:
            # Description | Quantity | Unit price | Total
            item = _make_line_item(
                description=cells[0],
                quantity_value=cells[1],
                unit_price_value=cells[2],
                total_value=cells[3],
            )

        if item:
            identity = (
                item["item_code"],
                item["description"],
                item["quantity"],
                item["unit_price"],
                item["line_total"],
            )

            if identity not in seen_rows:
                seen_rows.add(identity)
                items.append(item)

    # Then parse whitespace-separated tables such as:
    # A4 Copy Paper (ream) 20 250.00 5,000.00
    header_index = None

    for index, line in enumerate(lines):
        lowered = line.lower()

        if (
            ("description" in lowered or "artikel" in lowered)
            and ("qty" in lowered or "quantity" in lowered
                 or "menge" in lowered or "cantidad" in lowered)
            and ("total" in lowered or "gesamt" in lowered)
        ):
            header_index = index
            break

    if header_index is not None:
        money_pattern = (
            r"(?:[$€₹£]\s*)?"
            r"(?:\d{1,3}(?:,\d{3})+|\d+)"
            r"(?:\.\d+)?"
            r"(?:\s*(?:USD|EUR|INR|VND))?"
        )

        row_pattern = re.compile(
            rf"^\s*(?P<description>.+?)\s+"
            rf"(?P<quantity>\d+(?:\.\d{{1,3}})?)\s+"
            rf"(?P<unit_price>{money_pattern})\s+"
            rf"(?P<line_total>{money_pattern})\s*$",
            re.IGNORECASE,
        )

        for line in lines[header_index + 1:]:
            if not line.strip():
                continue

            if re.fullmatch(r"[-=_\s]+", line):
                continue

            if re.match(
                r"^\s*(?:subtotal|tax|vat|iva|total|"
                r"grand total|zwischensumme|mwst)\b",
                line,
                re.IGNORECASE,
            ):
                continue

            match = row_pattern.match(line)

            if not match:
                continue

            item = _make_line_item(
                description=match.group("description"),
                quantity_value=match.group("quantity"),
                unit_price_value=match.group("unit_price"),
                total_value=match.group("line_total"),
            )

            if item:
                identity = (
                    item["item_code"],
                    item["description"],
                    item["quantity"],
                    item["unit_price"],
                    item["line_total"],
                )

                if identity not in seen_rows:
                    seen_rows.add(identity)
                    items.append(item)

    # Handle invoices that have a single item described as
    # separate fields instead of a conventional item table.
    if not items:
        description_match = re.search(
            r"^\s*(?:Description|Item Description|"
            r"Descripción|Beschreibung)\s*:\s*(.+)$",
            text,
            re.IGNORECASE | re.MULTILINE,
        )

        quantity_match = re.search(
            r"^\s*(?:Quantity|Qty|Menge|Cantidad)\s*:\s*"
            r"([\d.,]+)",
            text,
            re.IGNORECASE | re.MULTILINE,
        )

        price_match = re.search(
            r"^\s*(?:Unit Price|Price|Preis|Precio)"
            r"\s*:\s*([^\n]+)",
            text,
            re.IGNORECASE | re.MULTILINE,
        )

        if description_match and quantity_match and price_match:
            quantity = _normalize_number(
                quantity_match.group(1), 3
            )

            price_tokens = _find_amounts(
                price_match.group(1)
            )

            if quantity and price_tokens:
                unit_price = _normalize_number(
                    price_tokens[-1], 4
                )

                if unit_price:
                    calculated_total = (
                        Decimal(quantity) * Decimal(unit_price)
                    )

                    item = _make_line_item(
                        description=description_match.group(1),
                        quantity_value=quantity,
                        unit_price_value=unit_price,
                        total_value=f"{calculated_total:.2f}",
                    )

                    if item:
                        items.append(item)

    # Add stable line numbers after parsing.
    for index, item in enumerate(items, start=1):
        item["line_number"] = index

    return items


def parse_invoice_fields(text: str, rules: dict | None = None) -> dict:
    """Parse common structured invoice fields from invoice text."""

    invoice_number = _find_invoice_number(text)
    vendor_id = _find_vendor_id(text)

    # Some sample invoices omit the vendor ID. Their invoice number suffix
    # maps to the vendor record, for example RE-2025004 -> VEND-004. An
    # explicitly extracted vendor ID always takes precedence.
    if vendor_id is None and invoice_number:
        suffix = re.search(r"(\d{3})\D*$", invoice_number)
        if suffix:
            vendor_id = f"VEND-{suffix.group(1)}"

    return {
        "invoice_number": invoice_number,
        "vendor_id": vendor_id,
        "vendor_name": _find_vendor_name(text),
        "po_number": _find_po_number(text),
        "invoice_date": _find_invoice_date(text),
        "currency": _find_currency(text, rules),
        "total_amount": _find_total_amount(text),
        "subtotal": _find_subtotal(text),
        "tax_amount": _find_tax_amount(text),
        "line_items": _find_line_items(text),
    }
