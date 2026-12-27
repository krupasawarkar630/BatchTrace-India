"""Minimal Streamlit entry point for BatchTrace India (Milestone 1)."""

from __future__ import annotations

from pathlib import Path
import sys

# Ensure repository root is importable when launched via `streamlit run app/main.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st

from backend.core.config import (
    APP_NAME,
    APP_TAGLINE,
    SCOPE_DISCLAIMER,
    AppMode,
    ConfigurationError,
    load_config,
    validate_config,
)
from backend.core.status import StatusState, get_service_status

_STATE_LABELS: dict[StatusState, str] = {
    StatusState.READY: "READY",
    StatusState.DEMO_ONLY: "DEMO ONLY",
    StatusState.NOT_CONFIGURED: "NOT CONFIGURED",
    StatusState.NOT_VERIFIED: "NOT VERIFIED",
    StatusState.UNKNOWN: "UNKNOWN",
}


def render_app() -> None:
    """Render the Milestone 1 BatchTrace India application shell."""
    st.set_page_config(
        page_title=APP_NAME,
        layout="centered",
    )

    st.title(APP_NAME)
    st.caption(APP_TAGLINE)
    st.warning(SCOPE_DISCLAIMER)

    try:
        config = load_config()
    except ConfigurationError as exc:
        st.error(f"Configuration error: {exc}")
        st.stop()
        return

    status = get_service_status(config)

    st.subheader("Current Mode")
    if status.mode is AppMode.DEMO:
        st.info(
            "Mode: **DEMO** — local mode with no Databricks connection. "
            "No real regulatory records are loaded yet."
        )
    else:
        st.warning(
            "Mode: **DATABRICKS** — integrated mode selected. "
            "This application will not silently fall back to synthetic DEMO data."
        )
        try:
            validate_config(config)
        except ConfigurationError as exc:
            st.error(str(exc))

    st.subheader("Service Status")
    for component in status.components:
        label = _STATE_LABELS[component.state]
        st.markdown(f"**{component.name}:** `{label}`  \n{component.detail}")

    st.divider()
    st.caption(
        "Current build (Milestone 2 — Local Development Environment): "
        "search, ingestion, batch extraction, analytics, and Databricks integration "
        "are not implemented yet."
    )


if __name__ == "__main__":
    render_app()
