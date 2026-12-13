"""Resolve and preview supported invoice documents."""

import os
from pathlib import Path

import streamlit as st
from docx import Document


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def resolve_invoice_file(file_path: str | None) -> Path | None:
    """Resolve a stored invoice path against host and container mounts."""
    if not file_path:
        return None

    stored_path = Path(file_path).expanduser()
    incoming_dir = Path(os.getenv("INCOMING_DIR", "/data/incoming"))
    candidates = []

    if stored_path.is_absolute():
        candidates.append(stored_path)
    else:
        candidates.append(Path.cwd() / stored_path)
        candidates.extend(parent / stored_path for parent in Path(__file__).resolve().parents)

    parts = stored_path.parts
    try:
        incoming_index = next(
            index for index in range(len(parts) - 1)
            if parts[index:index + 2] == ("data", "incoming")
        )
        relative_to_incoming = Path(*parts[incoming_index + 2:])
    except StopIteration:
        relative_to_incoming = Path(stored_path.name)

    candidates.append(incoming_dir / relative_to_incoming)

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def _render_docx(path: Path, height: int) -> None:
    document = Document(path)
    with st.container(height=height, border=True):
        for paragraph in document.paragraphs:
            if paragraph.text.strip():
                st.write(paragraph.text)
        for table_index, table in enumerate(document.tables, start=1):
            st.caption(f"Table {table_index}")
            st.table([[cell.text for cell in row.cells] for row in table.rows])


def render_document(
    file_path: str | None = None,
    height: int = 500,
) -> None:
    """Preview PDF, image, or DOCX invoice files."""
    document_path = resolve_invoice_file(file_path)
    if document_path is None:
        st.warning(f"Invoice document not found for path: {file_path or 'not provided'}")
        return

    suffix = document_path.suffix.lower()
    if suffix == ".pdf":
        st.pdf(document_path, height=height)
    elif suffix in IMAGE_EXTENSIONS:
        st.image(document_path, caption=document_path.name, width="stretch")
    elif suffix == ".docx":
        _render_docx(document_path, height)
    else:
        st.warning(f"Preview is not available for {document_path.name}.")
