"""Six main Streamlit navigation views for BatchTrace India."""

from app.views.analytics_page import render_analytics_page
from app.views.batch_search import render_batch_search_page
from app.views.document_details import render_document_details_page
from app.views.document_explorer import render_document_explorer_page
from app.views.overview import render_overview_page
from app.views.pipeline_monitor import render_pipeline_monitor_page

__all__ = [
    "render_analytics_page",
    "render_batch_search_page",
    "render_document_details_page",
    "render_document_explorer_page",
    "render_overview_page",
    "render_pipeline_monitor_page",
]
