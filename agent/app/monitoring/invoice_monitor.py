import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from app.audit.repository import get_invoice_id_by_checksum, save_failure
from app.common.invoice_workflows import execute_invoice_workflow
from app.common.run_store import PROCESS_INVOICE, create_run
from app.database import SessionLocal
from app.extraction_agent.document_extractor import SUPPORTED_EXTENSIONS
from app.utilities.checksum import calculate_sha256
from app.utilities.rule_loader import load_rules

logger = logging.getLogger(__name__)

def save_translation(
    output_dir: str | Path,
    file_name: str,
    result: dict[str, Any],
    source_path: str | Path | None = None,
) -> Path:
    """Save translated text, invoice fields, and metadata as JSON."""

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    source_path = Path(source_path or file_name).resolve()

    checksum = (
        result.get("checksum")
        or result.get("file_checksum")
    )

    # Generate a repeatable UUID for identical invoice content.
    if checksum:
        invoice_id = str(
            uuid5(NAMESPACE_URL, f"invoice:{checksum}")
        )
    else:
        invoice_id = str(uuid4())

    raw_text = (
        result.get("raw_text")
        or result.get("raw_extracted_text")
        or result.get("extracted_text")
        or ""
    )

    extraction_method = result.get("extraction_method")

    method_aliases = {
        "pdf_text": "pdfplumber",
        "docx_text": "docx",
        "ocr": "tesseract",
        "tesseract_ocr": "tesseract",
        "image_ocr": "tesseract",
        "pdf_ocr": "tesseract",
    }

    if extraction_method:
        extraction_method = method_aliases.get(
            extraction_method.lower(),
            extraction_method,
        )

    # Additional information is stored in extracted_raw (JSONB).
    extracted_raw = {
        "source_file": Path(file_name).name,
        "file_type": result.get("file_type"),
        "target_language": "en",
        "language_detection_confidence": result.get(
            "language_confidence"
        ),
        "translation_status": result.get(
            "translation_status"
        ),
        "translation_model_id": result.get(
            "translation_model_id"
        ),
        "translation_cache_hit": result.get(
            "translation_cache_hit", False
        ),
        "translation_confidence_method": result.get(
            "translation_confidence_method"
        ),

        # Metadata from the matching .meta.json file.
        "source_metadata": result.get(
            "source_metadata", {}
        ),
    }
    # Convert the invoice path to a project-root-relative path.
    raw_path = source_path or result.get("file_path")

    if raw_path:
        absolute_path = Path(raw_path).expanduser().resolve()
        project_root = Path(__file__).resolve().parents[2]

        try:
            relative_path = absolute_path.relative_to(project_root)
            stored_file_path = f"./{relative_path.as_posix()}"
        except ValueError:
            # Keep absolute paths for files outside the project root.
            stored_file_path = str(absolute_path)
    else:
        stored_file_path = None

    # Field names align with audit.invoice_audit.
    output_data = {
        "invoice_id": invoice_id,
        "file_path": stored_file_path,
        "file_checksum": checksum,
        "extraction_method": extraction_method,
        "raw_extracted_text": raw_text,
        "translated_text": result.get(
            "translated_text", ""
        ),
        "source_language": result.get("source_language"),
        "translation_confidence": result.get(
            "translation_confidence"
        ),

        # Populated by the invoice field parser.
        "invoice_number": result.get("invoice_number"),
        "vendor_id": result.get("vendor_id"),
        "vendor_name": result.get("vendor_name"),
        "po_number": result.get("po_number"),
        "invoice_date": result.get("invoice_date"),
        "currency": result.get("currency"),
        "subtotal": result.get("subtotal"),
        "tax_amount": result.get("tax_amount"),
        "total_amount": result.get("total_amount"),

        # Reserved for later validation and reporting stages.
        "validation_status": result.get("validation_status"),
        "recommendation": result.get("recommendation"),

        # Suitable for the audit.invoice_audit JSONB column.
        "extracted_raw": extracted_raw,
        "pre_translation_fields": result.get("pre_translation_fields", {}),
        "translated_fields": result.get("translated_fields", {}),

        "thread_id": result.get("thread_id"),

        "processed_at": datetime.now(
            timezone.utc
        ).isoformat(),

        # The later database stage should insert each item as
        # a separate audit.invoice_line_items row.
        "line_items": result.get("line_items", []),
        "lines": result.get("lines", result.get("line_items", [])),
    }

    output_path = (
        output_dir
        / f"{Path(file_name).stem}_translated.json"
    )

    output_path.write_text(
        json.dumps(
            output_data,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return output_path



class InvoiceMonitor:
    """Watch the incoming directory and send stable invoices to the orchestrator."""

    def __init__(
        self,
        incoming_dir,
        output_dir,
        poll_seconds=5,
        stable_scans=2,
    ):
        self.incoming_dir = Path(incoming_dir)
        self.output_dir = Path(output_dir)
        self.poll_seconds = poll_seconds
        self.stable_scans = max(2, stable_scans)
        self.reprocess_existing = os.getenv(
            "REPROCESS_EXISTING", "false"
        ).strip().lower() in {"1", "true", "yes", "on"}
        self.supported_extensions = {
            extension.lower()
            for extension in load_rules().get(
                "supported_extensions", SUPPORTED_EXTENSIONS
            )
        }

        self.observed = {}
        self.finished = set()

    def run_forever(self):
        self.incoming_dir.mkdir(parents=True, exist_ok=True)
        logger.info("Monitoring directory: %s", self.incoming_dir.resolve())

        while True:
            try:
                for path in self.incoming_dir.rglob("*"):
                    fingerprint = self._stable_fingerprint(path)
                    if fingerprint is None or fingerprint in self.finished:
                        continue

                    logger.info("Stable invoice detected: %s", path.name)
                    self._process(path, fingerprint)

            except Exception:
                logger.exception("Folder scan failed")

            time.sleep(self.poll_seconds)

    def _stable_fingerprint(self, path: Path) -> tuple | None:
        """Return the file fingerprint once its size and mtime stop changing."""
        if not path.is_file() or path.suffix.lower() not in self.supported_extensions:
            return None

        key = str(path.resolve())
        stat = path.stat()
        signature = (stat.st_size, stat.st_mtime_ns)
        previous = self.observed.get(key)

        if previous is None or previous[0] != signature:
            self.observed[key] = (signature, 1)
            return None

        scans = previous[1] + 1
        self.observed[key] = (signature, scans)
        if scans < self.stable_scans:
            return None
        return (key, *signature)

    def _process(self, path: Path, fingerprint: tuple) -> None:
        checksum = None
        try:
            checksum = calculate_sha256(path)
            if self._already_audited(path, checksum):
                self.finished.add(fingerprint)
                return

            result = self._run_workflow(path, checksum)
            if result.get("status") == "translated":
                saved_path = save_translation(
                    output_dir=self.output_dir,
                    file_name=result.get("file_name", path.name),
                    result=result,
                    source_path=path,
                )
                logger.info("Translation JSON saved to %s", saved_path)
            else:
                logger.warning("Workflow status: %s", result.get("status"))
            self.finished.add(fingerprint)

        except Exception as exc:
            logger.exception("Failed to process %s", path.name)
            self.finished.add(fingerprint)
            try:
                with SessionLocal() as db:
                    save_failure(db, path.resolve(), checksum, str(exc))
            except Exception:
                logger.exception("Could not record processing failure for %s", path.name)

    def _already_audited(self, path: Path, checksum: str) -> bool:
        with SessionLocal() as db:
            existing_invoice_id = get_invoice_id_by_checksum(db, checksum)

        if existing_invoice_id and not self.reprocess_existing:
            logger.info(
                "Skipping already audited invoice %s (checksum %s)", path.name, checksum,
            )
            return True
        if existing_invoice_id:
            logger.info(
                "Reprocessing audited invoice %s; a new audit version will be stored",
                path.name,
            )
        return False

    def _run_workflow(self, path: Path, checksum: str) -> dict[str, Any]:
        """Create a workflow run and let the orchestrator drive the agents."""
        run_id = str(uuid4())
        create_run(
            PROCESS_INVOICE,
            {
                "thread_id": run_id,
                "invoice": {
                    "file_path": str(path.resolve()),
                    "file_checksum": checksum,
                    # Reprocessing gets a fresh audit-row ID; save_result
                    # appends this version to the invoice history.
                    "invoice_id": None,
                    "thread_id": run_id,
                    "source_metadata": load_source_metadata(path),
                },
            },
            run_id=run_id,
        )
        logger.info("Started invoice workflow run %s for %s", run_id, path.name)
        run = asyncio.run(execute_invoice_workflow(PROCESS_INVOICE, run_id))
        return run.state.get("invoice", {})


def load_source_metadata(path: Path) -> dict[str, Any]:
    """Read the optional same-basename ``.meta.json`` sidecar file."""
    metadata_path = path.with_suffix(".meta.json")
    if not metadata_path.is_file():
        return {}
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("Could not read metadata file %s", metadata_path, exc_info=True)
        return {}
    if not isinstance(metadata, dict):
        logger.warning("Metadata must be a JSON object: %s", metadata_path)
        return {}
    logger.info("Metadata loaded from %s", metadata_path.name)
    return metadata
