import re
from pathlib import Path

import pdfplumber
import pytesseract
from docx import Document
from pdf2image import convert_from_path
from PIL import Image, ImageOps

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
}


class DocumentExtractionError(Exception):
    """Raised when document text cannot be extracted."""


class DocumentExtractor:
    def __init__(
        self,
        ocr_languages: str = "eng+deu+spa",
        min_pdf_text_chars: int = 20,
    ):
        self.ocr_languages = ocr_languages
        self.min_pdf_text_chars = min_pdf_text_chars

    def extract(self, file_path: str | Path) -> dict:
        path = Path(file_path)

        if not path.is_file():
            raise DocumentExtractionError(
                f"File not found: {path}"
            )

        extension = path.suffix.lower()

        if extension not in SUPPORTED_EXTENSIONS:
            raise DocumentExtractionError(
                f"Unsupported file type: {extension}"
            )

        if extension == ".pdf":
            text, method = self._extract_pdf(path)

        elif extension == ".docx":
            text = self._extract_docx(path)
            method = "python_docx"

        else:
            text = self._extract_image(path)
            method = "tesseract_ocr"

        if not text.strip():
            raise DocumentExtractionError(
                f"No readable text found in {path.name}"
            )

        return {
            "raw_text": text.strip(),
            "file_type": extension.lstrip("."),
            "extraction_method": method,
        }

    def _extract_pdf(self, path: Path) -> tuple[str, str]:
        page_texts = []
        methods = set()

        try:
            with pdfplumber.open(path) as pdf:
                for page_number, page in enumerate(
                    pdf.pages,
                    start=1,
                ):
                    text = (
                        page.extract_text() or ""
                    ).strip()

                    useful_chars = len(
                        re.sub(r"\s+", "", text)
                    )

                    if (
                        useful_chars
                        >= self.min_pdf_text_chars
                    ):
                        methods.add("pdf_text")

                    else:
                        images = convert_from_path(
                            str(path),
                            first_page=page_number,
                            last_page=page_number,
                            dpi=250,
                        )

                        if not images:
                            raise DocumentExtractionError(
                                f"Could not render page "
                                f"{page_number}"
                            )

                        text = self._ocr_image(images[0])
                        methods.add("ocr")

                    page_texts.append(
                        f"[Page {page_number}]\n{text}"
                    )

        except DocumentExtractionError:
            raise

        except Exception as exc:
            raise DocumentExtractionError(
                f"PDF extraction failed: {exc}"
            ) from exc

        if methods == {"pdf_text"}:
            method = "pdf_text"
        elif methods == {"ocr"}:
            method = "ocr"
        else:
            method = "mixed_pdf_text_and_ocr"

        return "\n\n".join(page_texts), method

    @staticmethod
    def _extract_docx(path: Path) -> str:
        document = Document(path)

        parts = [
            paragraph.text.strip()
            for paragraph in document.paragraphs
            if paragraph.text.strip()
        ]

        for table_number, table in enumerate(
            document.tables,
            start=1,
        ):
            parts.append(f"[Table {table_number}]")

            for row in table.rows:
                parts.append(
                    " | ".join(
                        cell.text.strip().replace("\n", " ")
                        for cell in row.cells
                    )
                )

        return "\n".join(parts)

    def _extract_image(self, path: Path) -> str:
        try:
            with Image.open(path) as image:
                return self._ocr_image(image)

        except Exception as exc:
            raise DocumentExtractionError(
                f"Image OCR failed: {exc}"
            ) from exc

    def _ocr_image(self, image: Image.Image) -> str:
        prepared = ImageOps.autocontrast(
            image.convert("L")
        )

        try:
            return pytesseract.image_to_string(
                prepared,
                lang=self.ocr_languages,
            ).strip()

        except Exception as exc:
            raise DocumentExtractionError(
                f"Tesseract OCR failed: {exc}"
            ) from exc