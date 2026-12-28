"""Vendor Notification Draft page (Milestone 3.4: session-only, NOT SENT)."""

from __future__ import annotations

import html
from typing import Optional

import streamlit as st

from app.components import (
    render_empty_state,
    render_kv_panel,
    render_section_header,
    render_unavailable_state,
    status_badge_html,
)
from app.state import (
    KEY_BILL_VERIFICATION,
    KEY_SCAN_VERIFICATION,
    KEY_VENDOR_DRAFT_BODY,
    KEY_VENDOR_DRAFT_SUBJECT,
    KEY_VENDOR_NONCE,
    KEY_VENDOR_SELECTED_ENTRY,
    ServiceBundle,
    clear_vendor_notification_state,
)
from backend.core.config import AppConfig, AppMode
from backend.services.bill_verification import (
    BulkVerificationBatchResult,
    BulkVerificationRow,
)
from backend.services.vendor_notification import (
    NOTIFICATION_SAFETY_DISCLAIMER,
    STATUS_NOT_SENT,
    generate_vendor_notification_draft,
)


def _collect_session_rows() -> list[tuple[str, BulkVerificationRow]]:
    collected: list[tuple[str, BulkVerificationRow]] = []
    for source_label, state_key in (
        ("Bill Upload", KEY_BILL_VERIFICATION),
        ("Camera Scan", KEY_SCAN_VERIFICATION),
    ):
        v_res = st.session_state.get(state_key)
        if isinstance(v_res, BulkVerificationBatchResult):
            for row in v_res.rows:
                label = (
                    f"[{source_label}] {row.medicine_name or 'Unknown Medicine'} "
                    f"| Batch: {row.batch_number_original or 'Missing'} ({row.match_status})"
                )
                collected.append((label, row))
    return collected


def render_vendor_notification_page(
    *,
    config: Optional[AppConfig] = None,
    services: Optional[ServiceBundle] = None,
) -> None:
    """Render the session-only Vendor Notification Draft workflow (NOT SENT)."""
    render_section_header(
        "Vendor Notification",
        "Prepare an evidence-based, editable vendor clarification draft from session verification results. Drafts are never sent automatically.",
        eyebrow="Compliance Communication",
    )

    if config is not None and config.mode is AppMode.DATABRICKS and services is not None and not services.is_available:
        render_unavailable_state(
            "Databricks verification backend UNAVAILABLE",
            services.init_error
            or "Databricks SQL backend is unavailable; session draft editing remains available.",
        )

    st.markdown(
        '<div class="bt-trust-box">'
        f'<div class="bt-trust-title">Draft Safety Notice &nbsp; {status_badge_html(STATUS_NOT_SENT, "warn")}</div>'
        '<ul class="bt-trust-list">'
        f"<li><strong>{html.escape(NOTIFICATION_SAFETY_DISCLAIMER)}</strong></li>"
        "<li><strong>No fabricated contacts:</strong> Vendor email addresses are never invented; enter verified recipient details manually outside this app.</li>"
        "<li><strong>Session-only privacy:</strong> Drafts exclude raw bill/OCR text and personal information and remain in session memory only.</li>"
        "</ul>"
        "</div>",
        unsafe_allow_html=True,
    )

    rows = _collect_session_rows()
    if not rows:
        render_empty_state(
            "No verification results available in this session",
            "Run Bulk Verification in Upload Medicine Bill or Scan Medicine first, then select a result here to draft a clarification request.",
        )
        return

    nonce = int(st.session_state.get(KEY_VENDOR_NONCE, 0))
    labels = [lbl for lbl, _ in rows]

    sel_col, rst_col = st.columns([3.5, 1.0], vertical_alignment="bottom")
    with sel_col:
        selected_label = st.selectbox(
            "Select Verification Result",
            options=labels,
            key=f"bt_vendor_select_{nonce}",
        )
    with rst_col:
        if st.button("Reset Draft", key="bt_vendor_reset_btn", width="stretch"):
            clear_vendor_notification_state(reset_nonce=True)
            st.rerun()

    selected_row = next(r for lbl, r in rows if lbl == selected_label)
    if st.session_state.get(KEY_VENDOR_SELECTED_ENTRY) != selected_label:
        draft = generate_vendor_notification_draft(selected_row)
        st.session_state[KEY_VENDOR_SELECTED_ENTRY] = selected_label
        st.session_state[KEY_VENDOR_DRAFT_SUBJECT] = draft.subject
        st.session_state[KEY_VENDOR_DRAFT_BODY] = draft.body
    else:
        draft = generate_vendor_notification_draft(selected_row)

    # Evidence Preview
    with st.expander("Evidence & Discrepancy Preview (Indexed Data Only)", expanded=True):
        render_kv_panel(
            [
                ("Draft Status", STATUS_NOT_SENT),
                ("Medicine Name", draft.medicine_name),
                ("Batch Number", draft.batch_number),
                ("Manufacturer", draft.manufacturer),
            ],
            subtle=True,
        )
        st.markdown("**Observed Discrepancies**")
        for d in draft.observed_discrepancies:
            st.markdown(f"- {html.escape(d)}")
        st.markdown("**Evidence References**")
        for ref in draft.evidence_references:
            st.markdown(f"- `{html.escape(ref)}`")

    # Editable Notification Draft
    st.subheader("Edit Notification Draft (NOT SENT)")
    edited_subject = st.text_input(
        "Subject",
        value=st.session_state.get(KEY_VENDOR_DRAFT_SUBJECT, draft.subject),
        key=f"bt_vendor_subj_{nonce}",
    )
    edited_body = st.text_area(
        "Notification Body",
        value=st.session_state.get(KEY_VENDOR_DRAFT_BODY, draft.body),
        height=300,
        key=f"bt_vendor_body_{nonce}",
    )
    st.session_state[KEY_VENDOR_DRAFT_SUBJECT] = edited_subject
    st.session_state[KEY_VENDOR_DRAFT_BODY] = edited_body

    full_draft_text = f"Subject: {edited_subject}\n\n{edited_body}"

    c_copy, c_export, _sp = st.columns([1.3, 1.3, 2.4])
    with c_copy:
        if st.button("Copy Notification", key="bt_vendor_copy_btn", type="primary", width="stretch"):
            st.session_state["bt_vendor_show_copy_block"] = True
    with c_export:
        st.download_button(
            "Download Draft (.txt)",
            data=full_draft_text,
            file_name=f"vendor_draft_{selected_row.entry_id}.txt",
            mime="text/plain",
            key="bt_vendor_download_btn",
            width="stretch",
        )

    if st.session_state.get("bt_vendor_show_copy_block"):
        st.info("Use the copy icon in the top-right corner of the code block below to copy your NOT SENT draft.")
        st.code(full_draft_text, language=None)
