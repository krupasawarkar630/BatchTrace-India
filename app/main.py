"""BatchTrace India — Streamlit UI entry point (Prompt 16 Design System)."""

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
    render_disclaimer,
    render_error_panel,
    render_mode_banner,
    status_badge_html,
)
from app.views import (
    render_analytics_page,
    render_batch_search_page,
    render_document_details_page,
    render_document_explorer_page,
    render_overview_page,
    render_pipeline_monitor_page,
)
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
)
from app.styles import inject_theme
from backend.core.config import (
    APP_NAME,
    APP_TAGLINE,
    AppConfig,
    AppMode,
    ConfigurationError,
    load_config,
    validate_config,
)


def _render_sidebar(config: Optional[AppConfig]) -> str:
    """Render consistent branding, active mode badge, and 6-section navigation."""
    with st.sidebar:
        st.markdown(
            '<div class="bt-brand">'
            f'<p class="bt-brand-title">{APP_NAME}</p>'
            f'<p class="bt-brand-sub">{APP_TAGLINE}</p>'
            "</div>",
            unsafe_allow_html=True,
        )

        if config is None:
            mode_html = status_badge_html("CONFIG ERROR", "err")
            mode_note = "Runtime mode could not be loaded from configuration."
        elif config.mode is AppMode.DEMO:
            mode_html = f"{status_badge_html('DEMO', 'warn')} {status_badge_html('SYNTHETIC', 'warn')}"
            mode_note = "Illustrative local fixtures only. No Databricks connection."
        else:
            mode_html = status_badge_html("DATABRICKS", "info")
            mode_note = "Configured repository mode. No silent fallback to DEMO."

        st.markdown(
            '<div style="margin-bottom:0.85rem;">'
            '<div class="bt-kv-key" style="margin-bottom:0.25rem;">Active Data Mode</div>'
            f'<div style="margin-bottom:0.22rem;">{mode_html}</div>'
            f'<div style="font-size:0.75rem;color:#4E5752;line-height:1.35;">{mode_note}</div>'
            "</div>",
            unsafe_allow_html=True,
        )

        st.markdown('<div class="bt-kv-key" style="margin-bottom:0.2rem;">Navigation</div>', unsafe_allow_html=True)
        selected = st.radio(
            "Navigation",
            options=NAV_SECTIONS,
            key=KEY_NAV,
            label_visibility="collapsed",
        )

        st.divider()
        st.caption(
            "Mode is set via `BATCHTRACE_MODE` environment configuration "
            "(not a UI toggle). Absence of indexed records never proves safety or approval."
        )
    return selected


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

    # Persistent non-dismissible scope disclaimer visible across every section.
    render_disclaimer()

    if config is None:
        render_error_panel(
            "Configuration error",
            config_error or "Invalid application configuration. Check environment settings.",
        )
        return

    services = services_override if services_override is not None else build_service_bundle(config)

    # Persistent honest DEMO / DATABRICKS mode banner across every section.
    render_mode_banner(config.mode)
    if config.mode is AppMode.DATABRICKS:
        try:
            validate_config(config)
        except ConfigurationError as exc:
            st.error(str(exc))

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


if __name__ == "__main__":
    render_app()
