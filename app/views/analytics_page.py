"""Analytics page integrated directly with AnalyticsService."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app.components import (
    altair_bar_chart,
    altair_multi_tone_bar_chart,
    render_empty_state,
    render_error_panel,
    render_freshness_label,
    render_metric_row,
    render_section_header,
    render_unavailable_state,
    safe_error_message,
)
from app.state import ServiceBundle


def _metrics_df(items, *, label_col: str) -> pd.DataFrame:
    has_mixed = any(m.is_synthetic for m in items) and any(not m.is_synthetic for m in items)
    return pd.DataFrame(
        [
            {
                label_col: f"{m.label} (Synthetic)" if (has_mixed and m.is_synthetic) else m.label,
                "Count": m.count,
                "Denominator": m.denominator,
                "Share (%)": m.percentage if m.percentage is not None else "N/A",
                "Synthetic": "Yes" if m.is_synthetic else "No",
            }
            for m in items
        ]
    )


def render_analytics_page(services: ServiceBundle) -> None:
    """Render reconciled distributions and data-quality summary from AnalyticsService."""
    render_section_header(
        "Analytics",
        "Reconciled distributions derived strictly from indexed Gold summary views. Real and synthetic denominators are never blended.",
        eyebrow="Coverage & Quality",
    )

    if not services.is_available or services.analytics is None:
        render_unavailable_state(
            "Analytics service unavailable",
            services.init_error
            or "AnalyticsService is unavailable because the configured data backend could not be initialized.",
        )
        return

    with st.spinner("Computing analytics from active repository..."):
        try:
            report = services.analytics.get_analytics_report()
        except Exception as exc:
            render_error_panel("Analytics query failed", safe_error_message(exc))
            return

    render_freshness_label(report.data_freshness_at, is_synthetic=report.contains_synthetic)

    pct = report.data_quality.missing_date_percentage
    pct_txt = f"{pct}%" if pct is not None else "N/A"
    epct = report.data_quality.extraction_failure_percentage
    epct_txt = f"{epct}%" if epct is not None else "N/A"
    render_metric_row(
        [
            ("Total Documents", str(report.total_documents), f"Availability: {report.data_quality.availability}", "forest"),
            ("Total Batch Rows", str(report.total_batches), "Distinct batch records", "gold"),
            (
                "Missing Pub. Dates",
                str(report.data_quality.missing_publication_date_count),
                f"Share of documents: {pct_txt}",
                "clay" if report.data_quality.missing_publication_date_count > 0 else "sage",
            ),
            (
                "Extraction Failures",
                str(report.data_quality.extraction_failure_count),
                f"Share of documents: {epct_txt}",
                "clay" if report.data_quality.extraction_failure_count > 0 else "sage",
            ),
        ]
    )

    if report.total_documents == 0 and report.total_batches == 0:
        render_empty_state(
            "No indexed records available for analytics",
            "Analytics views returned zero rows. No charts are rendered to avoid fabricated visuals.",
        )
        return

    c_left, c_right = st.columns(2, gap="medium")
    with c_left:
        with st.container(border=True):
            st.subheader("Documents by Agency")
            if report.documents_by_agency:
                df_ag = _metrics_df(report.documents_by_agency, label_col="Agency")
                st.altair_chart(
                    altair_multi_tone_bar_chart(
                        df_ag,
                        category_col="Agency",
                        title="Indexed Document Share by Agency",
                        horizontal=True,
                        height=220,
                    ),
                    use_container_width=True,
                )
                st.dataframe(df_ag, use_container_width=True, hide_index=True)
            else:
                render_empty_state("No agency data", "Agency summary returned zero rows.")

    with c_right:
        with st.container(border=True):
            st.subheader("Documents by Category")
            if report.documents_by_category:
                df_cat = _metrics_df(report.documents_by_category, label_col="Category")
                st.altair_chart(
                    altair_multi_tone_bar_chart(
                        df_cat,
                        category_col="Category",
                        title="Indexed Document Share by Category",
                        horizontal=True,
                        height=220,
                    ),
                    use_container_width=True,
                )
                st.dataframe(df_cat, use_container_width=True, hide_index=True)
            else:
                render_empty_state("No category data", "Category summary returned zero rows.")

    st.subheader("Documents by Publication Month / Year")
    st.caption(
        f"Dated documents included: **{report.dated_document_count}** | "
        f"Excluded (missing publication date): **{report.excluded_missing_date_count}** "
        f"(reconciles to total **{report.total_documents}**)."
    )
    if report.documents_by_month:
        df_m = _metrics_df(report.documents_by_month, label_col="Period")
        st.altair_chart(
            altair_bar_chart(df_m, category_col="Period", color="#657D9B", horizontal=False, height=220),
            use_container_width=True,
        )
        st.dataframe(df_m, use_container_width=True, hide_index=True)
    else:
        render_empty_state(
            "No dated documents available",
            "All indexed documents lack a valid publication date, so no month/year trend is plotted.",
        )

    e_left, e_right = st.columns(2, gap="medium")
    with e_left:
        with st.container(border=True):
            st.subheader("Document Extraction Status")
            if report.document_extraction_status:
                df_ds = _metrics_df(report.document_extraction_status, label_col="Status")
                st.altair_chart(
                    altair_multi_tone_bar_chart(
                        df_ds,
                        category_col="Status",
                        title="Document Pipeline Outcomes",
                        horizontal=False,
                        height=215,
                    ),
                    use_container_width=True,
                )
                st.dataframe(df_ds, use_container_width=True, hide_index=True)
            else:
                render_empty_state("No document extraction status rows", "No distribution rows available.")

    with e_right:
        with st.container(border=True):
            st.subheader("Batch Extraction Status")
            if report.batch_extraction_status:
                df_bs = _metrics_df(report.batch_extraction_status, label_col="Status")
                st.altair_chart(
                    altair_multi_tone_bar_chart(
                        df_bs,
                        category_col="Status",
                        title="Batch Table Extraction Outcomes",
                        horizontal=False,
                        height=215,
                    ),
                    use_container_width=True,
                )
                st.dataframe(df_bs, use_container_width=True, hide_index=True)
            else:
                render_empty_state("No batch extraction status rows", "No distribution rows available.")

    st.subheader("Source Coverage")
    if report.source_coverage:
        src_df = pd.DataFrame(
            [
                {
                    "Source ID": s.source_id,
                    "Verification": s.source_verification_status or "UNKNOWN",
                    "Documents": s.document_count,
                    "Pages": s.page_count,
                    "Batches": s.batch_record_count,
                    "Missing Dates": s.missing_date_count,
                    "Extraction Failures": s.extraction_failure_count,
                    "Latest Publication": s.latest_publication_date or "Unavailable",
                    "Latest Retrieved": s.latest_retrieved_at or "Unavailable",
                    "Synthetic": "Yes" if s.is_synthetic else "No",
                }
                for s in report.source_coverage
            ]
        )
        st.dataframe(src_df, use_container_width=True, hide_index=True)
    else:
        render_empty_state("No source coverage rows", "Source summary returned zero rows.")

    st.subheader("Data-Quality Summary")
    dq = report.data_quality
    dq_rows = [
        {"Metric": "Latest Silver Total", "Value": "Unavailable" if dq.latest_silver_total is None else str(dq.latest_silver_total)},
        {"Metric": "Latest Silver Valid", "Value": "Unavailable" if dq.latest_silver_valid is None else str(dq.latest_silver_valid)},
        {"Metric": "Latest Silver Invalid", "Value": "Unavailable" if dq.latest_silver_invalid is None else str(dq.latest_silver_invalid)},
        {"Metric": "Latest Silver Duplicates", "Value": "Unavailable" if dq.latest_silver_duplicates is None else str(dq.latest_silver_duplicates)},
        {"Metric": "Missing Source URL (latest Silver)", "Value": "Unavailable" if dq.latest_silver_missing_source_url is None else str(dq.latest_silver_missing_source_url)},
        {"Metric": "Batch Extraction Failures (latest Silver)", "Value": "Unavailable" if dq.latest_silver_batch_extraction_failures is None else str(dq.latest_silver_batch_extraction_failures)},
        {"Metric": "Total Silver Quarantine Rows", "Value": str(dq.silver_quarantine_count)},
        {"Metric": "Latest-Run Quarantine Rows", "Value": "Unavailable" if dq.silver_latest_run_quarantine_count is None else str(dq.silver_latest_run_quarantine_count)},
    ]
    st.dataframe(pd.DataFrame(dq_rows), use_container_width=True, hide_index=True)
    st.caption(report.indexed_scope_notice)
