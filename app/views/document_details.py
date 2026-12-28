"""Document Details and Evidence page integrated with EvidenceService."""

from __future__ import annotations

import html
from urllib.parse import urlparse

import streamlit as st

from app.components import (
    infer_status_tone,
    render_empty_state,
    render_error_panel,
    render_indicator_summary,
    render_kv_panel,
    render_provenance_strip,
    render_section_header,
    render_status_badge,
    render_unavailable_state,
    safe_error_message,
)
from app.state import (
    KEY_EVIDENCE_MODE,
    KEY_SELECTED_BATCH_ID,
    KEY_SELECTED_DOC_ID,
    KEY_SELECTED_PAGE_NUM,
    ServiceBundle,
    open_batch_evidence,
    open_document_evidence,
)
from backend.repositories.contracts import PaginationParams
from backend.services.evidence import SourceLinkInfo, SourceLinkStatus
from backend.services.suspicious_indicators import evaluate_batch_records
from backend.services.search import BatchSearchFilters


def _render_source_link_panel(source_link: SourceLinkInfo | None, original_filename: str | None) -> None:
    """Render validated source URL and honest verification status."""
    st.markdown("#### Original Source Reference")
    if source_link is None or source_link.status is SourceLinkStatus.MISSING:
        render_unavailable_state(
            "Original source URL unavailable",
            source_link.reason if source_link and source_link.reason else "No source URL is recorded.",
        )
        return
    if source_link.status is SourceLinkStatus.INVALID or not source_link.url:
        render_error_panel(
            "Recorded source URL rejected",
            source_link.reason or "The recorded URL failed safety validation and is not linked.",
        )
        return

    parsed = urlparse(source_link.url)
    host = (parsed.hostname or "").lower().rstrip(".")
    is_reserved_demo = host == "example.invalid" or host.endswith(".example.invalid")
    if source_link.is_official_source_confirmed:
        ver_label, ver_tone = "OFFICIAL HOST CONFIRMED", "ok"
    elif is_reserved_demo:
        ver_label, ver_tone = "RESERVED DEMO HOST (UNVERIFIED)", "warn"
    else:
        ver_label, ver_tone = "UNVERIFIED SOURCE HOST", "warn"

    safe_url = html.escape(source_link.url, quote=True)
    safe_file = html.escape(original_filename or "Unavailable")
    st.markdown(
        '<div class="bt-panel-subtle">'
        f'<div class="bt-kv-key">Original Source Information</div>'
        f'<div style="margin:0.35rem 0;">'
        f'<a href="{safe_url}" target="_blank" rel="noopener noreferrer">{html.escape(source_link.url)}</a>'
        "</div>"
        f'<div style="display:flex;flex-wrap:wrap;gap:0.5rem;align-items:center;font-size:0.8rem;color:#5A606D;">'
        f'<span>Original filename: <span class="bt-mono">{safe_file}</span></span>'
        f'</div></div>',
        unsafe_allow_html=True,
    )
    render_status_badge(ver_label, ver_tone)
    if not source_link.is_official_source_confirmed:
        st.caption(
            "This hostname is not confirmed against a verified official-source register. "
            "Do not assume official ownership from the URL text or agency label alone."
        )


def render_document_details_page(services: ServiceBundle) -> None:
    """Render document metadata, page-level extracted text, and batch evidence."""
    render_section_header(
        "Document Details / Evidence",
        "Inspect source provenance, normalized metadata, exact 1-based machine-extracted page text, and linked batch records.",
        eyebrow="Evidence Verification",
    )

    if services.init_error is not None or services.evidence is None:
        render_unavailable_state(
            "Evidence service unavailable",
            services.init_error
            or "EvidenceService is unavailable because the configured data backend could not be initialized.",
        )
        return

    # Direct lookup bar so users can also jump to any known document/batch ID.
    with st.form("evidence_lookup_form", border=True):
        c1, c2, c3, c4 = st.columns([1.4, 0.8, 1.4, 1.0], vertical_alignment="bottom")
        with c1:
            doc_input = st.text_input(
                "Document ID",
                value=st.session_state.get(KEY_SELECTED_DOC_ID) or "",
                placeholder="e.g. demo_doc_001",
            )
        with c2:
            page_input = st.number_input(
                "Page (1-based)",
                min_value=1,
                step=1,
                value=int(st.session_state.get(KEY_SELECTED_PAGE_NUM) or 1),
            )
        with c3:
            batch_input = st.text_input(
                "Or Batch Record ID",
                value=st.session_state.get(KEY_SELECTED_BATCH_ID) or "",
                placeholder="e.g. demo_batch_001",
            )
        with c4:
            lookup_btn = st.form_submit_button("Load Evidence", type="primary", use_container_width=True)

    if lookup_btn:
        if batch_input.strip():
            open_batch_evidence(batch_input.strip(), doc_input.strip() or None, int(page_input))
        elif doc_input.strip():
            open_document_evidence(doc_input.strip(), int(page_input))
        else:
            st.warning("Enter a Document ID or Batch Record ID to load evidence.")

    selected_batch_id = st.session_state.get(KEY_SELECTED_BATCH_ID)
    selected_doc_id = st.session_state.get(KEY_SELECTED_DOC_ID)
    selected_page_num = int(st.session_state.get(KEY_SELECTED_PAGE_NUM) or 1)
    focus = st.session_state.get(KEY_EVIDENCE_MODE, "document")

    if not selected_doc_id and not selected_batch_id:
        render_empty_state(
            "No document or batch selected",
            "Open a record from Document Explorer or Batch Search, or enter a Document ID / Batch Record ID above.",
        )
        return

    # Batch-focused evidence panel when opened from Batch Search.
    if focus == "batch" and selected_batch_id:
        with st.spinner("Loading batch evidence..."):
            try:
                batch_ev = services.evidence.get_batch_evidence(selected_batch_id)
            except Exception as exc:
                render_error_panel("Could not load batch evidence", safe_error_message(exc))
                return

        if not batch_ev.available or batch_ev.batch is None:
            render_unavailable_state(
                "Batch record not found",
                batch_ev.reason or f"Batch record '{selected_batch_id}' is unavailable or expired.",
            )
            return

        b = batch_ev.batch
        render_provenance_strip(
            [
                ("Content Origin", b.content_origin, "info"),
                ("Extraction", b.extraction_status, infer_status_tone(b.extraction_status)),
                ("Data Class", "SYNTHETIC" if batch_ev.is_synthetic else "INDEXED", "warn" if batch_ev.is_synthetic else "ok"),
            ]
        )
        b_left, b_right = st.columns([1.05, 1.35], gap="medium", vertical_alignment="top")
        with b_left:
            render_kv_panel(
                [
                    ("Batch Record ID", b.batch_record_id),
                    ("Product Name", b.product_name),
                    ("Original Batch Number", b.batch_number_original),
                    ("Normalized Batch Number", b.batch_number_normalized),
                    ("Manufacturer", b.manufacturer),
                    ("Manufacturing Date", b.manufacturing_date),
                    ("Expiry Date", b.expiry_date),
                    ("Source-Stated Failure Reason", b.failure_reason),
                    ("Reporting Lab", b.reporting_lab),
                    ("Alert Month", b.alert_month),
                    ("List Type", b.list_type),
                    ("Exact Page Reference", f"Page {b.page_number}" + (f" (continued: {b.continued_on_pages})" if b.continued_on_pages else "")),
                ],
                title="Normalized Batch Metadata",
            )
            _render_source_link_panel(batch_ev.source_link, b.original_filename)
            ev_ind_summary = evaluate_batch_records([b])
            if ev_ind_summary.indicators:
                render_indicator_summary(ev_ind_summary, title="Batch Evidence Indicators")
            if b.document_id:
                st.button(
                    f"View Full Document Details ({b.document_id})",
                    key="ev_switch_to_doc",
                    use_container_width=True,
                    on_click=open_document_evidence,
                    args=(b.document_id, b.page_number),
                )

        with b_right:
            st.markdown("#### Original Extracted Table Row (Machine-Extracted)")
            raw_row = b.original_extracted_row or "(No original extracted row recorded.)"
            st.markdown(
                f'<div class="bt-evidence-box">{html.escape(raw_row)}</div>',
                unsafe_allow_html=True,
            )
            st.caption(batch_ev.extracted_text_disclaimer)

            st.markdown(f"#### Source Page Evidence (Page {b.page_number})")
            if batch_ev.page_available and batch_ev.page is not None:
                st.markdown(
                    '<div class="bt-reader-header">'
                    f'Page ID: <span class="bt-mono">{html.escape(batch_ev.page.page_id)}</span> · '
                    f'Origin: <span class="bt-mono">{html.escape(batch_ev.page.content_origin)}</span> · '
                    f'Status: <span class="bt-mono">{html.escape(batch_ev.page.extraction_status)}</span> · '
                    f'Characters: <strong>{batch_ev.page.char_count}</strong>'
                    "</div>",
                    unsafe_allow_html=True,
                )
                text_val = batch_ev.page.extracted_text or "(No text extracted for this page.)"
                st.markdown(f'<div class="bt-evidence-box">{html.escape(text_val)}</div>', unsafe_allow_html=True)
            else:
                render_unavailable_state(
                    f"Page {b.page_number} evidence unavailable",
                    batch_ev.page_reason or "Exact page text could not be loaded.",
                )

        st.caption(batch_ev.indexed_scope_notice)
        return

    # Document-focused details + page viewer + linked batches.
    if not selected_doc_id:
        render_empty_state("No document selected", "Select a document from Document Explorer.")
        return

    with st.spinner("Loading document details..."):
        try:
            doc_res = services.evidence.get_document_details(selected_doc_id)
        except Exception as exc:
            render_error_panel("Could not load document details", safe_error_message(exc))
            return

    if not doc_res.found or doc_res.document is None:
        render_unavailable_state(
            "Document not found",
            doc_res.reason or f"Document '{selected_doc_id}' is unavailable or no longer indexed.",
        )
        return

    doc = doc_res.document
    render_provenance_strip(
        [
            ("Content Origin", doc.content_origin, "info"),
            ("Extraction", doc.extraction_status, infer_status_tone(doc.extraction_status)),
            ("Document Status", doc.document_status, infer_status_tone(doc.document_status)),
            ("Data Class", "SYNTHETIC" if doc.is_synthetic else "INDEXED", "warn" if doc.is_synthetic else "ok"),
        ]
    )

    # V3 Split-screen layout: Left = Metadata & Provenance | Right = Page Evidence Reader.
    left_col, right_col = st.columns([1.05, 1.35], gap="medium", vertical_alignment="top")

    with left_col:
        render_kv_panel(
            [
                ("Document ID", doc.document_id),
                ("Source Document ID", doc.source_document_id),
                ("Title", doc.title),
                ("Source Organization / Agency", doc.agency),
                ("Category", doc.category),
                ("Publication Date", doc.publication_date),
                ("Source ID", doc.source_id),
                ("Retrieved At", doc.retrieved_at),
                ("File Type", doc.file_type),
                ("File Hash (SHA-256)", doc.file_hash),
                ("Indexed Pages", str(doc.page_count)),
                ("Linked Batch Records", str(doc.batch_record_count)),
            ],
            title="Normalized Document Metadata",
        )

        _render_source_link_panel(doc_res.source_link, doc.original_filename)

        # Linked batch evidence for this document via SearchService.
        st.markdown("#### Linked Batch Evidence")
        if services.search is None:
            render_unavailable_state(
                "Batch list unavailable",
                "SearchService is unavailable, so linked batch records cannot be listed.",
            )
        else:
            try:
                linked = services.search.search_batches(
                    BatchSearchFilters(document_id=doc.document_id),
                    pagination=PaginationParams(limit=50, offset=0),
                )
                if not linked.items:
                    render_empty_state(
                        "No linked batch records",
                        "No batch-level table rows are indexed for this document.",
                    )
                else:
                    for b in linked.items:
                        with st.container(border=True):
                            bc1, bc2 = st.columns([2.2, 1.0], vertical_alignment="center")
                            with bc1:
                                st.markdown(
                                    f"**{b.product_name}** — Batch `{b.batch_number_original}` "
                                    f"(normalized `{b.batch_number_normalized}`)  \n"
                                    f"{b.manufacturer} · Page {b.page_number} · `{b.batch_record_id}`"
                                )
                            with bc2:
                                st.button(
                                    "Inspect Batch",
                                    key=f"ev_batch_{b.batch_record_id}",
                                    use_container_width=True,
                                    on_click=open_batch_evidence,
                                    args=(b.batch_record_id, b.document_id, b.page_number),
                                )
            except Exception as exc:
                render_error_panel("Could not load linked batch records", safe_error_message(exc))

    with right_col:
        st.markdown(f"#### Machine-Extracted Page Text (Page {selected_page_num})")
        pg_nav1, pg_nav2, pg_nav3 = st.columns([1.0, 1.6, 1.0], vertical_alignment="center")
        with pg_nav1:
            st.button(
                "Previous Page",
                key="ev_page_prev",
                disabled=(selected_page_num <= 1),
                use_container_width=True,
                on_click=open_document_evidence,
                args=(doc.document_id, max(1, selected_page_num - 1)),
            )
        with pg_nav2:
            total_pages_hint = f" of {doc.page_count}" if doc.page_count > 0 else ""
            st.markdown(
                f"<div style='text-align:center;color:#5A606D;font-size:0.84rem;'>"
                f"Page {selected_page_num}{total_pages_hint}</div>",
                unsafe_allow_html=True,
            )
        with pg_nav3:
            st.button(
                "Next Page",
                key="ev_page_next",
                disabled=(doc.page_count > 0 and selected_page_num >= doc.page_count),
                use_container_width=True,
                on_click=open_document_evidence,
                args=(doc.document_id, selected_page_num + 1),
            )

        with st.spinner(f"Loading page {selected_page_num}..."):
            try:
                page_res = services.evidence.get_page_evidence(doc.document_id, selected_page_num)
            except Exception as exc:
                render_error_panel("Could not load page evidence", safe_error_message(exc))
                page_res = None

        if page_res is not None:
            if page_res.available and page_res.page is not None:
                pg = page_res.page
                st.markdown(
                    '<div class="bt-reader-header">'
                    f'Page ID: <span class="bt-mono">{html.escape(pg.page_id)}</span> · '
                    f'Origin: <span class="bt-mono">{html.escape(pg.content_origin)}</span> · '
                    f'Status: <span class="bt-mono">{html.escape(pg.extraction_status)}</span> · '
                    f'Parser: <span class="bt-mono">{html.escape(pg.parser_version)}</span> · '
                    f'Extracted: <span class="bt-mono">{html.escape(pg.extracted_at)}</span> · '
                    f'Chars: <strong>{pg.char_count}</strong>'
                    "</div>",
                    unsafe_allow_html=True,
                )
                body = pg.extracted_text if pg.extracted_text else "(No machine-extracted text recorded for this page.)"
                st.markdown(f'<div class="bt-evidence-box">{html.escape(body)}</div>', unsafe_allow_html=True)
                st.caption(page_res.extracted_text_disclaimer)
            else:
                render_unavailable_state(
                    f"Page {selected_page_num} unavailable",
                    page_res.reason or "This page is not available in indexed evidence.",
                )

    st.caption(doc_res.indexed_scope_notice)
