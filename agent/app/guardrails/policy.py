"""Load the Responsible AI policy (``config/rai_policy.yaml``)."""
import copy
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_POLICY: dict[str, Any] = {
    "version": "1.0",
    "enabled": True,
    "chat": {
        "max_query_chars": 2000,
        "block_prompt_injection": True,
        "block_harmful_content": True,
        "redact_input_pii": True,
        "redact_output_pii": True,
        "refusal_message": (
            "I can't help with that request. I can answer questions about "
            "audited invoices, validation results, and general topics within "
            "acceptable use."
        ),
        "disclaimer": (
            "AI-generated answer. It may be incomplete or inaccurate; verify it "
            "against the source invoice and audit report before acting on it."
        ),
    },
    "bedrock_guardrail": {"fail_closed": True},
    "pii": {
        "chat_redact_types": ["credit_card", "iban", "ssn", "aadhaar", "secret"],
        "log_redact_types": ["credit_card", "iban", "ssn", "aadhaar", "email", "secret"],
        "index_redact_types": ["credit_card", "ssn", "aadhaar", "secret"],
    },
    "invoice": {
        "screen_prompt_injection": True,
        "min_language_confidence": 0.80,
        "min_numeric_fidelity": 0.85,
        "human_review_amount_threshold": 50000,
        "block_auto_approve_severities": ["medium", "high"],
    },
    "agents": {"max_tool_calls": 15, "max_tool_string_chars": 500},
    "prompt_injection": {"extra_patterns": []},
    "harmful_content": {"extra_patterns": {}},
}

_MODULE_PATH = Path(__file__).resolve()
DEFAULT_POLICY_PATH = next(
    (
        parent / "config" / "rai_policy.yaml"
        for parent in _MODULE_PATH.parents
        if (parent / "config" / "rai_policy.yaml").is_file()
    ),
    Path("/config/rai_policy.yaml"),
)


def _deep_merge(base: dict, override: dict) -> dict:
    merged = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


@lru_cache(maxsize=1)
def load_policy(path: str | None = None) -> dict[str, Any]:
    """Return the RAI policy merged over the built-in defaults.

    A missing policy file keeps the defaults, so guardrails are always on
    unless the policy explicitly sets ``enabled: false``.
    """
    policy_path = Path(path or os.getenv("RAI_POLICY_FILE") or DEFAULT_POLICY_PATH)
    overrides: dict[str, Any] = {}
    if policy_path.is_file():
        with policy_path.open("r", encoding="utf-8") as file:
            loaded = yaml.safe_load(file) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"RAI policy must be a YAML mapping: {policy_path}")
        overrides = loaded
    return _deep_merge(DEFAULT_POLICY, overrides)


def section(name: str) -> dict[str, Any]:
    return load_policy().get(name) or {}


def guardrails_enabled() -> bool:
    return bool(load_policy().get("enabled", True))
