"""Top of the page: breadcrumb, title + status pill, and the nav button row.

The Edit & Review page IS this page (opened by default when an invoice is
clicked), so no button for it is shown. Only the remaining 4 buttons
(Reasoning, Discrepancies, Machine Details, Audit History) are rendered.
The first three open PostgreSQL-backed views.
"""

import streamlit as st

from app.db.queries import get_invoice_status_badge
from app.components.dialogs import open_invoice_dialog

NAV_BUTTONS = [
    ("📋", "Reasoning"),
    ("⚠️", "Discrepancies"),
    ("⚙️", "Machine Details"),
    ("🕒", "Audit History"),
]


def render_breadcrumb_and_title() -> None:
    """Render 'Invoices / INV-xxxx' breadcrumb + big title + status pill."""
    invoice_id = st.session_state.selected_invoice_id
    status = get_invoice_status_badge(invoice_id)
    pill_class = {
        "Approved": "approved",
        "Rejected": "rejected",
    }.get(status, "")

    st.markdown(
        f"<div class='breadcrumb'>Invoices / <strong>{invoice_id}</strong></div>",
        unsafe_allow_html=True,
    )
    title_col, pill_col = st.columns([0.8, 0.2])
    with title_col:
        st.markdown("## Invoice Review")
    with pill_col:
        st.markdown(
            f"<div style='margin-top:1.1rem;'><span class='status-pill {pill_class}'>"
            f"{status}</span></div>",
            unsafe_allow_html=True,
        )

def render_top_nav() -> None:
    """Render the invoice detail dialog buttons."""
    cols = st.columns(len(NAV_BUTTONS))

    for col, (icon, name) in zip(cols, NAV_BUTTONS):
        with col:
            if st.button(f"{icon} {name}", use_container_width=True, key=f"nav_{name}"):
                open_invoice_dialog(name, st.session_state.selected_invoice_id)
