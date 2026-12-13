"""
Centralised Streamlit session_state handling for the Human Review page.

Keeping all the session_state keys/initialisation in one place avoids
duplicated "if key not in st.session_state" checks scattered across
components.
"""

from uuid import uuid4

import streamlit as st

from app.db.queries import (
    approve_invoice as approve_invoice_in_db,
    get_default_invoice_id,
    get_invoice_record,
    reject_invoice as reject_invoice_in_db,
)

def init_session_state() -> None:
    """Create every session_state key used by the app, only if missing."""
    if "selected_invoice_id" not in st.session_state:
        st.session_state.selected_invoice_id = get_default_invoice_id()

    # Reload once when switching this session from the former mock record
    # shape, then retain edits while the same invoice remains selected.
    if "invoice_record" not in st.session_state or "invoice_id" not in st.session_state.invoice_record:
        st.session_state.invoice_record = get_invoice_record(st.session_state.selected_invoice_id)
        if not st.session_state.invoice_record:
            st.session_state.selected_invoice_id = get_default_invoice_id()
            st.session_state.invoice_record = get_invoice_record(st.session_state.selected_invoice_id)

    # Which of the 4 popup dialogs (Reasoning / Discrepancies / Machine
    # Details / Audit History) is currently requested to open.
    if "active_dialog" not in st.session_state:
        st.session_state.active_dialog = None

    # "main" (invoice review) or "chat" (Ask AI full page).
    if "current_view" not in st.session_state:
        st.session_state.current_view = "main"

    if "chat_threads" not in st.session_state:
        # Migrate the original single conversation if a session survives a
        # code reload after this chat-history model is introduced.
        old_messages = st.session_state.get("chat_messages", [])
        st.session_state.chat_threads = []
        st.session_state.active_chat_thread_id = None
        if old_messages:
            st.session_state.chat_threads.append({
                "id": "thread-1",
                "title": old_messages[0]["content"][:40],
                "messages": old_messages,
            })
            st.session_state.active_chat_thread_id = "thread-1"
    if "active_chat_thread_id" not in st.session_state:
        st.session_state.active_chat_thread_id = None

    if "review_form_revision" not in st.session_state:
        st.session_state.review_form_revision = 0
    if "pending_toast" not in st.session_state:
        st.session_state.pending_toast = None
    if "pending_chat_request" not in st.session_state:
        st.session_state.pending_chat_request = None
    if "pending_chat_error" not in st.session_state:
        st.session_state.pending_chat_error = None


def show_pending_toast() -> None:
    """Display a queued notification after the next page rerun."""
    message = st.session_state.pending_toast
    if message:
        st.toast(message)
        st.session_state.pending_toast = None

def select_invoice(invoice_id: str) -> None:
    """Switch the page to a new invoice and load its latest database record."""
    st.session_state.selected_invoice_id = invoice_id
    st.session_state.invoice_record = get_invoice_record(invoice_id)


def reset_changes() -> None:
    """Reload the original extracted values from PostgreSQL."""
    st.session_state.invoice_record = get_invoice_record(
        st.session_state.selected_invoice_id
    )
    st.session_state.review_form_revision += 1


def reject_invoice(invoice_id: str) -> None:
    """Persist the review rejection on the latest database audit record."""
    reject_invoice_in_db(invoice_id)


def approve_invoice(invoice_id: str) -> None:
    """Persist the review approval on the latest database audit record."""
    approve_invoice_in_db(invoice_id)

def add_line_item() -> None:
    """Append a blank line item row to the current invoice record."""
    st.session_state.invoice_record["line_items"].append(
        {
            "item_code": "",
            "description": "",
            "quantity": "",
            "unit_price": "",
            "line_total": "",
        }
    )
    st.session_state.review_form_revision += 1

def delete_line_item(index: int) -> None:
    """Remove a line item row by its index."""
    items = st.session_state.invoice_record["line_items"]
    if 0 <= index < len(items):
        items.pop(index)
        st.session_state.review_form_revision += 1

def open_chat() -> None:
    """Switch the whole app to the full-page Ask AI chat view."""
    st.session_state.current_view = "chat"
    if st.session_state.active_chat_thread_id is None and st.session_state.chat_threads:
        st.session_state.active_chat_thread_id = st.session_state.chat_threads[0]["id"]


def close_chat() -> None:
    """Return from the chat view back to the invoice review page."""
    st.session_state.current_view = "main"

def send_chat_message(message: str) -> str:
    """Append a user message and return its persistent RAG thread ID."""
    message = message.strip()
    if not message:
        return ""

    thread = get_active_chat_thread()
    if thread is None:
        thread = {
            "id": f"chat:{uuid4()}",
            "title": message[:40],
            "messages": [],
            "history_loaded": True,
        }
        st.session_state.chat_threads.insert(0, thread)
        st.session_state.active_chat_thread_id = thread["id"]

    thread["messages"].append({"role": "user", "content": message})
    if len(thread["messages"]) == 1:
        thread["title"] = message[:40]
    return thread["id"]


def get_active_chat_thread() -> dict | None:
    """Return the selected conversation, if any."""
    active_id = st.session_state.active_chat_thread_id
    return next(
        (thread for thread in st.session_state.chat_threads if thread["id"] == active_id),
        None,
    )


def start_new_chat() -> None:
    """Start a blank conversation while keeping previous threads available."""
    st.session_state.active_chat_thread_id = None


def select_chat_thread(thread_id: str) -> None:
    """Switch to a previous conversation."""
    st.session_state.active_chat_thread_id = thread_id


def save_chat_reply(reply: str) -> None:
    """Save the completed streamed assistant reply on the active thread."""
    thread = get_active_chat_thread()
    if thread is not None:
        thread["messages"].append({"role": "assistant", "content": reply})


def sync_chat_threads(remote_threads: list[dict]) -> None:
    """Merge persisted RAG thread summaries into the local history list."""
    local_by_id = {thread["id"]: thread for thread in st.session_state.chat_threads}
    for remote in remote_threads:
        thread_id = remote.get("thread_id")
        if not thread_id:
            continue
        if thread_id in local_by_id:
            local_by_id[thread_id]["title"] = remote.get("title") or local_by_id[thread_id]["title"]
            continue
        st.session_state.chat_threads.append({
            "id": thread_id,
            "title": remote.get("title") or "Invoice conversation",
            "messages": [],
            "history_loaded": False,
        })


def set_chat_thread_history(thread_id: str, messages: list[dict]) -> None:
    """Replace a local conversation with its saved FastAPI history."""
    thread = next(
        (item for item in st.session_state.chat_threads if item["id"] == thread_id),
        None,
    )
    if thread is not None:
        thread["messages"] = messages
        thread["history_loaded"] = True
