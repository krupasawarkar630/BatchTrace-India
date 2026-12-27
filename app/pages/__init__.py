"""Compatibility package for BatchTrace India views.

Page renderers live in `app/views/` (a non-reserved directory) so Streamlit
does not auto-generate duplicate multipage sidebar navigation entries.
"""

from app.views import (
    render_analytics_page,
    render_batch_search_page,
    render_document_details_page,
    render_document_explorer_page,
    render_overview_page,
    render_pipeline_monitor_page,
)

__all__ = [
    "render_analytics_page",
    "render_batch_search_page",
    "render_document_details_page",
    "render_document_explorer_page",
    "render_overview_page",
    "render_pipeline_monitor_page",
]
