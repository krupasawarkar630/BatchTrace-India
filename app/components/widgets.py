"""Reusable, presentation-only UI components for BatchTrace India."""

from __future__ import annotations

import html
from typing import Iterable, Optional, Sequence

import pandas as pd
import streamlit as st

from backend.core.config import AppMode
from backend.repositories.contracts import BatchSearchItem, DocumentSummary
from backend.repositories.exceptions import (
    ConnectionTimeoutError,
    MalformedQueryError,
    PermissionDeniedError,
    QueryTimeoutError,
    RepositoryConfigError,
    RepositoryError,
    TableNotFoundError,
    WarehouseUnavailableError,
)

UI_SCOPE_DISCLAIMER = (
    "BatchTrace India is a public regulatory-document discovery and evidence platform. "
    "Information may be incomplete or delayed. Absence from indexed records does not "
    "establish product safety, approval or regulatory status. Always consult the original "
    "source and relevant authorities."
)

_TONE_CLASSES: dict[str, str] = {
    "ok": "bt-badge-ok",
    "warn": "bt-badge-warn",
    "err": "bt-badge-err",
    "info": "bt-badge-info",
    "neutral": "",
}

_CARD_TONE_CLASSES: dict[str, str] = {
    "accent": "bt-card-accent",
    "ok": "bt-card-ok",
    "warn": "bt-card-warn",
    "err": "bt-card-err",
    "neutral": "",
}


def infer_status_tone(status: Optional[str]) -> str:
    """Map known BatchTrace status strings to restrained visual badge tones."""
    normalized = (status or "").strip().upper()
    if normalized in ("HEALTHY", "CONNECTED", "EXTRACTED", "ACCEPTED", "POPULATED", "COMPLETED", "VERIFIED", "VALID", "AVAILABLE", "READY"):
        return "ok"
    if normalized in ("DEMO", "DEMO_ONLY", "DEMO_SYNTHETIC", "AVAILABLE_SYNTHETIC", "PARTIAL", "OCR_PENDING", "PENDING", "EMPTY", "NOT_VERIFIED", "UNKNOWN", "PERMISSION_REQUIRED", "UNVERIFIED"):
        return "warn"
    if normalized in ("FAILED", "REJECTED", "QUARANTINED", "MISSING", "ERROR", "UNAVAILABLE", "PERMISSION_DENIED", "TIMEOUT", "NOT_CONFIGURED", "INVALID", "CORRUPTED"):
        return "err"
    if normalized in ("DATABRICKS",):
        return "info"
    return "neutral"


def status_badge_html(label: str, tone: Optional[str] = None) -> str:
    """Return escaped inline HTML for a compact monospace status badge."""
    resolved = tone or infer_status_tone(label)
    cls = _TONE_CLASSES.get(resolved, "")
    return f'<span class="bt-badge {cls}">{html.escape(label)}</span>'


def render_status_badge(label: str, tone: Optional[str] = None) -> None:
    st.markdown(status_badge_html(label, tone), unsafe_allow_html=True)


def render_disclaimer() -> None:
    """Render the non-dismissible scope disclaimer visible across every view."""
    st.markdown(
        '<div class="bt-disclaimer" role="note">'
        "<strong>Scope Notice</strong>"
        f"{html.escape(UI_SCOPE_DISCLAIMER)}"
        "</div>",
        unsafe_allow_html=True,
    )


def render_mode_banner(
    mode: AppMode,
    *,
    contains_synthetic: bool = False,
    detail: Optional[str] = None,
) -> None:
    """Render an explicit, honest DEMO / DATABRICKS runtime-mode banner."""
    if mode is AppMode.DEMO:
        msg = detail or (
            "Synthetic / illustrative data only. Records shown here are fictitious examples "
            "for local demonstration and are NOT real regulatory findings."
        )
        st.markdown(
            '<div class="bt-mode-banner bt-mode-demo">'
            f"{status_badge_html('DEMO MODE', 'warn')}"
            f"{status_badge_html('SYNTHETIC DATA', 'warn')}"
            f"<span>{html.escape(msg)}</span>"
            "</div>",
            unsafe_allow_html=True,
        )
    else:
        badge_extra = status_badge_html("CONTAINS SYNTHETIC", "warn") if contains_synthetic else ""
        msg = detail or (
            "Configured Databricks SQL repository mode. Live connectivity and data freshness "
            "are verified only when diagnostic or data queries succeed — no fallback to DEMO."
        )
        st.markdown(
            '<div class="bt-mode-banner bt-mode-dbx">'
            f"{status_badge_html('DATABRICKS MODE', 'info')}"
            f"{badge_extra}"
            f"<span>{html.escape(msg)}</span>"
            "</div>",
            unsafe_allow_html=True,
        )


def render_section_header(
    title: str,
    subtitle: Optional[str] = None,
    eyebrow: Optional[str] = None,
) -> None:
    """Render an editorial serif page header with hairline bottom divider."""
    eyebrow_html = f'<p class="bt-eyebrow">{html.escape(eyebrow)}</p>' if eyebrow else ""
    subtitle_html = f'<p class="bt-subtitle">{html.escape(subtitle)}</p>' if subtitle else ""
    st.markdown(
        f'<div class="bt-header">{eyebrow_html}'
        f'<h1 class="bt-title">{html.escape(title)}</h1>'
        f"{subtitle_html}</div>",
        unsafe_allow_html=True,
    )


def render_metric_card(
    label: str,
    value: str,
    caption: Optional[str] = None,
    tone: str = "accent",
) -> None:
    """Render a crisp, restrained KPI card."""
    card_cls = _CARD_TONE_CLASSES.get(tone, "")
    cap_html = f'<div class="bt-card-caption">{html.escape(caption)}</div>' if caption else ""
    st.markdown(
        f'<div class="bt-card {card_cls}">'
        f'<div class="bt-card-label">{html.escape(label)}</div>'
        f'<div class="bt-card-value">{html.escape(value)}</div>'
        f"{cap_html}"
        "</div>",
        unsafe_allow_html=True,
    )


def render_freshness_label(timestamp: Optional[str], *, is_synthetic: bool = False) -> None:
    """Render an honest data-freshness timestamp chip."""
    if timestamp and str(timestamp).strip():
        suffix = " (synthetic fixture)" if is_synthetic else ""
        text = f"Data freshness: {str(timestamp).strip()}{suffix}"
    else:
        text = "Data freshness: Unavailable"
    st.markdown(
        f'<span class="bt-freshness">{html.escape(text)}</span>',
        unsafe_allow_html=True,
    )


def render_empty_state(title: str, detail: str) -> None:
    """Render a calm, honest empty-result panel."""
    st.markdown(
        '<div class="bt-state-box">'
        f'<p class="bt-state-title">{html.escape(title)}</p>'
        f'<p class="bt-state-detail">{html.escape(detail)}</p>'
        "</div>",
        unsafe_allow_html=True,
    )


def render_unavailable_state(title: str, detail: str) -> None:
    """Render an explicit unavailable/not-yet-configured state."""
    st.markdown(
        '<div class="bt-state-box">'
        f'<p class="bt-state-title">{status_badge_html("UNAVAILABLE", "warn")} '
        f"{html.escape(title)}</p>"
        f'<p class="bt-state-detail">{html.escape(detail)}</p>'
        "</div>",
        unsafe_allow_html=True,
    )


def render_error_panel(title: str, safe_message: str) -> None:
    """Render a sanitized error notice without stack traces or credentials."""
    st.markdown(
        '<div class="bt-state-box bt-state-error" role="alert">'
        f'<p class="bt-state-title">{html.escape(title)}</p>'
        f'<p class="bt-state-detail">{html.escape(safe_message)}</p>'
        "</div>",
        unsafe_allow_html=True,
    )


def render_kv_panel(pairs: Sequence[tuple[str, Optional[str]]], *, title: Optional[str] = None, subtle: bool = False) -> None:
    """Render a responsive key-value metadata grid inside a clean bordered panel."""
    cls = "bt-panel-subtle" if subtle else "bt-panel"
    heading = (
        f'<div class="bt-card-label" style="margin-bottom:0.45rem;">{html.escape(title)}</div>'
        if title
        else ""
    )
    cells = []
    for k, v in pairs:
        display = html.escape(str(v)) if (v is not None and str(v).strip() != "") else '<span style="color:#68726C;">Unavailable</span>'
        cells.append(
            f'<div><div class="bt-kv-key">{html.escape(k)}</div>'
            f'<div class="bt-kv-val">{display}</div></div>'
        )
    st.markdown(
        f'<div class="{cls}">{heading}<div class="bt-kv-grid">{"".join(cells)}</div></div>',
        unsafe_allow_html=True,
    )


def render_provenance_strip(items: Iterable[tuple[str, str, Optional[str]]]) -> None:
    """Render a horizontal strip of `(label, value, tone)` provenance badges."""
    parts = [
        f'<span style="font-size:0.76rem;color:#4E5752;margin-right:0.2rem;">'
        f"{html.escape(lbl)}:</span>{status_badge_html(val, tone)}"
        for lbl, val, tone in items
    ]
    st.markdown(
        f'<div style="display:flex;flex-wrap:wrap;gap:0.45rem 0.65rem;align-items:center;margin:0.3rem 0 0.7rem 0;">'
        f'{" ".join(parts)}</div>',
        unsafe_allow_html=True,
    )


def safe_error_message(exc: Exception) -> str:
    """Convert backend exceptions into safe user-facing messages with zero secret leakage."""
    if isinstance(exc, RepositoryConfigError):
        return f"Configuration or filter error: {exc}"
    if isinstance(exc, PermissionDeniedError):
        return "Databricks authentication or access authorization failed for the requested resource."
    if isinstance(exc, MalformedQueryError):
        return "The repository rejected the query or filter parameters as malformed."
    if isinstance(exc, TableNotFoundError):
        return "A required Gold or Silver table/view was not found in the configured schema."
    if isinstance(exc, (ConnectionTimeoutError, QueryTimeoutError)):
        return "The data backend timed out while handling the request. Please try again."
    if isinstance(exc, WarehouseUnavailableError):
        return "The Databricks SQL Warehouse is currently unavailable or stopped."
    if isinstance(exc, RepositoryError):
        return "The data repository could not complete this request."
    return "An unexpected application error occurred. No internal details are exposed."


def documents_to_dataframe(items: Sequence[DocumentSummary]) -> pd.DataFrame:
    """Build a compact, readable DataFrame for Document Explorer."""
    rows = []
    for d in items:
        rows.append(
            {
                "Document ID": d.document_id,
                "Title": d.title or "Untitled",
                "Agency": d.agency or "Unavailable",
                "Category": d.category or "Unavailable",
                "Published": d.publication_date or "Unavailable",
                "Source": d.source_id,
                "Extraction": d.extraction_status,
                "Doc Status": d.document_status,
                "Pages": d.page_count,
                "Batches": d.batch_record_count,
                "Synthetic": "Yes" if d.is_synthetic else "No",
            }
        )
    return pd.DataFrame(rows)


def batches_to_dataframe(items: Sequence[BatchSearchItem]) -> pd.DataFrame:
    """Build a compact, readable DataFrame for Batch Search preserving distinct rows."""
    rows = []
    for b in items:
        rows.append(
            {
                "Record ID": b.batch_record_id,
                "Match": "Exact" if b.match_rank == 0 else ("Partial" if b.match_rank == 1 else "Filtered"),
                "Product": b.product_name,
                "Original Batch": b.batch_number_original,
                "Normalized": b.batch_number_normalized,
                "Manufacturer": b.manufacturer,
                "Mfg Date": b.manufacturing_date or "Unavailable",
                "Expiry": b.expiry_date or "Unavailable",
                "Reason": b.failure_reason or "Unavailable",
                "Reporting Lab": b.reporting_lab or "Unavailable",
                "Alert Month": b.alert_month or "Unavailable",
                "Source Doc": b.document_id,
                "Page": b.page_number,
                "Status": b.extraction_status,
            }
        )
    return pd.DataFrame(rows)
