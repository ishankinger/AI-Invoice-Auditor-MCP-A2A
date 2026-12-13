"""
Left navigation sidebar: InvoiceGuard logo + three scrollable, clickable
invoice sections (Approved / Manual Review / Rejected).

The native Streamlit sidebar is already collapsible (the little "«" arrow
at its top edge), which satisfies the "collapsible sidebar" requirement.
"""

import streamlit as st

from app.api.chat import get_agent_history, list_agent_threads
from app.db.queries import STATUS_SECTION_META, get_sidebar_sections
from app.utils.state import (
    open_chat,
    select_chat_thread,
    select_invoice,
    set_chat_thread_history,
    start_new_chat,
    sync_chat_threads,
)

def _render_invoice_row(section_key: str, invoice: dict) -> None:
    """Render a single clickable invoice entry inside a section list."""
    is_selected = st.session_state.selected_invoice_id == invoice["id"]

    if st.button(
        f"{invoice['id']}  ·  {invoice['amount']}",
        key=f"invoice_btn_{section_key}_{invoice['id']}",
        use_container_width=True,
        type="primary" if is_selected else "secondary",
    ):
        select_invoice(invoice["id"])
        st.rerun()

def _render_section(section_key: str, sections: dict) -> None:
    """Render one collapsible, scrollable section of invoices."""
    section = sections[section_key]
    count = len(section["invoices"])
    header = f"{section['icon']} **{section['label']}** ({count})"

    with st.expander(header, expanded=True):
        # Fixed-height scrollable container -> keeps the sidebar compact
        # even when a section has many invoices.
        with st.container(height=170, border=False):
            if not section["invoices"]:
                st.caption("No invoices found.")
            for invoice in section["invoices"]:
                _render_invoice_row(section_key, invoice)

def render_sidebar() -> None:
    """Render invoice navigation or chat history for the current view."""
    sections = get_sidebar_sections()
    with st.sidebar:
        st.markdown(
            "### 🛡️ AI Invoice Auditor",
            unsafe_allow_html=True,
        )
        if st.session_state.current_view == "chat":
            sync_chat_threads(list_agent_threads())
            st.markdown("#### Conversation history")
            if st.button("＋ New chat", key="new_chat", use_container_width=True):
                start_new_chat()
                st.rerun()
            for thread in st.session_state.chat_threads:
                title = thread["title"] or "New conversation"
                if st.button(
                    f"💬 {title}",
                    key=f"chat_thread_{thread['id']}",
                    use_container_width=True,
                    type=("primary" if thread["id"] == st.session_state.active_chat_thread_id else "secondary"),
                    help=thread["messages"][-1]["content"] if thread["messages"] else title,
                ):
                    if not thread.get("history_loaded", True):
                        try:
                            messages = get_agent_history(thread["id"])
                            messages = [
                                message for message in messages
                                if message.get("role") in {"user", "assistant"}
                            ]
                            set_chat_thread_history(thread["id"], messages)
                        except Exception as error:
                            st.error(str(error))
                            continue
                    select_chat_thread(thread["id"])
                    st.rerun()
            return

        if st.button("💬 Ask AI", key="ask_auditor_ai", use_container_width=True):
            open_chat()
            st.rerun()
        st.markdown("---")

        for section_key in STATUS_SECTION_META:
            _render_section(section_key, sections)
