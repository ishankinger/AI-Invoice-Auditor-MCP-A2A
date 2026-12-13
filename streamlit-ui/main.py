"""
InvoiceGuard - Human Review page.

Layout:
  - Collapsible sidebar: 3 scrollable sections of clickable invoices.
  - Top: breadcrumb/title + 5 nav buttons (1 active "Edit & Review" page,
    4 open dummy-data popup dialogs).
  - Main: left half original invoice preview, right half editable
    Invoice details + Line items form.
"""

import streamlit as st

from app.components.chat_view import render_chat_view
from app.components.sidebar import render_sidebar
from app.components.top_nav import render_breadcrumb_and_title, render_top_nav
from app.components.invoice_viewer import render_invoice_viewer
from app.components.review_form import render_review_form
from app.utils.state import init_session_state, show_pending_toast
from app.utils.styles import inject_global_css

st.set_page_config(
    page_title="AI Invoice Auditor",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

inject_global_css()
init_session_state()
show_pending_toast()

render_sidebar()

if st.session_state.current_view == "chat":
    render_chat_view()
elif not st.session_state.invoice_record:
    st.info("No invoices are available yet. Process an invoice to see its review data here.")
else:
    render_breadcrumb_and_title()
    render_top_nav()
    st.write("")

    left_col, right_col = st.columns([0.52, 0.48], gap="large")
    with left_col:
        render_invoice_viewer(st.session_state.invoice_record)
    with right_col:
        render_review_form(st.session_state.invoice_record)
