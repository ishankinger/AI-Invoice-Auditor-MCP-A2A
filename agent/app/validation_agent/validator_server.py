"""MCP server exposing the invoice validation tools.

The tools follow the validation flow: receive_invoice -> internal_validation ->
read_references -> call_erp -> (record_technical_failure | check_business_references)
-> (record_missing_reference | business_validation -> calculate_outcome).
Every response contains ``next_tool`` until the validation outcome is recorded.
"""
import json
import os
from decimal import Decimal
from uuid import uuid4

from dotenv import load_dotenv
from langchain_aws import ChatBedrockConverse
from langchain_core.messages import HumanMessage, SystemMessage

from app.common.mcp_server import create_mcp_server, run_mcp_server
from app.common.run_store import (
    PROCESS_INVOICE,
    StepBlocked,
    StepOutcome,
    get_run,
    run_step,
)
from app.common.settings import VALIDATION
from app.erp.http_client import ERPInterfaceError, MockERPHttpClient
from app.guardrails.events import record_rai_event
from app.guardrails.invoice import (
    apply_human_oversight,
    minimize_invoice_for_llm,
    sanitize_tool_response,
)
from app.prompts.loader import load_prompt
from app.utilities.rule_loader import load_rules
from app.validation_agent.checks import (
    audit_critical_fields,
    field_value,
    has_bad_type,
    percent_difference,
    to_decimal,
)

load_dotenv()

RECEIVE = "receive_invoice"
TRANSLATE_STEP = "translate_invoice"
INTERNAL = "internal_validation"
READ_REFERENCES = "read_references"
CALL_ERP = "call_erp"
CHECK_REFERENCES = "check_business_references"
TECHNICAL_FAILURE = "record_technical_failure"
MISSING_REFERENCE = "record_missing_reference"
BUSINESS = "business_validation"
OUTCOME = "calculate_outcome"
OUTCOME_STEPS = (OUTCOME, MISSING_REFERENCE, TECHNICAL_FAILURE)

BUSINESS_VALIDATION_PROMPT = load_prompt("invoice_business_validation_prompt.json")
EMPTY_ERP = {"purchase_order": None, "vendor": None, "sku_records": {}}

mcp = create_mcp_server(
    VALIDATION,
    instructions=(
        "Validates an invoice workflow run against configured rules and ERP "
        "reference data. Follow the next_tool value of each tool response."
    ),
)


def _outcome_summary(update: dict) -> dict:
    return {
        "validation_complete": True,
        "validation_status": update.get("validation_status"),
        "recommendation": update.get("recommendation"),
    }


def _receive_invoice(state: dict) -> StepOutcome:
    invoice = dict(state.get("invoice") or {})
    if not invoice:
        raise ValueError("The invoice input is empty")
    if not invoice.get("invoice_id"):
        invoice["invoice_id"] = str(uuid4())

    return StepOutcome(
        update={
            "invoice": invoice,
            "rules": load_rules(),
            "internal_errors": [],
            "missing_fields": [],
            "discrepancies": [],
            "reference_errors": [],
            "erp": dict(EMPTY_ERP),
            "technical_failure": False,
        },
        summary={"invoice_id": invoice["invoice_id"]},
        next_tool=INTERNAL,
    )


def _amount_discrepancy(field_name, invoice_value, expected_value, difference, message):
    pct = percent_difference(invoice_value, expected_value)
    return {
        "field_name": field_name,
        "invoice_value": str(invoice_value),
        "expected_value": str(expected_value),
        "absolute_difference": str(difference),
        "deviation_pct": str(pct) if pct is not None else None,
        "severity": "medium",
        "message": message,
        "source": "internal_validation",
    }


def _internal_validation(state: dict) -> StepOutcome:
    invoice = dict(state["invoice"])
    rules = state["rules"]
    discrepancies = list(state.get("discrepancies", []))
    missing_fields = []
    errors = []

    required = rules.get("required_fields", {})
    header_fields = required.get("header", rules.get("required_invoice_fields", []))
    line_fields = required.get("line_item", rules.get("required_line_fields", []))
    data_types = rules.get("data_types", {})

    for field in header_fields:
        value = field_value(invoice, field)
        if value is None or value == "":
            missing_fields.append(field)
            continue
        expected_type = data_types.get(field)
        if expected_type and has_bad_type(value, expected_type):
            errors.append(f"{field} must be {expected_type}")

    lines = invoice.get("lines") or invoice.get("line_items") or []
    if not lines:
        missing_fields.append("line_items")

    for index, line in enumerate(lines, start=1):
        for field in line_fields:
            value = field_value(line, field)
            if value is None or value == "":
                missing_fields.append(f"lines[{index}].{field}")
                continue
            expected_type = data_types.get(field)
            if expected_type and has_bad_type(value, expected_type):
                errors.append(f"lines[{index}].{field} must be {expected_type}")

    accepted = {str(code).upper() for code in rules.get("accepted_currencies", [])}
    currency = str(invoice.get("currency") or "").upper()
    currency = rules.get("currency_symbol_map", {}).get(currency, currency)
    if currency:
        invoice["currency"] = currency
    if currency and accepted and currency not in accepted:
        discrepancies.append({
            "field_name": "currency",
            "invoice_value": currency,
            "expected_value": ", ".join(sorted(accepted)),
            "severity": "high",
            "message": "Currency is not in the configured accepted currency list",
            "source": "internal_validation",
        })

    tolerances = rules.get("tolerances", {})
    total_pct = Decimal(str(tolerances.get("total_difference_percent", 0)))
    amount_tolerance = Decimal(str(tolerances.get("line_total", 0.02)))
    subtotal = Decimal("0")
    can_sum = bool(lines)

    for index, line in enumerate(lines, start=1):
        qty = to_decimal(field_value(line, "qty"))
        price = to_decimal(field_value(line, "unit_price"))
        line_total = to_decimal(field_value(line, "total"))
        if qty is None or price is None or line_total is None:
            can_sum = False
            continue
        expected = qty * price
        subtotal += line_total
        difference = abs(line_total - expected)
        if difference > amount_tolerance:
            discrepancies.append(_amount_discrepancy(
                f"lines[{index}].total", line_total, expected, difference,
                "Line total differs from quantity multiplied by unit price",
            ))

    invoice_subtotal = to_decimal(invoice.get("subtotal"))
    invoice_tax = to_decimal(invoice.get("tax_amount"))
    invoice_total = to_decimal(invoice.get("total_amount"))

    if can_sum and invoice_subtotal is not None:
        difference = abs(subtotal - invoice_subtotal)
        allowed = max(amount_tolerance, abs(invoice_subtotal) * total_pct / Decimal("100"))
        if difference > allowed:
            discrepancies.append(_amount_discrepancy(
                "subtotal", invoice_subtotal, subtotal, difference,
                "Line totals do not sum to invoice subtotal",
            ))

    if invoice_subtotal is None and can_sum:
        invoice_subtotal = subtotal

    if invoice_total is not None and invoice_subtotal is not None and invoice_tax is not None:
        expected_total = invoice_subtotal + invoice_tax
        difference = abs(invoice_total - expected_total)
        tax_pct = Decimal(str(tolerances.get("tax_difference_percent", 2)))
        allowed = max(amount_tolerance, abs(invoice_tax) * tax_pct / Decimal("100"))
        if difference > allowed:
            discrepancies.append(_amount_discrepancy(
                "tax_amount", invoice_tax, invoice_total - invoice_subtotal, difference,
                "Subtotal plus tax does not equal invoice total",
            ))
    elif can_sum and invoice_total is not None:
        difference = abs(subtotal - invoice_total)
        allowed = max(amount_tolerance, abs(invoice_total) * total_pct / Decimal("100"))
        if difference > allowed:
            discrepancies.append(_amount_discrepancy(
                "total_amount", invoice_total, subtotal, difference,
                "Line totals do not sum to invoice total",
            ))

    missing_fields = sorted(set(missing_fields))
    return StepOutcome(
        update={
            "invoice": invoice,
            "missing_fields": missing_fields,
            "internal_errors": errors,
            "discrepancies": discrepancies,
        },
        summary={
            "missing_fields": missing_fields,
            "internal_errors": errors,
            "discrepancy_count": len(discrepancies),
        },
        next_tool=READ_REFERENCES,
    )


def _read_references(state: dict) -> StepOutcome:
    invoice = state["invoice"]
    request = {
        "po_number": invoice.get("po_number"),
        "vendor_id": invoice.get("vendor_id"),
        "item_codes": [
            line.get("item_code")
            for line in invoice.get("lines", [])
            if line.get("item_code")
        ],
    }
    return StepOutcome(
        update={"reference_request": request},
        summary={"reference_request": request},
        next_tool=CALL_ERP,
    )


def _call_erp(state: dict) -> StepOutcome:
    request = state["reference_request"]
    po_number = request.get("po_number")
    vendor_id = request.get("vendor_id")
    item_codes = request.get("item_codes", [])

    try:
        with MockERPHttpClient(
            base_url=os.getenv("MOCK_ERP_BASE_URL", "http://mock-erp:8000")
        ) as erp:
            # Resolve every reference independently so a missing vendor ID
            # does not prevent the PO number from being checked.
            purchase_order = erp.get_purchase_order(po_number) if po_number else None
            vendor = erp.get_vendor(vendor_id) if vendor_id else None
            sku_records = {
                item_code: erp.get_sku(item_code)
                for item_code in sorted(set(item_codes))
            }
    except ERPInterfaceError as exc:
        return StepOutcome(
            update={
                "erp_request_succeeded": False,
                "erp": state.get("erp", dict(EMPTY_ERP)),
                "technical_failure": True,
                "erp_error": str(exc),
            },
            summary={"erp_request_succeeded": False, "erp_error": str(exc)},
            next_tool=TECHNICAL_FAILURE,
        )

    return StepOutcome(
        update={
            "erp_request_succeeded": True,
            "erp": {
                "purchase_order": purchase_order,
                "vendor": vendor,
                "sku_records": sku_records,
            },
            "erp_error": "",
            "reference_errors": [],
        },
        summary={
            "erp_request_succeeded": True,
            "purchase_order_found": purchase_order is not None,
            "vendor_found": vendor is not None,
            "sku_records_found": sum(1 for record in sku_records.values() if record),
        },
        next_tool=CHECK_REFERENCES,
    )


def _check_business_references(state: dict) -> StepOutcome:
    if not state.get("erp_request_succeeded", False):
        raise StepBlocked(f"The ERP lookup failed; call {TECHNICAL_FAILURE} instead")

    errors = list(state.get("reference_errors", []))
    erp = state.get("erp") or {}
    purchase_order = erp.get("purchase_order")
    vendor = erp.get("vendor")
    invoice = state["invoice"]
    rules = state["rules"].get("validation", {})

    if rules.get("require_po_match", True) and invoice.get("po_number") and not purchase_order:
        errors.append(f"Purchase order {invoice.get('po_number')} was not found")

    if rules.get("require_vendor_match", True) and invoice.get("vendor_id") and not vendor:
        errors.append(f"Vendor {invoice.get('vendor_id')} was not found")

    if purchase_order and vendor:
        po_vendor_id = purchase_order.get("vendor_id") or purchase_order.get("vendor_code")
        invoice_vendor_id = invoice.get("vendor_id")
        if (
            po_vendor_id is not None
            and invoice_vendor_id is not None
            and str(po_vendor_id) != str(invoice_vendor_id)
        ):
            errors.append("The purchase order vendor does not match the invoice vendor")

    errors = sorted(set(errors))
    return StepOutcome(
        update={"reference_errors": errors},
        summary={"reference_errors": errors},
        next_tool=MISSING_REFERENCE if errors else BUSINESS,
    )


def _record_technical_failure(state: dict) -> StepOutcome:
    if state.get("erp_request_succeeded", False):
        raise StepBlocked(f"The ERP lookup succeeded; call {CHECK_REFERENCES} instead")

    update = {
        "technical_failure": True,
        "validation_status": "incomplete",
        "recommendation": "manual_review",
        "discrepancies": list(state.get("discrepancies", [])),
        "llm_assessment": {
            "summary": "ERP data could not be retrieved. Business validation is incomplete.",
            "additional_findings": [],
        },
    }
    return StepOutcome(update=update, summary=_outcome_summary(update))


def _record_missing_reference(state: dict) -> StepOutcome:
    reference_errors = state.get("reference_errors", [])
    if not reference_errors:
        raise StepBlocked(f"No ERP reference errors were found; call {BUSINESS} instead")

    invoice = state["invoice"]
    discrepancies = list(state.get("discrepancies", []))
    for error in reference_errors:
        discrepancies.append({
            "field_name": "erp_reference",
            "invoice_value": invoice.get("po_number") or invoice.get("vendor_id"),
            "erp_value": None,
            "absolute_difference": None,
            "severity": "high",
            "message": error,
            "source": "business_reference_check",
        })

    update = {
        "discrepancies": discrepancies,
        "validation_status": "failed",
        "recommendation": "reject",
    }
    return StepOutcome(update=update, summary=_outcome_summary(update))


def _llm_assessment(invoice, purchase_order, rules, deterministic_findings) -> dict:
    model_id = os.getenv("BEDROCK_VALIDATION_MODEL_ID")
    if not model_id:
        return {
            "summary": "Bedrock unavailable; deterministic audit completed.",
            "additional_findings": [],
            "suggested_recommendation": "manual_review",
            "rationale": "Set BEDROCK_VALIDATION_MODEL_ID to enable the advisory summary.",
        }

    # Data minimization: the advisory model only receives the fields it reviews.
    payload = {
        "invoice": minimize_invoice_for_llm(invoice),
        "erp": {"purchase_order": purchase_order},
        "business_validation_rules": {
            "currency": "compare invoice.currency with erp.purchase_order.currency",
            "line_matching": "match invoice.lines to PO lines by item_code",
            "tolerances": rules.get("tolerances", {}),
        },
        "deterministic_findings": deterministic_findings,
    }
    messages = [
        SystemMessage(content=BUSINESS_VALIDATION_PROMPT),
        HumanMessage(content=json.dumps(payload, default=str)),
    ]

    try:
        model = ChatBedrockConverse(
            model=model_id,
            region_name=os.getenv("AWS_REGION", "us-east-1"),
            temperature=0,
        )
        content = model.invoke(messages).content
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        assessment = json.loads(content)
        if not isinstance(assessment, dict):
            raise ValueError("LLM response is not a JSON object")
    except Exception as exc:
        return {
            "summary": "Bedrock advisory review failed.",
            "additional_findings": [],
            "suggested_recommendation": "manual_review",
            "rationale": str(exc),
        }

    # Only the deterministic audit may add business discrepancy rows.
    assessment["additional_findings"] = []
    if assessment.get("suggested_recommendation") not in {"approve", "manual_review", "reject"}:
        assessment["suggested_recommendation"] = "manual_review"
    return assessment


def _business_validation(state: dict) -> StepOutcome:
    if state.get("reference_errors"):
        raise StepBlocked(f"ERP reference errors exist; call {MISSING_REFERENCE} instead")

    invoice = state["invoice"]
    purchase_order = (state.get("erp") or {}).get("purchase_order") or {}
    rules = state["rules"]

    findings = audit_critical_fields(invoice, purchase_order, rules)
    assessment = _llm_assessment(invoice, purchase_order, rules, findings)
    discrepancies = list(state.get("discrepancies", [])) + findings

    return StepOutcome(
        update={"discrepancies": discrepancies, "llm_assessment": assessment},
        summary={
            "business_findings": len(findings),
            "discrepancy_count": len(discrepancies),
            "advisory_recommendation": assessment.get("suggested_recommendation"),
        },
        next_tool=OUTCOME,
    )


def _decide_outcome(state: dict) -> dict:
    discrepancies = state.get("discrepancies", [])
    missing_fields = state.get("missing_fields", [])
    internal_errors = state.get("internal_errors", [])
    policies = state.get("rules", {}).get("validation_policies", {})

    invalid_currency = any(
        item.get("field_name") == "currency"
        and "accepted currency" in str(item.get("message", "")).lower()
        for item in discrepancies
    )
    if invalid_currency and policies.get("invalid_currency_action") == "reject":
        return {"validation_status": "failed", "recommendation": "reject"}

    if state.get("technical_failure"):
        return {"validation_status": "incomplete", "recommendation": "manual_review"}

    if state.get("reference_errors"):
        return {"validation_status": "failed", "recommendation": "reject"}

    if any(str(item.get("severity", "")).lower() == "high" for item in discrepancies):
        return {"validation_status": "failed", "recommendation": "reject"}

    if missing_fields and not internal_errors and not discrepancies:
        action = policies.get("missing_field_action", "flag")
        return {
            "validation_status": "incomplete",
            "recommendation": "manual_review" if action == "flag" else action,
        }

    if internal_errors or discrepancies:
        return {"validation_status": "failed", "recommendation": "reject"}

    # After every deterministic check passes, the translation confidence
    # threshold decides between approval and manual review.
    threshold = float(policies.get("auto_approve_confidence_threshold", 0.95))
    try:
        confidence = float(state.get("invoice", {}).get("translation_confidence"))
    except (TypeError, ValueError):
        confidence = 0.0

    if confidence < threshold:
        return {"validation_status": "passed", "recommendation": "manual_review"}
    return {"validation_status": "passed", "recommendation": "approve"}


def _calculate_outcome(state: dict) -> StepOutcome:
    decision = _decide_outcome(state)
    update = apply_human_oversight(decision, state)
    if update != decision:
        record_rai_event(
            "validation_mcp", "human_oversight", "escalated",
            details={"reasons": update["human_review_reasons"]},
            thread_id=state.get("thread_id"), persist=True,
        )
    update.setdefault("human_review_reasons", [])
    summary = _outcome_summary(update)
    if update["human_review_reasons"]:
        summary["human_review_required"] = True
    return StepOutcome(update=update, summary=summary)


@mcp.tool()
def receive_invoice(run_id: str) -> dict:
    """Start validation: assign the invoice ID, load the rules, and reset findings.

    Always call this first for a run. Next tool: internal_validation.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(
        run_id,
        RECEIVE,
        _receive_invoice,
        workflow_requires={PROCESS_INVOICE: (TRANSLATE_STEP,)},
    )


@mcp.tool()
def internal_validation(run_id: str) -> dict:
    """Check required fields, data types, accepted currency, and invoice arithmetic.

    Verifies line totals, subtotal, tax, and invoice total against the
    configured tolerances. Next tool: read_references.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, INTERNAL, _internal_validation, requires=(RECEIVE,))


@mcp.tool()
def read_references(run_id: str) -> dict:
    """Collect the PO number, vendor ID, and item codes to look up in the ERP.

    Next tool: call_erp.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, READ_REFERENCES, _read_references, requires=(INTERNAL,))


@mcp.tool()
def call_erp(run_id: str) -> dict:
    """Fetch the purchase order, vendor, and SKU records from the ERP.

    Next tool: check_business_references when the ERP responded, otherwise
    record_technical_failure.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, CALL_ERP, _call_erp, requires=(READ_REFERENCES,))


@mcp.tool()
def check_business_references(run_id: str) -> dict:
    """Verify that the referenced PO and vendor exist and belong together.

    Next tool: record_missing_reference when reference errors are found,
    otherwise business_validation.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, CHECK_REFERENCES, _check_business_references, requires=(CALL_ERP,))


@mcp.tool()
def record_technical_failure(run_id: str) -> dict:
    """Record that the ERP was unavailable; the outcome becomes manual review.

    Use only when call_erp reported erp_request_succeeded=false. This
    completes validation.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, TECHNICAL_FAILURE, _record_technical_failure, requires=(CALL_ERP,))


@mcp.tool()
def record_missing_reference(run_id: str) -> dict:
    """Record missing ERP references as high-severity discrepancies and reject.

    Use only when check_business_references returned reference errors. This
    completes validation.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(
        run_id, MISSING_REFERENCE, _record_missing_reference, requires=(CHECK_REFERENCES,)
    )


@mcp.tool()
def business_validation(run_id: str) -> dict:
    """Compare invoice currency, quantities, and unit prices with the purchase order.

    Adds deterministic findings and an advisory Bedrock assessment.
    Next tool: calculate_outcome.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, BUSINESS, _business_validation, requires=(CHECK_REFERENCES,))


@mcp.tool()
def calculate_outcome(run_id: str) -> dict:
    """Decide the validation status and the approve/reject/manual_review recommendation.

    This completes validation.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, OUTCOME, _calculate_outcome, requires=(BUSINESS,))


@mcp.tool()
def get_validation_result(run_id: str) -> dict:
    """Return the recorded validation status, recommendation, and findings summary.

    Args:
        run_id: Identifier of the invoice workflow run.
    """
    run = get_run(run_id)
    state = run.state
    return sanitize_tool_response({
        "run_id": run.run_id,
        "validation_complete": any(run.has_completed(step) for step in OUTCOME_STEPS),
        "completed_steps": run.completed_steps,
        "validation_status": state.get("validation_status"),
        "recommendation": state.get("recommendation"),
        "discrepancy_count": len(state.get("discrepancies", [])),
        "missing_fields": state.get("missing_fields", []),
        "reference_errors": state.get("reference_errors", []),
        "errors": run.errors,
        "human_review_reasons": state.get("human_review_reasons", []),
    })


def main() -> None:
    run_mcp_server(mcp, VALIDATION)


if __name__ == "__main__":
    main()
