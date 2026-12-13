"""Deterministic comparison helpers used by the validation tools."""
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

FIELD_ALIASES = {
    "invoice_no": "invoice_number",
    "qty": "quantity",
    "total": "line_total",
}


def to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def field_value(record: dict, configured_field: str) -> Any:
    return record.get(FIELD_ALIASES.get(configured_field, configured_field))


def has_bad_type(value: Any, expected: str) -> bool:
    if expected == "str":
        return not isinstance(value, str)
    if expected == "date":
        if isinstance(value, date):
            return False
        try:
            date.fromisoformat(str(value))
            return False
        except (TypeError, ValueError):
            return True
    if expected in {"float", "number", "numeric"}:
        return to_decimal(value) is None
    return False


def percent_difference(actual: Decimal, expected: Decimal) -> Decimal | None:
    if expected == 0:
        return Decimal("0") if actual == 0 else None
    return abs(actual - expected) / abs(expected) * Decimal("100")



def optional_str(value: Any) -> str | None:
    return str(value) if value is not None else None



def _first_value(record: dict, *keys: str) -> Any:
    for key in keys:
        if record.get(key) is not None:
            return record[key]
    return None


def _normalize_code(value: Any) -> str:
    return str(value).strip().casefold() if value is not None else ""



def _po_lines(purchase_order: dict) -> list[dict]:
    return (
        purchase_order.get("lines")
        or purchase_order.get("po_lines")
        or purchase_order.get("items")
        or []
    )

# handles an auditor correcting extracted data in the UI.
def audit_critical_fields(invoice: dict, purchase_order: dict, rules: dict) -> list[dict]:
    """Compare invoice currency, quantities, and unit prices with the PO.

    Each value outside its configured tolerance produces one discrepancy row.
    Invoice lines are matched to PO lines by item code.
    """
    findings: list[dict] = []
    tolerances = rules.get("tolerances", {})
    currency_map = rules.get("currency_symbol_map", {})

    def add_finding(field_name, invoice_value, erp_value, difference,
                    deviation_pct, message, severity="medium"):
        findings.append({
            "field_name": field_name,
            "invoice_value": optional_str(invoice_value),
            "erp_value": optional_str(erp_value),
            "absolute_difference": optional_str(difference),
            "deviation_pct": optional_str(deviation_pct),
            "severity": severity,
            "message": message,
            "source": "audit_critical_fields",
        })

    def normalized_currency(value):
        if value is None:
            return None
        value = str(value).strip()
        return str(currency_map.get(value, value)).strip().upper()

    invoice_currency = normalized_currency(invoice.get("currency"))
    po_currency_value = _first_value(purchase_order, "currency")
    po_currency = normalized_currency(po_currency_value)
    if invoice_currency and po_currency and invoice_currency != po_currency:
        add_finding(
            "currency", invoice.get("currency"), po_currency_value, None, None,
            "Invoice currency differs from PO currency", severity="high",
        )

    reference_lines = _po_lines(purchase_order)
    for index, line in enumerate(invoice.get("lines", []), start=1):
        item_code = _first_value(line, "item_code", "sku", "sku_code")
        if not item_code:
            continue

        matching_line = next(
            (
                po_line for po_line in reference_lines
                if _normalize_code(_first_value(po_line, "item_code", "sku", "sku_code"))
                == _normalize_code(item_code)
            ),
            None,
        )
        if not matching_line:
            continue

        comparisons = (
            ("quantity", _first_value(line, "quantity", "qty"),
             _first_value(matching_line, "quantity", "qty", "ordered_qty"),
             "quantity_difference_percent", "quantity"),
            ("unit_price", _first_value(line, "unit_price"),
             _first_value(matching_line, "unit_price", "price", "unit_cost"),
             "price_difference_percent", "unit price"),
        )
        for field_name, invoice_value, erp_value, tolerance_key, label in comparisons:
            actual = to_decimal(invoice_value)
            expected = to_decimal(erp_value)
            if actual is None or expected is None:
                continue

            difference = abs(actual - expected)
            deviation_pct = (
                difference / abs(expected) * Decimal("100")
                if expected != 0 else (Decimal("0") if difference == 0 else None)
            )
            tolerance_pct = Decimal(str(tolerances.get(tolerance_key, 0)))
            allowed = abs(expected) * tolerance_pct / Decimal("100")
            if difference > allowed:
                add_finding(
                    f"lines[{index}].{field_name}", invoice_value, erp_value,
                    difference, deviation_pct,
                    f"Invoice {label} differs from PO {label} beyond the configured tolerance",
                )

    return findings
