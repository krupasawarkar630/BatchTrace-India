"""BatchTrace India — Streamlit UI entry point (Soft Neo-Brutalism + Editorial Minimalism)."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Optional

# Ensure repository root is importable when launched via `streamlit run app/main.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st

from app.components import (
    render_brand_header,
    render_connection_status_banner,
    render_disclaimer,
    render_error_panel,
    render_mode_banner,
    status_badge_html,
)
from backend.repositories.cache import CacheStatusSnapshot, STATE_CONNECTING
from app.state import (
    KEY_NAV,
    NAV_ANALYTICS,
    NAV_BATCHES,
    NAV_DOCUMENTS,
    NAV_EVIDENCE,
    NAV_OVERVIEW,
    NAV_PIPELINE,
    NAV_SECTIONS,
    ServiceBundle,
    build_service_bundle,
    init_session_state,
    navigate_to,
)
from app.styles import inject_theme
from app.views import (
    render_analytics_page,
    render_batch_search_page,
    render_document_details_page,
    render_document_explorer_page,
    render_overview_page,
    render_pipeline_monitor_page,
)
from backend.core.config import (
    APP_NAME,
    AppConfig,
    AppMode,
    ConfigurationError,
    load_config,
    validate_config,
)

_NAV_ICONS: dict[str, str] = {
    NAV_OVERVIEW: ":material/space_dashboard:",
    NAV_DOCUMENTS: ":material/find_in_page:",
    NAV_BATCHES: ":material/qr_code_scanner:",
    NAV_EVIDENCE: ":material/fact_check:",
    NAV_ANALYTICS: ":material/insights:",
    NAV_PIPELINE: ":material/monitoring:",
}


def _render_sidebar(config: Optional[AppConfig]) -> str:
    """Render restrained branding, icon+text navigation, and bottom environment badge."""
    active_section = st.session_state.get(KEY_NAV, NAV_OVERVIEW)
    if active_section not in NAV_SECTIONS:
        active_section = NAV_OVERVIEW

    with st.sidebar:
        render_brand_header(APP_NAME, "REGULATORY INTELLIGENCE")

        for idx, section in enumerate(NAV_SECTIONS):
            is_active = section == active_section
            st.button(
                section,
                key=f"bt_nav_btn_{idx}",
                icon=_NAV_ICONS[section],
                type="primary" if is_active else "secondary",
                use_container_width=True,
                on_click=navigate_to,
                args=(section,),
            )

        if config is None:
            mode_html = status_badge_html("CONFIG ERROR", "err")
            mode_note = "Configuration could not be loaded."
        elif config.mode is AppMode.DEMO:
            mode_html = f"{status_badge_html('DEMO', 'warn')} {status_badge_html('SYNTHETIC', 'warn')}"
            mode_note = "Synthetic local fixtures only. No Databricks connection."
        else:
            mode_html = status_badge_html("DATABRICKS", "info")
            mode_note = "Databricks SQL mode. No silent fallback to DEMO."

        st.markdown(
            '<div class="bt-sidebar-env">'
            '<div class="bt-kv-key" style="margin-bottom:0.28rem;">Environment</div>'
            f'<div style="margin-bottom:0.28rem;">{mode_html}</div>'
            f'<div style="font-size:0.74rem;color:#5A606D;line-height:1.35;">{mode_note}</div>'
            "</div>",
            unsafe_allow_html=True,
        )
    return active_section


def render_app(
    *,
    config_override: Optional[AppConfig] = None,
    services_override: Optional[ServiceBundle] = None,
) -> None:
    """Render the BatchTrace India multi-section Streamlit application."""
    st.set_page_config(
        page_title=APP_NAME,
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_theme()
    init_session_state()

    config: Optional[AppConfig] = config_override
    config_error: Optional[str] = None
    if config is None:
        try:
            config = load_config()
        except ConfigurationError as exc:
            config_error = str(exc)

    active_section = _render_sidebar(config)

    if config is None:
        render_error_panel(
            "Configuration error",
            config_error or "Invalid application configuration. Check environment settings.",
        )
        render_disclaimer()
        return

    services = services_override if services_override is not None else build_service_bundle(config)

    if config.mode is AppMode.DATABRICKS:
        try:
            validate_config(config)
        except ConfigurationError as exc:
            st.error(str(exc))

    conn_slot = None
    if config.mode is AppMode.DATABRICKS and services.cache_repo is not None:
        services.cache_repo.begin_render_cycle()
        conn_slot = st.empty()
        with conn_slot.container():
            render_connection_status_banner(CacheStatusSnapshot(state=STATE_CONNECTING))

    if active_section == NAV_OVERVIEW:
        render_overview_page(config, services)
    elif active_section == NAV_DOCUMENTS:
        render_document_explorer_page(services)
    elif active_section == NAV_BATCHES:
        render_batch_search_page(services)
    elif active_section == NAV_EVIDENCE:
        render_document_details_page(services)
    elif active_section == NAV_ANALYTICS:
        render_analytics_page(services)
    elif active_section == NAV_PIPELINE:
        render_pipeline_monitor_page(services)
    else:
        render_overview_page(config, services)

    if conn_slot is not None and services.cache_repo is not None:
        snap = services.cache_repo.get_status_snapshot()
        if snap.queries_executed == 0 and snap.state == STATE_CONNECTING:
            conn_slot.empty()
        else:
            with conn_slot.container():
                render_connection_status_banner(snap)

    # Persistent honest mode banner and scope disclaimer anchored at the page footer.
    st.markdown('<div class="bt-section-gap"></div>', unsafe_allow_html=True)
    render_mode_banner(config.mode)
    render_disclaimer()


if __name__ == "__main__":
    render_app()
