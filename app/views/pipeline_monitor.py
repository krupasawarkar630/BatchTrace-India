"""Pipeline Monitor page integrated directly with PipelineHealthService."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app.components import (
    infer_status_tone,
    render_error_panel,
    render_kv_panel,
    render_metric_card,
    render_section_header,
    render_status_badge,
    render_unavailable_state,
    safe_error_message,
)
from app.state import ServiceBundle


def _fmt_opt_int(val: int | None) -> str:
    return "Unavailable" if val is None else str(val)


def render_pipeline_monitor_page(services: ServiceBundle) -> None:
    """Render honest operational health across app, warehouse, and freshness dimensions."""
    render_section_header(
        "Pipeline Monitor",
        "Operational health separated strictly into Application Health, Warehouse Connectivity, and Data Freshness. Unknown or empty states are never labeled healthy.",
        eyebrow="Operations",
    )

    if not services.is_available or services.pipeline_health is None:
        render_unavailable_state(
            "Pipeline health service unavailable",
            services.init_error
            or "PipelineHealthService is unavailable because the configured data backend could not be initialized.",
        )
        return

    with st.spinner("Running operational health checks..."):
        try:
            report = services.pipeline_health.get_health_report()
        except Exception as exc:
            render_error_panel("Pipeline health check failed", safe_error_message(exc))
            return

    # 3 strictly independent dimensions.
    st.subheader("Core Health Dimensions")
    d1, d2, d3 = st.columns(3)
    for col, dim in zip(
        (d1, d2, d3),
        (
            report.application_health,
            report.warehouse_connectivity,
            report.data_freshness,
        ),
    ):
        with col:
            render_metric_card(
                dim.name,
                dim.status,
                dim.detail,
                tone=infer_status_tone(dim.status),
            )

    st.markdown("")
    st.subheader("Latest Ingestion Run")
    render_kv_panel(
        [
            ("Latest Run ID", report.latest_run_id),
            ("Run Status", report.run_status),
            ("Run Started At", report.run_started_at),
            ("Run Completed At", report.run_completed_at),
            ("Latest Successful Update", report.latest_successful_update),
            ("Input Count", _fmt_opt_int(report.input_count)),
            ("Accepted Count", _fmt_opt_int(report.accepted_count)),
            ("Rejected Count", _fmt_opt_int(report.rejected_count)),
            ("Duplicate Count", _fmt_opt_int(report.duplicate_count)),
        ],
        title="Run Telemetry (missing values remain Unavailable, never zero)",
    )

    c_left, c_right = st.columns(2)
    with c_left:
        st.subheader("Gold View Availability")
        gold_rows = [
            {
                "Gold View": t.view_name,
                "Status": t.status,
                "Detail": t.detail or "",
            }
            for t in report.gold_tables
        ]
        st.dataframe(pd.DataFrame(gold_rows), use_container_width=True, hide_index=True)

    with c_right:
        st.subheader("Source Freshness")
        if report.source_freshness:
            sf_rows = [
                {
                    "Source ID": s.source_id,
                    "Latest Retrieved": s.latest_retrieved_at or "Unavailable",
                    "Status": s.status,
                    "Synthetic": "Yes" if s.is_synthetic else "No",
                }
                for s in report.source_freshness
            ]
            st.dataframe(pd.DataFrame(sf_rows), use_container_width=True, hide_index=True)
        else:
            render_unavailable_state(
                "No source freshness rows",
                "No source summary timestamps were returned by the active backend.",
            )

    st.subheader("Individual Check Outcomes")
    check_rows = [
        {
            "Check": c.check_name,
            "Succeeded": "Yes" if c.succeeded else "No",
            "Status": c.status,
            "Detail": c.detail,
        }
        for c in report.checks
    ]
    st.dataframe(pd.DataFrame(check_rows), use_container_width=True, hide_index=True)

    if report.unavailable_fields:
        with st.container(border=True):
            st.markdown("**Unavailable Telemetry Fields (not fabricated)**")
            badges = " ".join(f"`{f}`" for f in report.unavailable_fields)
            st.markdown(badges)
            st.caption(
                "These fields are not recorded in the current Bronze/Silver/Gold schemas. "
                "Uptime percentages, success rates, and start timestamps are never invented."
            )
            render_status_badge("TELEMETRY GAP DISCLOSED", "warn")
