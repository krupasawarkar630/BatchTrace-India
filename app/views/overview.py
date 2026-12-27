"""Overview landing page for BatchTrace India."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app.components import (
    infer_status_tone,
    render_empty_state,
    render_error_panel,
    render_freshness_label,
    render_kv_panel,
    render_metric_card,
    render_section_header,
    render_status_badge,
    render_unavailable_state,
    safe_error_message,
)
from app.state import (
    NAV_ANALYTICS,
    NAV_BATCHES,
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
        "Public regulatory medicine-document discovery and batch-level evidence platform.",
        eyebrow="BatchTrace India",
    )

    st.markdown(
        "BatchTrace India indexes permitted public regulatory notices, extracts page-level text "
        "and batch table rows with provenance, and links every finding back to its recorded source."
    )

    # Quick navigation & dedicated Batch Search entry point.
    with st.form("overview_quick_batch_form", border=True):
        qb1, qb2 = st.columns([2.6, 1.0])
        with qb1:
            quick_batch = st.text_input(
                "Quick Batch-Number Lookup",
                key="ov_quick_batch_input",
                placeholder="Enter exact or partial batch number (e.g. SYN-402)...",
            )
        with qb2:
            st.markdown("<div style='height:1.65rem;'></div>", unsafe_allow_html=True)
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

    st.markdown("")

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
            health_report = services.pipeline_health.get_health_report()
        except Exception as exc:
            health_err = safe_error_message(exc)

    # Top KPI row (never hardcoded; shows Unavailable on error).
    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        mode_tone = "warn" if config.mode is AppMode.DEMO else "accent"
        mode_caption = (
            "Synthetic fixtures only"
            if config.mode is AppMode.DEMO
            else "Databricks SQL repo"
        )
        render_metric_card("Data Mode", config.mode.value, mode_caption, tone=mode_tone)

    with k2:
        if analytics_report is not None:
            doc_cap = (
                "Synthetic demo documents"
                if analytics_report.contains_synthetic
                else "Indexed canonical documents"
            )
            render_metric_card(
                "Indexed Documents",
                str(analytics_report.total_documents),
                doc_cap,
                tone="accent" if analytics_report.total_documents > 0 else "warn",
            )
        else:
            render_metric_card("Indexed Documents", "Unavailable", "Analytics query failed", tone="err")

    with k3:
        if analytics_report is not None:
            render_metric_card(
                "Represented Sources",
                str(len(analytics_report.source_coverage)),
                "Sources in Gold summary",
                tone="accent" if analytics_report.source_coverage else "warn",
            )
        else:
            render_metric_card("Represented Sources", "Unavailable", "Analytics query failed", tone="err")

    with k4:
        if analytics_report is not None:
            batch_cap = (
                "Synthetic demo batch rows"
                if analytics_report.contains_synthetic
                else "Indexed batch-level rows"
            )
            render_metric_card(
                "Batch Records",
                str(analytics_report.total_batches),
                batch_cap,
                tone="accent" if analytics_report.total_batches > 0 else "warn",
            )
        else:
            render_metric_card("Batch Records", "Unavailable", "Analytics query failed", tone="err")

    with k5:
        if health_report is not None:
            run_status = health_report.run_status
            run_cap = (
                f"Latest run: {health_report.latest_run_id}"
                if health_report.latest_run_id
                else "No pipeline run recorded"
            )
            render_metric_card(
                "Pipeline Status",
                run_status,
                run_cap,
                tone=infer_status_tone(run_status),
            )
        else:
            render_metric_card("Pipeline Status", "Unavailable", "Health query failed", tone="err")

    st.markdown("")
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
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Documents by Agency")
        if analytics_report is None:
            render_unavailable_state("Agency chart unavailable", "Analytics query failed.")
        elif not analytics_report.documents_by_agency:
            render_empty_state("No agency data", "No indexed documents available to chart.")
        else:
            df_ag = _chart_df(analytics_report.documents_by_agency, label_col="Agency")
            st.bar_chart(df_ag.set_index("Agency")["Count"], color="#1B5E63")

    with c2:
        st.subheader("Documents by Category")
        if analytics_report is None:
            render_unavailable_state("Category chart unavailable", "Analytics query failed.")
        elif not analytics_report.documents_by_category:
            render_empty_state("No category data", "No indexed documents available to chart.")
        else:
            df_cat = _chart_df(analytics_report.documents_by_category, label_col="Category")
            st.bar_chart(df_cat.set_index("Category")["Count"], color="#2E6A4F")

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

    # Source coverage & health dimensions.
    left, right = st.columns([1.35, 1.0])
    with left:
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

    with right:
        st.subheader("Health Dimensions")
        if health_report is None:
            render_unavailable_state(
                "Health dimensions unavailable",
                "Unable to query operational health status.",
            )
        else:
            for dim in (
                health_report.application_health,
                health_report.warehouse_connectivity,
                health_report.data_freshness,
            ):
                with st.container(border=True):
                    hc1, hc2 = st.columns([1.4, 1.0])
                    with hc1:
                        st.markdown(f"**{dim.name}**")
                    with hc2:
                        render_status_badge(dim.status)
                    st.caption(dim.detail)

    if analytics_report is not None:
        st.caption(analytics_report.indexed_scope_notice)
