"""MCP server exposing language detection, translation, and field parsing."""
import os
from dotenv import load_dotenv

from app.common.mcp_server import create_mcp_server, run_mcp_server
from app.common.run_store import StepBlocked, StepOutcome, run_step
from app.common.settings import TRANSLATION
from app.guardrails.events import record_rai_event
from app.guardrails.invoice import FINDINGS_KEY, merge_findings, screen_translation
from app.prompts.loader import PROMPT_DIR
from app.translation_agent.invoice_field_parser import parse_invoice_fields
from app.translation_agent.language_translator import LanguageTranslator
from app.translation_agent.translation_cache import RedisTranslationCache
from app.utilities.rule_loader import load_rules

load_dotenv()

EXTRACT_STEP = "extract_invoice_text"
TRANSLATE_STEP = "translate_invoice"

rules = load_rules()

_redis_url = os.getenv("REDIS_URL")
cache = (
    RedisTranslationCache(
        url=_redis_url,
        ttl_seconds=int(os.getenv("REDIS_CACHE_TTL_SECONDS", "2592000")),
    )
    if _redis_url else None
)

translator = LanguageTranslator(
    aws_region=os.getenv("AWS_REGION", "ap-south-1"),
    model_id=os.getenv("BEDROCK_TRANSLATION_MODEL_ID") or None,
    prompt_path=os.getenv(
        "TRANSLATION_PROMPT_FILE",
        str(PROMPT_DIR / "translation_prompt.json"),
    ),
    cache=cache,
)

mcp = create_mcp_server(
    TRANSLATION,
    instructions=(
        "Detects the invoice language, translates the extracted text to "
        "English, and parses structured invoice fields for a workflow run."
    ),
)


def _apply_metadata_fields(fields: dict, metadata: dict) -> None:
    """Fill empty parsed fields from sidecar metadata; parsed values win."""
    metadata_fields = metadata.get("invoice", metadata)
    if not isinstance(metadata_fields, dict):
        return
    aliases = {"invoice_no": "invoice_number"}
    for source_key, value in metadata_fields.items():
        target_key = aliases.get(source_key, source_key)
        if (
            target_key in fields
            and fields[target_key] in (None, "")
            and value not in (None, "")
        ):
            fields[target_key] = value


def _translate(state: dict) -> StepOutcome:
    invoice = dict(state.get("invoice") or {})
    raw_text = invoice.get("raw_text")
    if raw_text is None:
        raise StepBlocked("The run has no extracted text; run extraction first")

    detected = translator.detect_language(raw_text)
    translation = translator.translate(raw_text, detected["source_language"])

    translated_text = translation["translated_text"]
    pre_translation_fields = parse_invoice_fields(raw_text, rules)
    fields = parse_invoice_fields(translated_text, rules)
    currency = fields.get("currency")
    if currency:
        fields["currency"] = rules.get("currency_symbol_map", {}).get(
            str(currency).strip(), str(currency).strip().upper()
        )
    fields["lines"] = fields.get("line_items", [])
    _apply_metadata_fields(fields, invoice.get("source_metadata") or {})

    invoice.update({
        "source_language": detected["source_language"],
        "language_confidence": detected["language_confidence"],
        **translation,
        "pre_translation_fields": pre_translation_fields,
        "translated_fields": fields,
        **fields,
        "status": "translated",
    })
    findings = screen_translation(
        raw_text,
        translated_text,
        detected["language_confidence"],
        translation.get("translation_status"),
        TRANSLATE_STEP,
    )
    for finding in findings:
        record_rai_event(
            "translation_mcp", finding["check"], "flagged",
            details={k: v for k, v in finding.items() if k != "message"},
            thread_id=state.get("thread_id"), persist=True,
        )
    return StepOutcome(
        update={"invoice": invoice, FINDINGS_KEY: merge_findings(state, findings)},
        summary={
            "rai_flags": [finding["check"] for finding in findings],
            "source_language": detected["source_language"],
            "translation_status": translation.get("translation_status"),
            "translation_confidence": translation.get("translation_confidence"),
            "invoice_number": fields.get("invoice_number"),
            "line_item_count": len(fields["lines"]),
        },
    )


@mcp.tool()
def translate_invoice(run_id: str) -> dict:
    """Detect the language of the extracted invoice text and translate it to English.
  
    Also parses the structured invoice header fields and line items from both  
    the original and the translated text, normalizes the currency code, and
    fills missing fields from the invoice's sidecar metadata.    
  
    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, TRANSLATE_STEP, _translate, requires=(EXTRACT_STEP,))


def main() -> None:
    run_mcp_server(mcp, TRANSLATION)


if __name__ == "__main__":
    main()
