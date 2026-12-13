"""MCP server exposing the invoice document extraction tools."""
import os
from pathlib import Path
from dotenv import load_dotenv

from app.common.mcp_server import create_mcp_server, run_mcp_server
from app.common.run_store import StepOutcome, run_step
from app.common.settings import EXTRACTION
from app.extraction_agent.document_extractor import DocumentExtractor
from app.guardrails.events import record_rai_event
from app.guardrails.invoice import FINDINGS_KEY, merge_findings, screen_extracted_text
from app.utilities.checksum import calculate_sha256
from app.utilities.rule_loader import load_rules

load_dotenv()

EXTRACT_STEP = "extract_invoice_text"

_rules = load_rules()
_extraction_rules = _rules.get("extraction", {})
_ocr_rules = _rules.get("ocr", {})

extractor = DocumentExtractor(
    ocr_languages=os.getenv(
        "TESSERACT_LANGUAGES",
        _ocr_rules.get("tesseract_languages", "eng+deu+spa"),
    ),
    min_pdf_text_chars=int(
        os.getenv(
            "MIN_PDF_EMBEDDED_TEXT_CHARS",
            _extraction_rules.get("min_pdf_embedded_text_chars", 20),
        )
    ),
)

mcp = create_mcp_server(
    EXTRACTION,
    instructions=(
        "Extracts raw text from invoice documents (PDF, DOCX, and images) "
        "stored for a workflow run, using OCR when no embedded text exists."
    ),
)


def _extract(state: dict) -> StepOutcome:
    invoice = dict(state.get("invoice") or {})
    if not invoice.get("file_path"):
        raise ValueError("The workflow run has no invoice file_path")

    path = Path(invoice["file_path"])
    extracted = extractor.extract(path)
    checksum = invoice.get("file_checksum") or calculate_sha256(path)

    invoice.update({
        "file_name": path.name,
        "checksum": checksum,
        "file_checksum": checksum,
        "file_type": extracted["file_type"],
        "extraction_method": extracted["extraction_method"],
        "raw_text": extracted["raw_text"],
        "raw_extracted_text": extracted["raw_text"],
        "status": "extracted",
    })
    findings = screen_extracted_text(extracted["raw_text"] or "", EXTRACT_STEP)
    for finding in findings:
        record_rai_event(
            "extraction_mcp", finding["check"], "flagged",
            details={k: v for k, v in finding.items() if k != "message"},
            thread_id=state.get("thread_id"), persist=True,
        )
    return StepOutcome(
        update={"invoice": invoice, FINDINGS_KEY: merge_findings(state, findings)},
        summary={
            "file_name": path.name,
            "file_type": extracted["file_type"],
            "extraction_method": extracted["extraction_method"],
            "extracted_characters": len(extracted["raw_text"] or ""),
            "rai_flags": [finding["check"] for finding in findings],
        },
    )


@mcp.tool()
def extract_invoice_text(run_id: str) -> dict:
    """Extract the raw text of the invoice file attached to a workflow run.  
  
    Detects the document type, reads embedded PDF/DOCX text, falls back to 
    Tesseract OCR for scanned pages and images, and stores the text and file
    checksum in the run state.  
  
    Args:
        run_id: Identifier of the invoice workflow run.
    """
    return run_step(run_id, EXTRACT_STEP, _extract)


def main() -> None:
    run_mcp_server(mcp, EXTRACTION)


if __name__ == "__main__":
    main()
