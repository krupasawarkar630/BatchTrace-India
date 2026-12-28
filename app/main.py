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
    KEY_VIEW_MODE,
    NAV_ANALYTICS,
    NAV_BATCHES,
    NAV_BILL_UPLOAD,
    NAV_CAMERA_SCAN,
    NAV_CHAT,
    NAV_DOCUMENTS,
    NAV_EVIDENCE,
    NAV_OVERVIEW,
    NAV_PIPELINE,
    NAV_SECTIONS,
    NAV_VENDOR_NOTIFY,
    ServiceBundle,
    build_service_bundle,
    enter_dashboard,
    init_session_state,
    navigate_to,
    return_to_landing,
)
from app.styles import inject_theme
from app.views import (
    render_analytics_page,
    render_batch_search_page,
    render_bill_upload_page,
    render_camera_scan_page,
    render_chat_assistant_page,
    render_document_details_page,
    render_document_explorer_page,
    render_landing_page,
    render_overview_page,
    render_pipeline_monitor_page,
    render_vendor_notification_page,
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
    NAV_BILL_UPLOAD: ":material/receipt_long:",
    NAV_CAMERA_SCAN: ":material/photo_camera:",
    NAV_CHAT: ":material/forum:",
    NAV_VENDOR_NOTIFY: ":material/drafts:",
}


def _render_sidebar(config: Optional[AppConfig], *, view_mode: str = "dashboard") -> str:
    """Render restrained branding, icon+text navigation, and bottom environment badge."""
    active_section = st.session_state.get(KEY_NAV, NAV_OVERVIEW)
    if active_section not in NAV_SECTIONS:
        active_section = NAV_OVERVIEW

    with st.sidebar:
        render_brand_header(APP_NAME, "REGULATORY INTELLIGENCE")

        if view_mode == "landing":
            st.button(
                "Explore BatchTrace",
                key="bt_sidebar_enter_dashboard",
                icon=":material/space_dashboard:",
                type="primary",
                use_container_width=True,
                on_click=enter_dashboard,
                args=(NAV_OVERVIEW,),
            )
        else:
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
            st.button(
                "Back to Landing Page",
                key="bt_nav_back_landing",
                icon=":material/home:",
                type="secondary",
                use_container_width=True,
                on_click=return_to_landing,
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
    pre_view_mode = st.session_state.get(KEY_VIEW_MODE)
    st.set_page_config(
        page_title=APP_NAME,
        layout="wide",
        initial_sidebar_state="expanded" if pre_view_mode == "dashboard" else "collapsed",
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

    view_mode = st.session_state.get(KEY_VIEW_MODE, "landing")
    if view_mode == "landing":
        st.markdown(
            "<style>"
            'section[data-testid="stSidebar"], '
            '[data-testid="stSidebarCollapsedControl"] { display: none !important; } '
            '.block-container, [data-testid="stMainBlockContainer"] { max-width: 1320px; }'
            "</style>",
            unsafe_allow_html=True,
        )
        if config is None:
            render_error_panel(
                "Configuration error",
                config_error or "Invalid application configuration. Check environment settings.",
            )
            render_disclaimer()
            return
        if config.mode is AppMode.DATABRICKS:
            try:
                validate_config(config)
            except ConfigurationError as exc:
                st.error(str(exc))
        render_landing_page(config)
        render_disclaimer()
        return

    active_section = _render_sidebar(config, view_mode=view_mode)

    if config is None:
        render_error_panel(
            "Configuration error",
            config_error or "Invalid application configuration. Check environment settings.",
        )
        render_disclaimer()
        return

    if config.mode is AppMode.DATABRICKS:
        try:
            validate_config(config)
        except ConfigurationError as exc:
            st.error(str(exc))

    services = services_override if services_override is not None else build_service_bundle(config)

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
    elif active_section == NAV_BILL_UPLOAD:
        render_bill_upload_page(config=config, services=services)
    elif active_section == NAV_CAMERA_SCAN:
        render_camera_scan_page(config=config, services=services)
    elif active_section == NAV_CHAT:
        render_chat_assistant_page(config=config, services=services)
    elif active_section == NAV_VENDOR_NOTIFY:
        render_vendor_notification_page(config=config, services=services)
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
