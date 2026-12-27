"""Document Explorer page integrated directly with SearchService & ExportService."""

from __future__ import annotations

import streamlit as st

from app.components import (
    documents_to_dataframe,
    render_empty_state,
    render_error_panel,
    render_section_header,
    render_status_badge,
    render_unavailable_state,
    safe_error_message,
)
from app.state import (
    KEY_DOC_AGENCY,
    KEY_DOC_CATEGORY,
    KEY_DOC_EXT_STATUS,
    KEY_DOC_FILTER_SIG,
    KEY_DOC_FROM,
    KEY_DOC_OFFSET,
    KEY_DOC_PAGE_SIZE,
    KEY_DOC_QUERY,
    KEY_DOC_SORT,
    KEY_DOC_SOURCE,
    KEY_DOC_STATUS,
    KEY_DOC_SUBMITTED,
    KEY_DOC_TO,
    ServiceBundle,
    open_batch_search,
    open_document_evidence,
    prune_selected_document,
    reset_document_filters,
)
from backend.repositories.contracts import PaginationParams
from backend.services.search import DOCUMENT_SORT_OPTIONS, DocumentSearchFilters

_EXT_STATUS_OPTIONS = ("Any", "EXTRACTED", "PARTIAL", "OCR_PENDING", "FAILED", "EMPTY", "UNSUPPORTED")
_DOC_STATUS_OPTIONS = ("Any", "ACCEPTED", "QUARANTINED", "REJECTED")


def _opt_select(value: str) -> str | None:
    return None if value == "Any" else value


def _opt_date_str(value) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def render_document_explorer_page(services: ServiceBundle) -> None:
    """Render filterable document search with pagination, CSV export, and evidence links."""
    render_section_header(
        "Document Explorer",
        "Search indexed regulatory documents by title, identifier, agency, category, date range, or status.",
        eyebrow="Discovery",
    )

    if not services.is_available or services.search is None:
        render_unavailable_state(
            "Document search unavailable",
            services.init_error
            or "SearchService is unavailable because the configured data backend could not be initialized.",
        )
        return

    with st.form("doc_search_form", border=True):
        query_val = st.text_input(
            "Title, Document ID, Source Document ID, or keyword",
            key=KEY_DOC_QUERY,
            placeholder="e.g. Drug Quality Notice, demo_doc_001, DEMO-NOTICE-2026-12",
            help="Matched independently per field (title, agency, category, document ID, source document ID, and snippet) via SearchService.",
        )

        r1c1, r1c2, r1c3 = st.columns(3)
        with r1c1:
            agency_val = st.text_input("Agency", key=KEY_DOC_AGENCY, placeholder="e.g. Synthetic Demo Agency")
        with r1c2:
            category_val = st.text_input("Category", key=KEY_DOC_CATEGORY, placeholder="e.g. Drug Quality Alert")
        with r1c3:
            source_val = st.text_input("Source ID", key=KEY_DOC_SOURCE, placeholder="e.g. demo_synthetic_alerts")

        r2c1, r2c2, r2c3, r2c4 = st.columns(4)
        with r2c1:
            ext_val = st.selectbox("Extraction Status", _EXT_STATUS_OPTIONS, key=KEY_DOC_EXT_STATUS)
        with r2c2:
            doc_status_val = st.selectbox("Document Status", _DOC_STATUS_OPTIONS, key=KEY_DOC_STATUS)
        with r2c3:
            pub_from_val = st.date_input("Published From", value=None, key=KEY_DOC_FROM)
        with r2c4:
            pub_to_val = st.date_input("Published To", value=None, key=KEY_DOC_TO)

        r3c1, r3c2, r3c3 = st.columns([1.4, 1.0, 1.6])
        with r3c1:
            sort_val = st.selectbox("Sort Order", DOCUMENT_SORT_OPTIONS, key=KEY_DOC_SORT)
        with r3c2:
            page_size = st.selectbox("Rows / Page", (10, 25, 50), index=1, key=KEY_DOC_PAGE_SIZE)
        with r3c3:
            st.markdown("<div style='height:1.65rem;'></div>", unsafe_allow_html=True)
            b1, b2 = st.columns(2)
            with b1:
                submitted = st.form_submit_button("Search Documents", type="primary", use_container_width=True)
            with b2:
                st.form_submit_button(
                    "Clear Filters",
                    use_container_width=True,
                    on_click=reset_document_filters,
                )

    filter_sig = (
        query_val,
        agency_val,
        category_val,
        source_val,
        ext_val,
        doc_status_val,
        _opt_date_str(pub_from_val),
        _opt_date_str(pub_to_val),
        sort_val,
        page_size,
    )
    if submitted:
        st.session_state[KEY_DOC_SUBMITTED] = True
        if st.session_state.get(KEY_DOC_FILTER_SIG) != filter_sig:
            st.session_state[KEY_DOC_OFFSET] = 0
            st.session_state[KEY_DOC_FILTER_SIG] = filter_sig
            st.session_state.pop("bt_doc_csv_payload", None)
            st.session_state.pop("bt_doc_csv_note", None)
    elif st.session_state.get(KEY_DOC_SUBMITTED) and st.session_state.get(KEY_DOC_FILTER_SIG) != filter_sig:
        # Reset pagination automatically when active filters change.
        st.session_state[KEY_DOC_OFFSET] = 0
        st.session_state[KEY_DOC_FILTER_SIG] = filter_sig
        st.session_state.pop("bt_doc_csv_payload", None)
        st.session_state.pop("bt_doc_csv_note", None)

    if not st.session_state.get(KEY_DOC_SUBMITTED):
        render_empty_state(
            "Ready to search documents",
            "Enter a search term or apply at least one filter, then click Search Documents.",
        )
        return

    filters = DocumentSearchFilters(
        query=query_val,
        agency=agency_val,
        category=category_val,
        source_id=source_val,
        extraction_status=_opt_select(ext_val),
        document_status=_opt_select(doc_status_val),
        published_from=_opt_date_str(pub_from_val),
        published_to=_opt_date_str(pub_to_val),
        sort_by=sort_val,
    )
    offset = int(st.session_state.get(KEY_DOC_OFFSET, 0))
    pagination = PaginationParams(limit=int(page_size), offset=offset)

    with st.spinner("Searching indexed documents..."):
        try:
            result = services.search.search_documents(filters, pagination=pagination)
        except Exception as exc:
            render_error_panel("Document search failed", safe_error_message(exc))
            return

    if not result.query_executed:
        render_empty_state(
            "No search criteria applied",
            result.status_message or "Enter a keyword or filter to query indexed documents.",
        )
        return

    if not result.items:
        prune_selected_document(set())
        render_empty_state(
            "No matching documents found",
            "No indexed documents matched your filters. Absence from indexed records does not establish medicine safety, approval, or non-existence.",
        )
        return

    valid_ids = {item.document_id for item in result.items}
    stale_cleared = prune_selected_document(valid_ids)
    if stale_cleared:
        st.info("Previous document selection was cleared because it is no longer in the current result page.")

    start_idx = result.offset + 1
    end_idx = result.offset + len(result.items)
    meta_col, export_col = st.columns([2.2, 1.0])
    with meta_col:
        st.markdown(
            f"**Showing {start_idx}–{end_idx} of {result.total_count} matching document(s)**"
        )
    with export_col:
        if services.export is not None:
            if st.button("Prepare Filtered CSV", key="doc_prep_csv", use_container_width=True):
                try:
                    csv_res = services.export.export_documents(filters)
                    st.session_state["bt_doc_csv_payload"] = csv_res.csv_content
                    st.session_state["bt_doc_csv_note"] = (
                        csv_res.status_message
                        or f"Ready: {csv_res.exported_count} row(s) (formula-injection sanitized UTF-8 CSV)."
                    )
                except Exception as exc:
                    render_error_panel("CSV export failed", safe_error_message(exc))
            if st.session_state.get("bt_doc_csv_payload"):
                st.download_button(
                    "Download Documents CSV",
                    data=st.session_state["bt_doc_csv_payload"],
                    file_name="batchtrace_documents.csv",
                    mime="text/csv",
                    key="doc_download_csv",
                    use_container_width=True,
                )
                st.caption(st.session_state.get("bt_doc_csv_note", ""))

    st.dataframe(documents_to_dataframe(result.items), use_container_width=True, hide_index=True)

    # Compact per-row expandable cards for narrow screens and direct evidence links.
    st.markdown("#### Open Document Details")
    for doc in result.items:
        label = f"{doc.document_id} — {doc.title or 'Untitled'}"
        with st.expander(label, expanded=False):
            c1, c2 = st.columns([2.4, 1.0])
            with c1:
                st.markdown(
                    f"**Agency:** {doc.agency or 'Unavailable'}  \n"
                    f"**Category:** {doc.category or 'Unavailable'}  \n"
                    f"**Source Document ID:** `{doc.source_document_id or 'Unavailable'}`  \n"
                    f"**Published:** {doc.publication_date or 'Unavailable'} | **Pages:** {doc.page_count} | **Batches:** {doc.batch_record_count}"
                )
                if doc.text_snippet:
                    st.caption(
                        f"Indexed snippet (p. {doc.snippet_source_page or 'N/A'}): {doc.text_snippet}"
                    )
            with c2:
                render_status_badge(doc.extraction_status)
                st.markdown("")
                st.button(
                    "Open Details / Evidence",
                    key=f"open_doc_{doc.document_id}",
                    use_container_width=True,
                    on_click=open_document_evidence,
                    args=(doc.document_id, doc.snippet_source_page or 1),
                )
                st.button(
                    "Search Batches in Doc",
                    key=f"doc_to_batch_{doc.document_id}",
                    use_container_width=True,
                    on_click=open_batch_search,
                    kwargs={"document_id": doc.document_id},
                )

    # Pagination controls.
    p1, p2, p3 = st.columns([1.0, 2.0, 1.0])
    with p1:
        if st.button("Previous Page", key="doc_prev", disabled=(result.offset <= 0), use_container_width=True):
            st.session_state[KEY_DOC_OFFSET] = max(0, result.offset - result.limit)
            st.rerun()
    with p2:
        page_num = (result.offset // result.limit) + 1
        st.markdown(
            f"<div style='text-align:center;padding-top:0.4rem;color:#4E5752;font-size:0.84rem;'>Page {page_num}</div>",
            unsafe_allow_html=True,
        )
    with p3:
        if st.button("Next Page", key="doc_next", disabled=(not result.has_more), use_container_width=True):
            st.session_state[KEY_DOC_OFFSET] = result.offset + result.limit
            st.rerun()

    st.caption(result.indexed_scope_notice)
