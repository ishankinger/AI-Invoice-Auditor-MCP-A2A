"""Invoice detail dialogs backed by the audit PostgreSQL schema."""

import streamlit as st
import streamlit.components.v1 as components

from app.components.document_viewer import render_document
from app.db.queries import get_audit_history, get_discrepancies, get_machine_details, get_reasoning


@st.dialog("Reasoning", width="large")
def _reasoning_dialog(invoice_id: str) -> None:
    reasoning = get_reasoning(invoice_id)
    if not reasoning:
        st.info("No validation reasoning is available for this invoice.")
        return

    if reasoning.get("report_html"):
        components.html(reasoning["report_html"], height=760, scrolling=True)
        return

    st.markdown(f"**Recommendation:** {reasoning.get('recommendation') or 'Unavailable'}")
    st.markdown(f"**Validation status:** {reasoning.get('validation_status') or 'Unavailable'}")
    if reasoning.get("context"):
        st.write(reasoning["context"])
    if reasoning.get("error_message"):
        st.error(reasoning["error_message"])

    findings = reasoning.get("findings", [])
    if findings:
        st.markdown("#### Findings behind this outcome")
        for finding in findings:
            st.markdown(
                f"- **{finding['field_name']}** ({finding['severity']}): "
                f"{finding.get('message') or 'Validation discrepancy detected.'}"
            )
    elif not reasoning.get("context") and not reasoning.get("error_message"):
        st.caption("The schema does not contain a separate reasoning narrative for this run.")


@st.dialog("Discrepancies", width="large")
def _discrepancies_dialog(invoice_id: str) -> None:
    discrepancies = get_discrepancies(invoice_id)
    if not discrepancies:
        st.success("No discrepancies were recorded for this invoice.")
        return

    for finding in discrepancies:
        with st.container(border=True):
            title_col, severity_col = st.columns([0.75, 0.25])
            with title_col:
                st.markdown(f"**{finding['field_name']}**")
            with severity_col:
                st.caption(f"Severity: {finding['severity']}")
            if finding.get("message"):
                st.write(finding["message"])
            values = st.columns(2)
            values[0].markdown(f"**Invoice value**  \n{finding.get('invoice_value') or '—'}")
            values[1].markdown(f"**ERP/reference value**  \n{finding.get('erp_value') or '—'}")
            metrics = []
            if finding.get("absolute_difference") is not None:
                metrics.append(f"Difference: {finding['absolute_difference']}")
            if finding.get("deviation_pct") is not None:
                metrics.append(f"Deviation: {finding['deviation_pct']}%")
            if metrics:
                st.caption(" · ".join(metrics))


@st.dialog("Machine Details", width="large")
def _machine_details_dialog(invoice_id: str) -> None:
    details = get_machine_details(invoice_id)
    if not details:
        st.info("No machine details are available for this invoice.")
        return

    labels = (
        ("extraction_method", "Extraction method"),
        ("source_language", "Source language"),
        ("translation_confidence", "Translation confidence"),
        ("validation_status", "Validation status"),
        ("recommendation", "Recommendation"),
        ("thread_id", "Thread ID"),
        ("processed_at", "Processed at"),
    )
    for index in range(0, len(labels), 2):
        cols = st.columns(2)
        for col, (field, label) in zip(cols, labels[index:index + 2]):
            with col:
                value = details.get(field)
                st.text_input(label, value="" if value is None else str(value), disabled=True)
    if details.get("error_message"):
        st.error(details["error_message"])


@st.dialog("Audit History", width="large")
def _audit_history_dialog(invoice_id: str) -> None:
    history = get_audit_history(invoice_id)
    runs = history.get("runs", [])
    decisions = history.get("human_decisions", [])
    if not runs and not decisions:
        st.info("No audit history is available for this invoice.")
        return

    timeline = []
    for run_number, run in enumerate(runs, start=1):
        timeline.append({
            "type": "validation",
            "at": run.get("processed_at"),
            "run_number": run_number,
            "data": run,
        })
    for decision in decisions:
        timeline.append({
            "type": "decision",
            "at": decision.get("decided_at"),
            "data": decision,
        })
    timeline.sort(key=lambda event: (
        event["at"].timestamp() if event["at"] else 0,
        0 if event["type"] == "validation" else 1,
    ))

    for event in reversed(timeline):
        event_at = event["at"]
        timestamp = event_at.strftime("%Y-%m-%d %H:%M:%S UTC") if event_at else "Time unavailable"
        with st.container(border=True):
            if event["type"] == "decision":
                decision = event["data"]
                action = "accepted" if decision["decision"] == "accept" else "rejected"
                who = decision.get("decided_by") or "Auditor"
                number = decision.get("invoice_number") or invoice_id
                st.markdown(f"**Human decision: {who} {action} invoice {number}**")
                st.caption(timestamp)
                if decision.get("reason"):
                    st.write(decision["reason"])
            else:
                run = event["data"]
                st.markdown(f"**Validation run #{event['run_number']}**")
                st.caption(f"{timestamp} · Invoice {run.get('invoice_number') or run['invoice_id']}")
                st.markdown(
                    f"**AI validation:** {run.get('validation_status') or 'unknown'}  ·  "
                    f"**Recommendation:** {run.get('recommendation') or 'not recorded'}"
                )
                if run.get("error_message"):
                    st.error(run["error_message"])

                if run["findings"]:
                    st.markdown("**AI findings**")
                    for finding in run["findings"]:
                        message = finding.get("message") or "Validation discrepancy detected."
                        st.markdown(f"- **{finding['field_name']}** ({finding['severity']}): {message}")
                else:
                    st.caption("No AI findings recorded for this run.")

                if run["feedback"]:
                    st.markdown("**Human corrections**")
                    for correction in run["feedback"]:
                        original = correction.get("original_value") or "—"
                        corrected = correction.get("corrected_value") or "—"
                        who = correction.get("corrected_by") or "Auditor"
                        line = f"- **{correction['field_name']}**: {original} → {corrected} ({who})"
                        if correction.get("reason"):
                            line += f" — {correction['reason']}"
                        st.markdown(line)

@st.dialog("Original Invoice", width="large")
def _document_dialog(file_path: str | None) -> None:
    render_document(file_path, height=720)
    if st.button("Close", key="close_document_dialog"):
        st.rerun()


def open_document_dialog(file_path: str | None) -> None:
    """Open the enlarged document preview."""
    _document_dialog(file_path)


def open_invoice_dialog(title: str, invoice_id: str) -> None:
    """Open the requested database-backed invoice detail view."""
    if title == "Reasoning":
        _reasoning_dialog(invoice_id)
    elif title == "Discrepancies":
        _discrepancies_dialog(invoice_id)
    elif title == "Machine Details":
        _machine_details_dialog(invoice_id)
    elif title == "Audit History":
        _audit_history_dialog(invoice_id)
