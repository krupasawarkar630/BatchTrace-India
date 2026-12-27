"""Batch Search page integrated with SearchService & ExportService."""

from __future__ import annotations

import streamlit as st

from app.components import (
    batches_to_dataframe,
    render_empty_state,
    render_error_panel,
    render_section_header,
    render_status_badge,
    render_unavailable_state,
    safe_error_message,
)
from app.state import (
    KEY_BATCH_DOC_ID,
    KEY_BATCH_FILTER_SIG,
    KEY_BATCH_LAB,
    KEY_BATCH_LIST_TYPE,
    KEY_BATCH_MFG,
    KEY_BATCH_MONTH,
    KEY_BATCH_OFFSET,
    KEY_BATCH_PAGE_SIZE,
    KEY_BATCH_PRODUCT,
    KEY_BATCH_QUERY,
    KEY_BATCH_SORT,
    KEY_BATCH_SUBMITTED,
    ServiceBundle,
    open_batch_evidence,
    prune_selected_batch,
    reset_batch_filters,
)
from backend.repositories.contracts import PaginationParams
from backend.services.search import BATCH_SORT_OPTIONS, BatchSearchFilters


def render_batch_search_page(services: ServiceBundle) -> None:
    """Render medicine batch-level search preserving distinct manufacturer/doc rows."""
    render_section_header(
        "Batch Search",
        "Search exact or partial normalized batch numbers. Identical batch numbers from different manufacturers or documents always remain separate rows.",
        eyebrow="Batch Discovery",
    )

    if not services.is_available or services.search is None:
        render_unavailable_state(
            "Batch search unavailable",
            services.init_error
            or "SearchService is unavailable because the configured data backend could not be initialized.",
        )
        return

    with st.form("batch_search_form", border=True):
        r1c1, r1c2, r1c3 = st.columns([1.2, 1.2, 1.2])
        with r1c1:
            batch_q = st.text_input(
                "Batch Number (exact or partial)",
                key=KEY_BATCH_QUERY,
                placeholder="e.g. SYN-402 or syn 402",
                help="Exact normalized matches are ranked before partial matches.",
            )
        with r1c2:
            product_val = st.text_input("Product Name", key=KEY_BATCH_PRODUCT, placeholder="e.g. Tablet 500mg")
        with r1c3:
            mfg_val = st.text_input("Manufacturer", key=KEY_BATCH_MFG, placeholder="e.g. Synthetic Alpha Pharma")

        r2c1, r2c2, r2c3, r2c4 = st.columns(4)
        with r2c1:
            lab_val = st.text_input("Reporting Laboratory", key=KEY_BATCH_LAB, placeholder="e.g. Central Lab A")
        with r2c2:
            month_val = st.text_input("Alert Month (YYYY-MM)", key=KEY_BATCH_MONTH, placeholder="e.g. 2026-12")
        with r2c3:
            list_val = st.text_input("List Type", key=KEY_BATCH_LIST_TYPE, placeholder="e.g. SYNTHETIC_DEMO_LIST")
        with r2c4:
            doc_id_val = st.text_input("Source Document ID", key=KEY_BATCH_DOC_ID, placeholder="e.g. demo_doc_001")

        r3c1, r3c2, r3c3 = st.columns([1.4, 1.0, 1.6])
        with r3c1:
            sort_val = st.selectbox("Sort Order", BATCH_SORT_OPTIONS, key=KEY_BATCH_SORT)
        with r3c2:
            page_size = st.selectbox("Rows / Page", (10, 25, 50), index=1, key=KEY_BATCH_PAGE_SIZE)
        with r3c3:
            st.markdown("<div style='height:1.65rem;'></div>", unsafe_allow_html=True)
            b1, b2 = st.columns(2)
            with b1:
                submitted = st.form_submit_button("Search Batches", type="primary", use_container_width=True)
            with b2:
                st.form_submit_button(
                    "Clear Filters",
                    use_container_width=True,
                    on_click=reset_batch_filters,
                )

    filter_sig = (batch_q, product_val, mfg_val, lab_val, month_val, list_val, doc_id_val, sort_val, page_size)
    if submitted:
        st.session_state[KEY_BATCH_SUBMITTED] = True
        if st.session_state.get(KEY_BATCH_FILTER_SIG) != filter_sig:
            st.session_state[KEY_BATCH_OFFSET] = 0
            st.session_state[KEY_BATCH_FILTER_SIG] = filter_sig
            st.session_state.pop("bt_batch_csv_payload", None)
            st.session_state.pop("bt_batch_csv_note", None)
    elif st.session_state.get(KEY_BATCH_SUBMITTED) and st.session_state.get(KEY_BATCH_FILTER_SIG) != filter_sig:
        st.session_state[KEY_BATCH_OFFSET] = 0
        st.session_state[KEY_BATCH_FILTER_SIG] = filter_sig
        st.session_state.pop("bt_batch_csv_payload", None)
        st.session_state.pop("bt_batch_csv_note", None)

    if not st.session_state.get(KEY_BATCH_SUBMITTED):
        render_empty_state(
            "Ready to search medicine batch records",
            "Enter a batch number or apply any batch filter, then click Search Batches.",
        )
        return

    filters = BatchSearchFilters(
        batch_query=batch_q,
        product_name=product_val,
        manufacturer=mfg_val,
        reporting_lab=lab_val,
        alert_month=month_val,
        list_type=list_val,
        document_id=doc_id_val,
        sort_by=sort_val,
    )
    offset = int(st.session_state.get(KEY_BATCH_OFFSET, 0))
    pagination = PaginationParams(limit=int(page_size), offset=offset)

    with st.spinner("Searching indexed batch records..."):
        try:
            result = services.search.search_batches(filters, pagination=pagination)
        except Exception as exc:
            render_error_panel("Batch search failed", safe_error_message(exc))
            return

    if not result.query_executed:
        render_empty_state(
            "Batch query could not be executed",
            result.status_message or "Enter a valid batch number or filter.",
        )
        return

    if not result.items:
        prune_selected_batch(set())
        render_empty_state(
            "No matching batch records found",
            "No indexed batch records matched your query. Absence from indexed records does NOT indicate that a medicine or batch is safe, approved, or authentic.",
        )
        return

    valid_batch_ids = {b.batch_record_id for b in result.items}
    if prune_selected_batch(valid_batch_ids):
        st.info("Previous batch selection was cleared because it is no longer in the current result page.")

    norm_note = (
        f" | Normalized query: `{result.normalized_batch_query}`"
        if result.normalized_batch_query
        else ""
    )
    meta_col, export_col = st.columns([2.2, 1.0])
    with meta_col:
        st.markdown(
            f"**Showing {result.offset + 1}–{result.offset + len(result.items)} of "
            f"{result.total_count} batch record(s)**{norm_note}"
        )
    with export_col:
        if services.export is not None:
            if st.button("Prepare Filtered CSV", key="batch_prep_csv", use_container_width=True):
                try:
                    csv_res = services.export.export_batches(filters)
                    st.session_state["bt_batch_csv_payload"] = csv_res.csv_content
                    st.session_state["bt_batch_csv_note"] = (
                        csv_res.status_message
                        or f"Ready: {csv_res.exported_count} row(s) (formula-injection sanitized UTF-8 CSV)."
                    )
                except Exception as exc:
                    render_error_panel("CSV export failed", safe_error_message(exc))
            if st.session_state.get("bt_batch_csv_payload"):
                st.download_button(
                    "Download Batches CSV",
                    data=st.session_state["bt_batch_csv_payload"],
                    file_name="batchtrace_batches.csv",
                    mime="text/csv",
                    key="batch_download_csv",
                    use_container_width=True,
                )
                st.caption(st.session_state.get("bt_batch_csv_note", ""))

    st.dataframe(batches_to_dataframe(result.items), use_container_width=True, hide_index=True)

    st.markdown("#### Open Batch Evidence")
    for b in result.items:
        match_tag = "EXACT" if b.match_rank == 0 else ("PARTIAL" if b.match_rank == 1 else "FILTERED")
        header = f"{b.batch_number_original} — {b.product_name} | {b.manufacturer} ({b.document_id}, p. {b.page_number})"
        with st.expander(header, expanded=False):
            c1, c2 = st.columns([2.4, 1.0])
            with c1:
                st.markdown(
                    f"**Batch Record ID:** `{b.batch_record_id}`  \n"
                    f"**Original / Normalized:** `{b.batch_number_original}` / `{b.batch_number_normalized}`  \n"
                    f"**Manufacturer:** {b.manufacturer}  \n"
                    f"**Mfg / Expiry:** {b.manufacturing_date or 'Unavailable'} / {b.expiry_date or 'Unavailable'}  \n"
                    f"**Failure Reason:** {b.failure_reason or 'Unavailable'}  \n"
                    f"**Reporting Lab:** {b.reporting_lab or 'Unavailable'} | **Alert Month:** {b.alert_month or 'Unavailable'}  \n"
                    f"**Source Doc:** `{b.document_id}` (Page {b.page_number})"
                )
            with c2:
                render_status_badge(match_tag, "ok" if match_tag == "EXACT" else "info")
                render_status_badge(b.extraction_status)
                st.markdown("")
                st.button(
                    "Open Batch Evidence",
                    key=f"open_batch_{b.batch_record_id}",
                    use_container_width=True,
                    on_click=open_batch_evidence,
                    args=(b.batch_record_id, b.document_id, b.page_number),
                )

    p1, p2, p3 = st.columns([1.0, 2.0, 1.0])
    with p1:
        if st.button("Previous Page", key="batch_prev", disabled=(result.offset <= 0), use_container_width=True):
            st.session_state[KEY_BATCH_OFFSET] = max(0, result.offset - result.limit)
            st.rerun()
    with p2:
        page_num = (result.offset // result.limit) + 1
        st.markdown(
            f"<div style='text-align:center;padding-top:0.4rem;color:#4E5752;font-size:0.84rem;'>Page {page_num}</div>",
            unsafe_allow_html=True,
        )
    with p3:
        if st.button("Next Page", key="batch_next", disabled=(not result.has_more), use_container_width=True):
            st.session_state[KEY_BATCH_OFFSET] = result.offset + result.limit
            st.rerun()

    st.caption(result.indexed_scope_notice)
