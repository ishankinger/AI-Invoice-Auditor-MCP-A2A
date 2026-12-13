"""Responsible AI guardrails of the invoice audit workflow (MCP tools).

Findings are stored in the run state under ``rai_findings`` so that they are
auditable, reach the report, and feed the human-oversight rule that prevents
automatic approval of invoices the AI components could not process reliably.
"""
from typing import Any

from app.guardrails.detectors import (
    detect_prompt_injection,
    find_sensitive,
    neutralize_injection,
    numeric_fidelity,
    redact,
)
from app.guardrails.policy import guardrails_enabled, load_policy, section

FINDINGS_KEY = "rai_findings"
SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2}

# Sensitive types that are worth surfacing to reviewers when found in invoices.
REPORTABLE_SENSITIVE_TYPES = ("credit_card", "ssn", "aadhaar", "secret")

LLM_INVOICE_FIELDS = (
    "invoice_number", "invoice_date", "po_number", "vendor_id", "currency",
    "subtotal", "tax_amount", "total_amount",
)
LLM_LINE_FIELDS = (
    "line_number", "item_code", "description", "quantity", "unit_price",
    "line_total", "currency",
)


def _finding(check: str, severity: str, step: str, message: str, **details) -> dict:
    return {"check": check, "severity": severity, "step": step, "message": message, **details}


def screen_extracted_text(raw_text: str, step: str) -> list[dict]:
    """Flag prompt-injection attempts and sensitive data in an invoice document."""
    if not guardrails_enabled() or not raw_text:
        return []
    findings: list[dict] = []
    if section("invoice").get("screen_prompt_injection", True):
        patterns = detect_prompt_injection(raw_text)
        if patterns:
            findings.append(_finding(
                "prompt_injection", "high", step,
                "The invoice contains instruction-like text aimed at AI components.",
                patterns=patterns,
            ))
    sensitive = find_sensitive(raw_text, REPORTABLE_SENSITIVE_TYPES)
    if sensitive:
        counts: dict[str, int] = {}
        for match in sensitive:
            counts[match.type] = counts.get(match.type, 0) + 1
        findings.append(_finding(
            "sensitive_data", "low", step,
            "The invoice contains sensitive personal or secret data; it is masked "
            "before chat indexing.",
            types=counts,
        ))
    return findings


def screen_translation(
    source_text: str,
    translated_text: str,
    language_confidence: float | None,
    translation_status: str | None,
    step: str,
) -> list[dict]:
    """Check language-detection confidence and the fidelity of an LLM translation."""
    if not guardrails_enabled():
        return []
    policy = section("invoice")
    findings: list[dict] = []

    min_confidence = float(policy.get("min_language_confidence", 0.8))
    if language_confidence is not None and float(language_confidence) < min_confidence:
        findings.append(_finding(
            "low_language_confidence", "medium", step,
            f"Language detection confidence {float(language_confidence):.2f} is below "
            f"{min_confidence:.2f}.",
        ))

    if translation_status == "translated":
        fidelity = numeric_fidelity(source_text, translated_text)
        min_fidelity = float(policy.get("min_numeric_fidelity", 0.85))
        if fidelity is not None and fidelity < min_fidelity:
            findings.append(_finding(
                "translation_numeric_fidelity", "medium", step,
                f"Only {fidelity:.0%} of the numbers in the source invoice are preserved "
                "in the translation; the AI translation may have altered values.",
                numeric_fidelity=fidelity,
            ))
        if policy.get("screen_prompt_injection", True):
            new_patterns = sorted(
                set(detect_prompt_injection(translated_text))
                - set(detect_prompt_injection(source_text))
            )
            if new_patterns:
                findings.append(_finding(
                    "prompt_injection", "high", step,
                    "The translation contains instruction-like text that is not in the source.",
                    patterns=new_patterns,
                ))
    return findings


def merge_findings(state: dict, new_findings: list[dict]) -> list[dict]:
    """Append findings to the run's list, replacing earlier ones from the same step."""
    steps = {finding["step"] for finding in new_findings}
    kept = [
        finding for finding in state.get(FINDINGS_KEY) or []
        if finding.get("step") not in steps
    ]
    return kept + new_findings


def _amount(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def human_review_reasons(state: dict) -> list[str]:
    """Reasons why a run must not be approved without a human reviewer."""
    if not guardrails_enabled():
        return []
    policy = section("invoice")
    blocking = set(policy.get("block_auto_approve_severities") or ["medium", "high"])
    reasons = [
        f"{finding['check']}: {finding.get('message', '')}".strip()
        for finding in state.get(FINDINGS_KEY) or []
        if finding.get("severity") in blocking
    ]
    threshold = _amount(policy.get("human_review_amount_threshold"))
    total = _amount((state.get("invoice") or {}).get("total_amount"))
    if threshold is not None and total is not None and total > threshold:
        reasons.append(
            f"high_value_invoice: total amount {total:,.2f} exceeds the "
            f"human-review threshold of {threshold:,.2f}."
        )
    return reasons


def apply_human_oversight(decision: dict, state: dict) -> dict:
    """Downgrade an automatic approval to manual review when oversight is required."""
    reasons = human_review_reasons(state)
    decision = dict(decision)
    if decision.get("recommendation") == "approve" and reasons:
        decision["recommendation"] = "manual_review"
        decision["human_review_reasons"] = reasons
    return decision


def minimize_invoice_for_llm(invoice: dict) -> dict:
    """Return only the invoice fields an LLM needs for business validation."""
    minimized = {name: invoice.get(name) for name in LLM_INVOICE_FIELDS}
    minimized["lines"] = [
        {name: (line or {}).get(name) for name in LLM_LINE_FIELDS}
        for line in invoice.get("lines") or []
        if isinstance(line, dict)
    ]
    return minimized


def sanitize_tool_response(value: Any) -> Any:
    """Bound and neutralize untrusted strings that an MCP tool returns to an LLM.

    Tool responses can echo invoice content (invoice numbers, error messages,
    reference values). Long strings are truncated and instruction-like text is
    replaced, so a malicious invoice cannot steer the calling agent.
    """
    if not guardrails_enabled():
        return value
    if isinstance(value, dict):
        return {key: sanitize_tool_response(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_tool_response(item) for item in value]
    if isinstance(value, str):
        max_chars = int(section("agents").get("max_tool_string_chars", 500))
        # Tool results legitimately name the next tool to call.
        text, _ = neutralize_injection(value, skip=("tool_invocation",))
        if len(text) > max_chars:
            text = text[:max_chars] + "…[truncated]"
        return text
    return value


def prepare_for_index(text: str) -> str:
    """Mask sensitive data and instruction-like text before chat indexing.

    Indexed chunks are later placed in the RAG prompt, so neutralizing them
    here prevents indirect prompt injection through processed invoices.
    """
    if not guardrails_enabled() or not text:
        return text
    if section("invoice").get("screen_prompt_injection", True):
        text, _ = neutralize_injection(text)
    return redact(text, section("pii").get("index_redact_types"))[0]


def responsible_ai_report(state: dict) -> dict:
    """Transparency section of the audit report."""
    invoice = state.get("invoice") or {}
    assessment = state.get("llm_assessment") or {}
    translation_model = invoice.get("translation_model_id")
    components = [
        {
            "step": "translate_invoice",
            "type": "llm" if translation_model else "none",
            "model": translation_model,
            "role": "Translates the invoice to English and estimates translation confidence.",
        },
        {
            "step": "business_validation",
            "type": "llm_advisory" if assessment else "none",
            "role": "Summarizes deterministic findings; cannot add findings or decide outcomes.",
        },
        {
            "step": "agent_orchestration",
            "type": "llm",
            "role": "Sequences agents; tool order and run scope are enforced deterministically.",
        },
    ]
    findings = state.get(FINDINGS_KEY) or []
    reasons = state.get("human_review_reasons") or []
    recommendation = state.get("recommendation")
    return {
        "policy_version": load_policy().get("version"),
        "guardrails_enabled": guardrails_enabled(),
        "decision_basis": (
            "The validation status and recommendation are computed by deterministic "
            "rules from config/rules.yaml. LLM outputs are advisory and never decide "
            "the outcome. The recommendation requires a human reviewer's decision."
        ),
        "ai_components": components,
        "findings": findings,
        "highest_severity": max(
            (finding.get("severity", "low") for finding in findings),
            key=lambda severity: SEVERITY_ORDER.get(severity, 0),
            default=None,
        ),
        "human_review_required": recommendation != "approve",
        "human_review_reasons": reasons,
    }
