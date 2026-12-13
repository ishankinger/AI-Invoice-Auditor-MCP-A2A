"""
Shared CSS tweaks that give the plain Streamlit widgets the look of the
InvoiceGuard design (rounded cards, slim scrollbars, status pills, etc.).
"""

import streamlit as st

CUSTOM_CSS = """
<style>
/* Overall page padding (extra top clearance so content isn't hidden under
   Streamlit's fixed header bar) */
.block-container {
    padding-top: 3.5rem;
    padding-bottom: 2rem;
}

/* Sidebar background + width */
section[data-testid="stSidebar"] {
    background-color: #0d0d0f;
}
section[data-testid="stSidebar"] * {
    color: #e5e9f0;
}
section[data-testid="stSidebar"] input {
    color: #0f1b33;
}

/* Sidebar section headers */
.sidebar-section-title {
    font-weight: 600;
    font-size: 0.95rem;
    display: flex;
    align-items: center;
    gap: 0.4rem;
}
.sidebar-count-badge {
    background-color: rgba(255,255,255,0.12);
    border-radius: 999px;
    padding: 0.05rem 0.55rem;
    font-size: 0.75rem;
    margin-left: auto;
}

/* Make the scrollable invoice-list container slimmer */
div[data-testid="stVerticalBlockBorderWrapper"] div[data-testid="stVerticalBlock"] {
    gap: 0.25rem;
}

/* Status badge pill next to the page title */
.status-pill {
    display: inline-block;
    padding: 0.15rem 0.7rem;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
    background-color: #fef3c7;
    color: #92400e;
    vertical-align: middle;
}
.status-pill.approved { background-color: #dcfce7; color: #166534; }
.status-pill.rejected { background-color: #fee2e2; color: #991b1b; }

.breadcrumb {
    color: #6b7280;
    font-size: 0.85rem;
    margin-bottom: 0.1rem;
}

/* Mock invoice document card */
.invoice-doc {
    background: #ffffff;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
    padding: 1.6rem 1.8rem;
    box-shadow: 0 1px 3px rgba(0,0,0,0.06);
}
.invoice-doc table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
.invoice-doc th { text-align: left; border-bottom: 1px solid #e5e7eb; padding: 0.35rem 0.3rem; color: #6b7280; font-weight: 600;}
.invoice-doc td { padding: 0.35rem 0.3rem; border-bottom: 1px solid #f3f4f6; }
.invoice-doc .totals-row td { font-weight: 700; border-top: 2px solid #111827; }

/* Line item card border (kept for reference, cards now use st.container(border=True)) */
.line-item-card {
    border: 1px solid #e5e7eb;
    border-radius: 8px;
    padding: 0.8rem 1rem 0.2rem 1rem;
    margin-bottom: 0.8rem;
}

hr.section-divider { margin: 0.4rem 0 0.8rem 0; border-color: #e5e7eb; }

/* Line-item delete (🗑️) icon button: shrink to a square that fits its narrow column */
.line-item-delete-btn + div[data-testid="stButton"] button {
    width: 2.25rem;
    min-width: 2.25rem;
    padding: 0 !important;
}

/* Widen popup dialogs (nav buttons + enlarged document) to ~70% of viewport */
div[data-testid="stDialog"] > div:first-child {
    width: 70vw !important;
    max-width: 70vw !important;
}
</style>
"""


def inject_global_css() -> None:
    """Inject the shared CSS once per app render."""
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
