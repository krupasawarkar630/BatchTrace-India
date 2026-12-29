"""Overview landing page for BatchTrace India."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app.components import (
    altair_bar_chart,
    infer_status_tone,
    render_compact_health_strip,
    render_editorial_hero,
    render_empty_state,
    render_error_panel,
    render_freshness_label,
    render_kv_panel,
    render_metric_row,
    render_section_header,
    render_stage_pipeline,
    render_unavailable_state,
    safe_error_message,
    status_badge_html,
)
from app.state import (
    NAV_ANALYTICS,
    NAV_BATCHES,
    NAV_BILL_UPLOAD,
    NAV_CAMERA_SCAN,
    NAV_CHAT,
    NAV_DOCUMENTS,
    NAV_PIPELINE,
    ServiceBundle,
    navigate_to,
    open_batch_search,
)
from backend.core.config import AppConfig, AppMode


def _chart_df(items, *, label_col: str) -> pd.DataFrame:
    """Build a cohort-safe DataFrame preserving separate real/synthetic labels when mixed."""
    has_mixed = any(m.is_synthetic for m in items) and any(not m.is_synthetic for m in items)
    rows = []
    for m in items:
        label = f"{m.label} (Synthetic)" if (has_mixed and m.is_synthetic) else m.label
        rows.append(
            {
                label_col: label,
                "Count": m.count,
                "Share (%)": m.percentage if m.percentage is not None else "N/A",
            }
        )
    return pd.DataFrame(rows)


def render_overview_page(config: AppConfig, services: ServiceBundle) -> None:
    """Render the Overview landing dashboard using live service results only."""
    render_section_header(
        "Overview",
        "Medicine batch traceability, regulatory document discovery, and verifiable evidence.",
        eyebrow="BatchTrace India",
    )

    render_editorial_hero(
        "Medicine Batch Traceability & Verification",
        "BatchTrace India helps users explore medicine batch records, trace available evidence, identify suspicious patterns and understand verification results through a centralized platform.",
        heading="BatchTrace India",
        tagline="Every Medicine Has a Story. Verify Its Batch Before You Trust It.",
    )

    # Four prominent verification entry points.
    st.subheader("Start Verification")
    ep1, ep2, ep3, ep4 = st.columns(4, gap="medium")
    with ep1:
        st.markdown(
            '<div class="bt-entry-card bt-entry-card--active">'
            f'<div>{status_badge_html("Available Now", "ok")}'
            '<div class="bt-entry-title">Scan Medicine</div>'
            '<p class="bt-entry-desc">Camera capture or photo upload for medicine strip &amp; box labels.</p></div>'
            "</div>",
            unsafe_allow_html=True,
        )
        st.button(
            "Scan Medicine",
            key="ov_entry_scan",
            use_container_width=True,
            on_click=navigate_to,
            args=(NAV_CAMERA_SCAN,),
        )

    with ep2:
        st.markdown(
            '<div class="bt-entry-card bt-entry-card--active">'
            f'<div>{status_badge_html("Available Now", "ok")}'
            '<div class="bt-entry-title">Upload Medicine Bill</div>'
            '<p class="bt-entry-desc">Upload PDF or image bills for in-memory text &amp; local OCR extraction.</p></div>'
            "</div>",
            unsafe_allow_html=True,
        )
        st.button(
            "Upload Medicine Bill",
            key="ov_entry_bill",
            use_container_width=True,
            on_click=navigate_to,
            args=(NAV_BILL_UPLOAD,),
        )

    with ep3:
        st.markdown(
            '<div class="bt-entry-card bt-entry-card--active">'
            f'<div>{status_badge_html("Available Now", "ok")}'
            '<div class="bt-entry-title">Search Batch</div>'
            '<p class="bt-entry-desc">Search indexed medicine batch numbers, manufacturers, and alerts.</p></div>'
            "</div>",
            unsafe_allow_html=True,
        )
        st.button(
            "Search Batch",
            key="ov_entry_search_batch",
            type="primary",
            use_container_width=True,
            on_click=navigate_to,
            args=(NAV_BATCHES,),
        )

    with ep4:
        st.markdown(
            '<div class="bt-entry-card bt-entry-card--active">'
            f'<div>{status_badge_html("Available Now", "ok")}'
            '<div class="bt-entry-title">Ask BatchTrace</div>'
            '<p class="bt-entry-desc">Evidence-grounded assistant for batch and alert questions.</p></div>'
            "</div>",
            unsafe_allow_html=True,
        )
        st.button(
            "Ask BatchTrace",
            key="ov_entry_ask",
            use_container_width=True,
            on_click=navigate_to,
            args=(NAV_CHAT,),
        )

    # How It Works (4-step verification workflow).
    st.subheader("How It Works")
    render_stage_pipeline(
        [
            ("Step 01", "1. Scan or upload", "Scan or upload medicine information."),
            ("Step 02", "2. Extract details", "Extract medicine and batch details."),
            ("Step 03", "3. Compare records", "Compare batches against available records."),
            ("Step 04", "4. Review evidence", "Review evidence, alerts and verification results."),
        ]
    )

    # Trust and Transparency notice.
    demo_note = (
        "<li><strong>Demonstration data active:</strong> Current records shown in DEMO mode are synthetic/illustrative fixtures, not real regulatory findings.</li>"
        if config.mode is AppMode.DEMO
        else ""
    )
    st.markdown(
        '<div class="bt-trust-box">'
        '<div class="bt-trust-title">Trust &amp; Transparency</div>'
        '<ul class="bt-trust-list">'
        "<li><strong>Results depend on available records:</strong> BatchTrace India searches only the regulatory notices and batch records currently indexed.</li>"
        "<li><strong>Suspicious match is not proof:</strong> A suspicious match is not proof of counterfeit medicine.</li>"
        "<li><strong>Absence is not a verdict:</strong> No record found does not mean a medicine is fake or safe.</li>"
        "<li><strong>Verify officially:</strong> Users should verify important findings with official sources and regulatory authorities.</li>"
        f"{demo_note}"
        "</ul>"
        "</div>",
        unsafe_allow_html=True,
    )

    # Quick navigation & dedicated Batch Search entry point.
    with st.form("overview_quick_batch_form", border=True):
        qb1, qb2 = st.columns([2.6, 1.0], vertical_alignment="bottom")
        with qb1:
            quick_batch = st.text_input(
                "Quick Batch-Number Lookup",
                key="ov_quick_batch_input",
                placeholder="Enter exact or partial batch number (e.g. SYN-402)...",
            )
        with qb2:
            quick_submit = st.form_submit_button(
                "Search Batch Number",
                type="primary",
                use_container_width=True,
            )

    if quick_submit:
        if quick_batch.strip():
            open_batch_search(batch_query=quick_batch.strip())
            st.rerun()
        else:
            st.warning("Enter a batch number to search, or open Batch Search to use other filters.")

    col_a, col_b, col_c, col_d = st.columns(4)
    with col_a:
        st.button(
            "Explore Documents",
            key="ov_go_docs",
            use_container_width=True,
            on_click=navigate_to,
            args=(NAV_DOCUMENTS,),
        )
    with col_b:
        st.button(
            "Batch Search",
            key="ov_go_batches",
            use_container_width=True,
            on_click=navigate_to,
            args=(NAV_BATCHES,),
        )
    with col_c:
        st.button(
            "Full Analytics",
            key="ov_go_analytics",
            use_container_width=True,
            on_click=navigate_to,
            args=(NAV_ANALYTICS,),
        )
    with col_d:
        st.button(
            "Pipeline Monitor",
            key="ov_go_pipeline",
            use_container_width=True,
            on_click=navigate_to,
            args=(NAV_PIPELINE,),
        )

    if not services.is_available or services.analytics is None or services.pipeline_health is None:
        render_unavailable_state(
            "Data backend unavailable",
            services.init_error
            or "Operational metrics cannot be loaded because the configured data backend is unavailable.",
        )
        return

    analytics_report = None
    analytics_err = None
    health_report = None
    health_err = None

    with st.spinner("Loading overview metrics..."):
        try:
            analytics_report = services.analytics.get_analytics_report()
        except Exception as exc:
            analytics_err = safe_error_message(exc)
        try:
            health_report = services.pipeline_health.get_overview_health_summary()
        except Exception as exc:
            health_err = safe_error_message(exc)

    # Top KPI row (equal-height CSS grid with distinct pastel/slate accents; never hardcoded).
    kpi_cards: list[tuple[str, str, str | None, str]] = [
        (
            "Data Mode",
            config.mode.value,
            "Synthetic fixtures only" if config.mode is AppMode.DEMO else "Databricks SQL repo",
            "champagne" if config.mode is AppMode.DEMO else "slate",
        ),
    ]
    if analytics_report is not None:
        kpi_cards.extend(
            [
                (
                    "Indexed Documents",
                    str(analytics_report.total_documents),
                    "Synthetic demo documents" if analytics_report.contains_synthetic else "Indexed canonical documents",
                    "slate" if analytics_report.total_documents > 0 else "peach",
                ),
                (
                    "Represented Sources",
                    str(len(analytics_report.source_coverage)),
                    "Sources in Gold summary",
                    "lavender" if analytics_report.source_coverage else "peach",
                ),
                (
                    "Batch Records",
                    str(analytics_report.total_batches),
                    "Synthetic demo batch rows" if analytics_report.contains_synthetic else "Indexed batch-level rows",
                    "sage" if analytics_report.total_batches > 0 else "peach",
                ),
            ]
        )
    else:
        kpi_cards.extend(
            [
                ("Indexed Documents", "Unavailable", "Analytics query failed", "peach"),
                ("Represented Sources", "Unavailable", "Analytics query failed", "peach"),
                ("Batch Records", "Unavailable", "Analytics query failed", "peach"),
            ]
        )

    if health_report is not None:
        kpi_cards.append(
            (
                "Pipeline Status",
                health_report.run_status,
                f"Latest run: {health_report.latest_run_id}" if health_report.latest_run_id else "No pipeline run recorded",
                infer_status_tone(health_report.run_status),
            )
        )
    else:
        kpi_cards.append(("Pipeline Status", "Unavailable", "Health query failed", "clay"))

    render_metric_row(kpi_cards)

    freshness_ts = (
        analytics_report.data_freshness_at
        if (analytics_report and analytics_report.data_freshness_at)
        else (health_report.run_completed_at if health_report else None)
    )
    render_freshness_label(
        freshness_ts,
        is_synthetic=bool(config.mode is AppMode.DEMO),
    )

    if analytics_err:
        render_error_panel("Analytics summary unavailable", analytics_err)
    if health_err:
        render_error_panel("Pipeline health summary unavailable", health_err)

    # Latest ingestion & data quality summary.
    q_left, q_right = st.columns(2)
    with q_left:
        st.subheader("Ingestion Telemetry")
        if health_report is None:
            render_unavailable_state(
                "Ingestion telemetry unavailable",
                "Unable to query pipeline health status.",
            )
        else:
            render_kv_panel(
                [
                    ("Latest Successful Ingestion", health_report.latest_successful_update),
                    ("Latest Run ID", health_report.latest_run_id),
                    ("Latest Run Status", health_report.run_status),
                    ("Run Completed At", health_report.run_completed_at),
                ],
                subtle=True,
            )
    with q_right:
        st.subheader("Data-Quality Summary")
        if analytics_report is None:
            render_unavailable_state(
                "Data-quality summary unavailable",
                "Unable to query analytics data-quality metrics.",
            )
        else:
            dq = analytics_report.data_quality
            miss_pct = f"{dq.missing_date_percentage}%" if dq.missing_date_percentage is not None else "N/A"
            fail_pct = f"{dq.extraction_failure_percentage}%" if dq.extraction_failure_percentage is not None else "N/A"
            render_kv_panel(
                [
                    ("Missing Pub. Dates", f"{dq.missing_publication_date_count} ({miss_pct})"),
                    ("Extraction Failures", f"{dq.extraction_failure_count} ({fail_pct})"),
                    ("Silver Quarantine Rows", str(dq.silver_quarantine_count)),
                    ("Latest Silver Valid / Total", f"{dq.latest_silver_valid} / {dq.latest_silver_total}" if dq.latest_silver_total is not None else None),
                ],
                subtle=True,
            )

    # Agency & Category charts from actual AnalyticsService data.
    c1, c2 = st.columns(2, gap="medium")
    with c1:
        with st.container(border=True):
            st.subheader("Documents by Agency")
            if analytics_report is None:
                render_unavailable_state("Agency chart unavailable", "Analytics query failed.")
            elif not analytics_report.documents_by_agency:
                render_empty_state("No agency data", "No indexed documents available to chart.")
            else:
                df_ag = _chart_df(analytics_report.documents_by_agency, label_col="Agency")
                st.altair_chart(
                    altair_bar_chart(df_ag, category_col="Agency", color="#657D9B", horizontal=True, height=200),
                    use_container_width=True,
                )

    with c2:
        with st.container(border=True):
            st.subheader("Documents by Category")
            if analytics_report is None:
                render_unavailable_state("Category chart unavailable", "Analytics query failed.")
            elif not analytics_report.documents_by_category:
                render_empty_state("No category data", "No indexed documents available to chart.")
            else:
                df_cat = _chart_df(analytics_report.documents_by_category, label_col="Category")
                st.altair_chart(
                    altair_bar_chart(df_cat, category_col="Category", color="#9E9EC4", horizontal=True, height=200),
                    use_container_width=True,
                )

    # Extraction status summaries & publication periods.
    e1, e2, e3 = st.columns(3)
    with e1:
        st.subheader("Document Extraction")
        if analytics_report is None:
            render_unavailable_state("Unavailable", "Analytics query failed.")
        elif not analytics_report.document_extraction_status:
            render_empty_state("No records", "No document extraction rows.")
        else:
            st.dataframe(
                _chart_df(analytics_report.document_extraction_status, label_col="Status"),
                use_container_width=True,
                hide_index=True,
            )

    with e2:
        st.subheader("Batch Extraction")
        if analytics_report is None:
            render_unavailable_state("Unavailable", "Analytics query failed.")
        elif not analytics_report.batch_extraction_status:
            render_empty_state("No records", "No batch extraction rows.")
        else:
            st.dataframe(
                _chart_df(analytics_report.batch_extraction_status, label_col="Status"),
                use_container_width=True,
                hide_index=True,
            )

    with e3:
        st.subheader("Publication Periods")
        if analytics_report is None:
            render_unavailable_state("Unavailable", "Analytics query failed.")
        elif not analytics_report.documents_by_month:
            render_empty_state(
                "No dated documents",
                "Documents without publication dates are excluded from period trends.",
            )
        else:
            st.dataframe(
                _chart_df(analytics_report.documents_by_month, label_col="Period"),
                use_container_width=True,
                hide_index=True,
            )
            st.caption(
                f"Dated: {analytics_report.dated_document_count} | "
                f"Excluded (missing date): {analytics_report.excluded_missing_date_count}"
            )

    # Source coverage & compact health strip.
    st.subheader("Source Coverage")
    if analytics_report is None:
        render_unavailable_state(
            "Source coverage unavailable",
            "Unable to query source summary metrics from the active backend.",
        )
    elif not analytics_report.source_coverage:
        render_empty_state(
            "No sources indexed yet",
            "The source summary view returned zero rows. Absence of records does not imply safety or approval.",
        )
    else:
        src_rows = [
            {
                "Source ID": s.source_id,
                "Verification": s.source_verification_status or "UNKNOWN",
                "Documents": s.document_count,
                "Batches": s.batch_record_count,
                "Extraction Failures": s.extraction_failure_count,
                "Latest Retrieved": s.latest_retrieved_at or "Unavailable",
                "Synthetic": "Yes" if s.is_synthetic else "No",
            }
            for s in analytics_report.source_coverage
        ]
        st.dataframe(pd.DataFrame(src_rows), use_container_width=True, hide_index=True)

    st.subheader("Operational Health Strip")
    if health_report is None:
        render_unavailable_state(
            "Health dimensions unavailable",
            "Unable to query operational health status.",
        )
    else:
        render_compact_health_strip(
            [
                (dim.name, dim.status, dim.detail)
                for dim in (
                    health_report.application_health,
                    health_report.warehouse_connectivity,
                    health_report.data_freshness,
                )
            ]
        )
        if health_report.is_cached_summary and health_report.last_checked_at:
            st.caption(
                f"Cached health summary — last checked: {health_report.last_checked_at}. "
                "Open Pipeline Monitor for live diagnostic probes."
            )
        elif health_report.last_checked_at:
            st.caption(f"Health checked at: {health_report.last_checked_at}.")

    if analytics_report is not None:
        st.caption(analytics_report.indexed_scope_notice)
