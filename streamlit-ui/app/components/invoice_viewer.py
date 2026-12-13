"""Preview the selected invoice's original document."""

import streamlit as st

from app.components.document_viewer import render_document
from app.components.dialogs import open_document_dialog

def _render_toolbar(file_path: str | None) -> None:
    """Title + enlarge action above the document preview."""
    left, right = st.columns([0.7, 0.3])
    with left:
        st.markdown("**📄 Original Invoice**")
    with right:
        if st.button("⛶ Enlarge", key="doc_enlarge", use_container_width=True):
            open_document_dialog(file_path)


def render_invoice_viewer(record: dict) -> None:
    """Render the selected invoice with an enlarge action."""
    file_path = record.get("file_path")
    _render_toolbar(file_path)
    render_document(file_path, height=600)
