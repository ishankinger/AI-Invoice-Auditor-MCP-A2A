"""Full-page "Ask AI" chat view, opened from the sidebar's Ask AI button."""

import streamlit as st
import streamlit.components.v1 as components

from app.api.chat import ChatAPIError, ask_agent
from app.utils.state import close_chat, get_active_chat_thread, save_chat_reply, send_chat_message

def render_chat_view() -> None:
    """Render the chat header, message history, and a bottom input box."""
    # Keep the document fixed to the viewport while chat is open. The message
    # history container below remains independently scrollable.
    st.markdown(
        """<style>
        html:has([data-testid="stChatInput"]),
        body:has([data-testid="stChatInput"]) { height: 100%; overflow: hidden; }
        body:has([data-testid="stChatInput"]) .stApp,
        body:has([data-testid="stChatInput"]) [data-testid="stAppViewContainer"] { height: 100dvh; overflow: hidden; }
        body:has([data-testid="stChatInput"]) [data-testid="stMain"] { height: 100dvh; overflow: hidden; }
        body:has([data-testid="stChatInput"]) [data-testid="stMainBlockContainer"] { height: 100dvh; max-height: 100dvh; overflow: hidden; padding-top: 1.5rem; padding-bottom: 1rem; }
        .st-key-chat_header { position: sticky; top: 0; z-index: 100; background: var(--background-color); padding: 0.25rem 0 0.75rem; }
        .st-key-chat_messages [data-testid="stVerticalBlockBorderWrapper"],
        .st-key-chat_messages[data-testid="stVerticalBlockBorderWrapper"] {
            height: calc(100dvh - 280px) !important;
            max-height: calc(100dvh - 280px) !important;
            min-height: 220px !important;
            overflow-y: auto !important;
            box-sizing: border-box;
            padding-bottom: 4rem;
            scroll-padding-bottom: 4rem;
        }
        </style>""",
        unsafe_allow_html=True,
    )
    with st.container(key="chat_header"):
        header_col, back_col = st.columns([0.85, 0.15])
        with header_col:
            st.markdown(
                "<h5 style='margin:0;'>💬 Ask AI</h5>"
                "<p style='margin:0;font-size:0.8rem;color:gray;'>Ask questions about the current invoices. "
                "Answers are AI-generated and may be inaccurate; verify them against the "
                "source invoice and audit report. Do not enter passwords or card numbers.</p>",
                unsafe_allow_html=True,
            )
        with back_col:
            if st.button("← Back", key="chat_back", use_container_width=True):
                close_chat()
                st.rerun()

    thread = get_active_chat_thread()
    # The fixed-height message area is the only scrollable part of the page.
    with st.container(height=420, border=False, key="chat_messages"):
        for message in thread["messages"] if thread else []:
            with st.chat_message(message["role"]):
                st.write(message["content"])

        pending = st.session_state.pending_chat_request
        if pending and thread and pending["thread_id"] == thread["id"]:
            with st.chat_message("assistant"):
                status = st.status("AI is thinking…", state="running", expanded=False)
                _scroll_chat_to_latest()
                try:
                    reply = ask_agent(pending["query"], pending["thread_id"])
                except ChatAPIError as error:
                    status.update(label="Could not get an answer", state="error")
                    st.session_state.pending_chat_error = str(error)
                    st.session_state.pending_chat_request = None
                    st.rerun()
                else:
                    status.update(label="Answer ready", state="complete", expanded=False)
                    st.write_stream(_stream_reply(reply))
                    save_chat_reply(reply)
                    st.session_state.pending_chat_request = None
                    st.rerun()

        if st.session_state.pending_chat_error:
            st.error(st.session_state.pending_chat_error)
            st.session_state.pending_chat_error = None

    _scroll_chat_to_latest()

    prompt = st.chat_input("Type your question about the invoices...")
    if prompt:
        prompt = prompt.strip()
        if prompt:
            thread_id = send_chat_message(prompt)
            st.session_state.pending_chat_request = {
                "thread_id": thread_id,
                "query": prompt,
            }
            st.rerun()


def _stream_reply(reply: str):
    """Display the completed RAG answer with a word-by-word reveal."""
    words = reply.split(" ")
    for index, word in enumerate(words):
        yield word + (" " if index < len(words) - 1 else "")


def _scroll_chat_to_latest() -> None:
    """Scroll the fixed-height chat history to its newest content."""
    components.html(
        """<script>
        const scrollToLatest = () => {
          try {
            const doc = window.parent.document;
            const root = doc.querySelector('.st-key-chat_messages');
            if (!root) return;
            const elements = [
              root,
              ...root.querySelectorAll('[data-testid="stVerticalBlockBorderWrapper"]'),
              ...root.querySelectorAll('*'),
            ];
            const target = elements.find((element) => {
              const overflowY = window.parent.getComputedStyle(element).overflowY;
              return (overflowY === 'auto' || overflowY === 'scroll') &&
                element.scrollHeight > element.clientHeight + 2;
            }) || root;
            target.scrollTop = target.scrollHeight;
          } catch (_) {}
        };
        requestAnimationFrame(scrollToLatest);
        setTimeout(scrollToLatest, 80);
        </script>""",
        height=0,
        scrolling=False,
    )
