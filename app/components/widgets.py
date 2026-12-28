"""Reusable, presentation-only UI components for BatchTrace India."""

from __future__ import annotations

import html
from typing import Iterable, Optional, Sequence

import altair as alt
import pandas as pd
import streamlit as st

from backend.core.config import AppMode
from backend.repositories.cache import (
    STATE_CACHED,
    STATE_CONNECTING,
    STATE_LIVE,
    STATE_UNAVAILABLE,
    CacheStatusSnapshot,
)
from backend.repositories.contracts import BatchSearchItem, DocumentSummary
from backend.services.suspicious_indicators import (
    LEVEL_HIGH_CONCERN,
    LEVEL_REVIEW_REQUIRED,
    SuspiciousIndicatorSummary,
)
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
    "accent": "bt-card-slate",
    "slate": "bt-card-slate",
    "lavender": "bt-card-lavender",
    "sage": "bt-card-sage",
    "peach": "bt-card-peach",
    "clay": "bt-card-peach",
    "amber": "bt-card-champagne",
    "champagne": "bt-card-champagne",
    "gold": "bt-card-champagne",
    "blue": "bt-card-mist",
    "mist": "bt-card-mist",
    "sand": "bt-card-sand",
    "ok": "bt-card-sage",
    "warn": "bt-card-peach",
    "err": "bt-card-error",
    "info": "bt-card-mist",
    "neutral": "bt-card-sand",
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


def connection_status_html(status: CacheStatusSnapshot) -> str:
    """Render HTML for Live, Connecting, Cached Data, or Unavailable connection state."""
    tone_map = {
        STATE_LIVE: "ok",
        STATE_CONNECTING: "info",
        STATE_CACHED: "warn",
        STATE_UNAVAILABLE: "err",
    }
    tone = tone_map.get(status.state, "info")
    badge = status_badge_html(status.state, tone)

    if status.state == STATE_LIVE:
        refresh = (
            f"Last successful refresh: {html.escape(status.last_refresh_at)}"
            if status.last_refresh_at
            else "Connected to Databricks SQL Warehouse."
        )
        return (
            '<div class="bt-mode-banner bt-mode-dbx">'
            f"{badge}<span>{refresh}</span>"
            "</div>"
        )
    if status.state == STATE_CONNECTING:
        return (
            '<div class="bt-mode-banner bt-mode-dbx">'
            f"{badge}<span>Connecting to Databricks SQL Warehouse (serverless warehouse may be starting)...</span>"
            "</div>"
        )
    if status.state == STATE_CACHED:
        refresh_str = html.escape(status.last_refresh_at or "Unknown")
        detail = html.escape(
            status.last_error_message
            or "Databricks SQL Warehouse is currently unavailable; showing last successfully retrieved read-only results."
        )
        return (
            '<div class="bt-mode-banner bt-mode-demo">'
            f"{badge}"
            f"<span><strong>Cached Data</strong> (Last successful refresh: {refresh_str}). "
            f"Databricks SQL Warehouse is temporarily unavailable: {detail}</span>"
            "</div>"
        )
    detail = html.escape(
        status.last_error_message
        or "Databricks SQL Warehouse is unavailable and no valid cached data is available."
    )
    return (
        '<div class="bt-mode-banner bt-mode-demo">'
        f"{badge}<span>{detail}</span>"
        "</div>"
    )


def render_connection_status_banner(status: CacheStatusSnapshot) -> None:
    """Render the connection state banner (Live, Connecting, Cached Data, Unavailable)."""
    st.markdown(connection_status_html(status), unsafe_allow_html=True)


def render_indicator_summary(
    summary: SuspiciousIndicatorSummary,
    *,
    title: str = "Verification Indicators",
) -> None:
    """Render a transparent, non-verdict suspicious-indicator summary panel."""
    tone = (
        "err"
        if summary.highest_level == LEVEL_HIGH_CONCERN
        else ("warn" if summary.highest_level == LEVEL_REVIEW_REQUIRED else "info")
    )
    badge = status_badge_html(summary.highest_level, tone)
    counts = (
        f"High Concern: {summary.high_concern_count} | "
        f"Review Required: {summary.review_required_count} | "
        f"Info: {summary.info_count}"
    )
    with st.container(border=True):
        st.markdown(
            f"<strong>{html.escape(title)}</strong> &nbsp; {badge} "
            f"<span style='font-size:0.84rem;color:#5A606D;'> &nbsp; {html.escape(summary.summary_label)} ({counts})</span>",
            unsafe_allow_html=True,
        )
        if summary.indicators:
            for ind in summary.indicators:
                ind_tone = (
                    "err"
                    if ind.level == LEVEL_HIGH_CONCERN
                    else ("warn" if ind.level == LEVEL_REVIEW_REQUIRED else "info")
                )
                ind_badge = status_badge_html(ind.level, ind_tone)
                compared = ", ".join(
                    f"{k}: {v}" for k, v in ind.compared_values.items() if v is not None
                )
                comp_html = f" | Compared: {html.escape(compared)}" if compared else ""
                st.markdown(
                    f"- {ind_badge} **{html.escape(ind.title)}** (`{html.escape(ind.indicator_type)}`): "
                    f"{html.escape(ind.reason)} *(Source: {html.escape(ind.evidence_source)}{comp_html})* — "
                    f"**Next step:** {html.escape(ind.recommended_next_action)}",
                    unsafe_allow_html=True,
                )
        st.caption(summary.safety_disclaimer)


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


def metric_card_html(
    label: str,
    value: str,
    caption: Optional[str] = None,
    tone: str = "accent",
) -> str:
    """Return escaped HTML for one Soft Neo-Brutalist KPI card."""
    card_cls = _CARD_TONE_CLASSES.get(tone, "")
    cap_html = f'<div class="bt-card-caption">{html.escape(caption)}</div>' if caption else ""
    return (
        f'<div class="bt-card {card_cls}">'
        f'<div><div class="bt-card-label">{html.escape(label)}</div>'
        f'<div class="bt-card-value">{html.escape(value)}</div></div>'
        f"{cap_html}"
        "</div>"
    )


def render_metric_card(
    label: str,
    value: str,
    caption: Optional[str] = None,
    tone: str = "accent",
) -> None:
    """Render a single Soft Neo-Brutalist KPI card."""
    st.markdown(metric_card_html(label, value, caption, tone), unsafe_allow_html=True)


def render_metric_row(cards: Sequence[tuple[str, str, Optional[str], str]]) -> None:
    """Render an equal-height responsive CSS grid of `(label, value, caption, tone)` cards."""
    inner = "".join(metric_card_html(lbl, val, cap, tone) for lbl, val, cap, tone in cards)
    st.markdown(f'<div class="bt-kpi-grid">{inner}</div>', unsafe_allow_html=True)


def render_editorial_hero(
    kicker: str,
    body: str,
    *,
    heading: Optional[str] = None,
    tagline: Optional[str] = None,
) -> None:
    """Render the V3.3 soft muted blue/lavender editorial hero with geometric document art."""
    heading_html = (
        f'<h2 class="bt-hero-heading">{html.escape(heading)}</h2>'
        if heading
        else ""
    )
    tagline_html = (
        f'<p class="bt-hero-tagline">{html.escape(tagline)}</p>'
        if tagline
        else ""
    )
    hero_art = (
        '<svg class="bt-hero-art" viewBox="0 0 116 92" fill="none" '
        'xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
        '<circle cx="76" cy="48" r="36" fill="#A8B8CC" opacity="0.45"/>'
        '<circle cx="42" cy="64" r="22" fill="#D9B5A5" opacity="0.4"/>'
        '<rect x="26" y="14" width="44" height="56" rx="4" fill="#E8E5DC" '
        'stroke="#343943" stroke-width="1.6" transform="rotate(-6 26 14)"/>'
        '<rect x="42" y="12" width="46" height="58" rx="4" fill="#FFFFFF" '
        'stroke="#343943" stroke-width="1.8"/>'
        '<line x1="51" y1="26" x2="78" y2="26" stroke="#657D9B" stroke-width="2.2" stroke-linecap="round"/>'
        '<line x1="51" y1="35" x2="76" y2="35" stroke="#A8B8CC" stroke-width="2" stroke-linecap="round"/>'
        '<line x1="51" y1="44" x2="70" y2="44" stroke="#D5D5E8" stroke-width="2" stroke-linecap="round"/>'
        '<circle cx="84" cy="58" r="14" fill="#F8F7F3" stroke="#343943" stroke-width="2.2"/>'
        '<circle cx="84" cy="58" r="8" fill="#D5D5E8" opacity="0.65"/>'
        '<line x1="94" y1="68" x2="104" y2="78" stroke="#343943" stroke-width="3" stroke-linecap="round"/>'
        "</svg>"
    )
    st.markdown(
        '<div class="bt-hero">'
        '<div class="bt-hero-content">'
        f'<span class="bt-hero-kicker">{html.escape(kicker)}</span>'
        f"{heading_html}"
        f"{tagline_html}"
        f'<p class="bt-hero-body">{html.escape(body)}</p>'
        "</div>"
        f"{hero_art}"
        "</div>",
        unsafe_allow_html=True,
    )


def render_stage_pipeline(stages: Sequence[tuple[str, str, str]]) -> None:
    """Render a horizontal 4-stage pipeline flow `(stage_num, title, summary)`."""
    cards = "".join(
        '<div class="bt-stage-card">'
        f'<div class="bt-stage-num">{html.escape(num)}</div>'
        f'<div class="bt-stage-title">{html.escape(title)}</div>'
        f'<div class="bt-stage-meta">{html.escape(meta)}</div>'
        "</div>"
        for num, title, meta in stages
    )
    st.markdown(f'<div class="bt-stage-grid">{cards}</div>', unsafe_allow_html=True)


def render_document_card(doc: DocumentSummary) -> None:
    """Render a V3.1 editorial document library card using `.bt-doc-card`."""
    title = html.escape(doc.title or "Untitled Document")
    doc_id = html.escape(doc.document_id)
    agency = html.escape(doc.agency or "Unavailable")
    category = html.escape(doc.category or "Unavailable")
    pub_date = html.escape(doc.publication_date or "Unavailable")
    source_id = html.escape(doc.source_id or "Unavailable")
    src_doc_id = html.escape(doc.source_document_id or "Unavailable")

    badges = [
        status_badge_html(doc.extraction_status),
        status_badge_html(doc.document_status),
    ]
    if doc.is_synthetic:
        badges.append(status_badge_html("SYNTHETIC", "warn"))

    snippet_html = ""
    if doc.text_snippet:
        page_lbl = doc.snippet_source_page if doc.snippet_source_page is not None else "N/A"
        snippet_html = (
            f'<div class="bt-doc-snippet">'
            f'<span class="bt-kv-key">Snippet (p. {html.escape(str(page_lbl))}): </span>'
            f'{html.escape(doc.text_snippet)}'
            "</div>"
        )

    st.markdown(
        '<div class="bt-doc-card">'
        '<div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:0.4rem 0.75rem;">'
        f'<p class="bt-doc-title">{title}</p>'
        f'<div style="display:flex;flex-wrap:wrap;gap:0.3rem;">{"".join(badges)}</div>'
        "</div>"
        '<div class="bt-doc-meta">'
        f'<span class="bt-mono">{doc_id}</span> · <strong>{agency}</strong> · {category} · '
        f'Published: <strong>{pub_date}</strong>'
        "</div>"
        '<div class="bt-doc-meta" style="margin-bottom:0;">'
        f'Source: <span class="bt-mono">{source_id}</span> (Src Doc: <span class="bt-mono">{src_doc_id}</span>) · '
        f'Pages: <strong>{doc.page_count}</strong> · Batches: <strong>{doc.batch_record_count}</strong>'
        "</div>"
        f"{snippet_html}"
        "</div>",
        unsafe_allow_html=True,
    )


def render_batch_card(batch: BatchSearchItem) -> None:
    """Render a V3.1 precision batch result card separating exact and partial matches."""
    if batch.match_rank == 0:
        match_tag, match_tone, card_variant = "EXACT", "ok", "bt-batch-card-exact"
    elif batch.match_rank == 1:
        match_tag, match_tone, card_variant = "PARTIAL", "info", "bt-batch-card-partial"
    else:
        match_tag, match_tone, card_variant = "FILTERED", "neutral", "bt-batch-card-filtered"

    badges = [
        status_badge_html(match_tag, match_tone),
        status_badge_html(batch.extraction_status),
    ]
    if batch.is_synthetic:
        badges.append(status_badge_html("SYNTHETIC", "warn"))

    cells = [
        ("Manufacturer", batch.manufacturer),
        ("Original Batch", batch.batch_number_original),
        ("Normalized Batch", batch.batch_number_normalized),
        ("Source Document", f"{batch.document_id} (Page {batch.page_number})"),
        ("Mfg / Expiry", f"{batch.manufacturing_date or 'Unavailable'} / {batch.expiry_date or 'Unavailable'}"),
        ("Reporting Lab", batch.reporting_lab or "Unavailable"),
        ("Alert Month", batch.alert_month or "Unavailable"),
        ("Failure Reason", batch.failure_reason or "Unavailable"),
    ]
    grid_html = "".join(
        f'<div><div class="bt-kv-key">{html.escape(k)}</div>'
        f'<div class="bt-kv-val">{html.escape(str(v))}</div></div>'
        for k, v in cells
    )

    st.markdown(
        f'<div class="bt-batch-card {card_variant}">'
        '<div class="bt-batch-header">'
        '<div>'
        f'<span class="bt-batch-num">{html.escape(batch.batch_number_original)}</span>'
        f' &mdash; <span class="bt-batch-product">{html.escape(batch.product_name)}</span>'
        f' <span class="bt-mono" style="color:#6B625F;">({html.escape(batch.batch_record_id)})</span>'
        "</div>"
        f'<div style="display:flex;flex-wrap:wrap;gap:0.3rem;">{"".join(badges)}</div>'
        "</div>"
        f'<div class="bt-batch-grid">{grid_html}</div>'
        "</div>",
        unsafe_allow_html=True,
    )


def render_compact_health_strip(dimensions: Sequence[tuple[str, str, str]]) -> None:
    """Render a compact horizontal health strip `(name, status, detail)` for Overview."""
    pills = "".join(
        '<div class="bt-health-pill">'
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;margin-bottom:0.25rem;">'
        f'<span class="bt-kv-key" style="margin:0;">{html.escape(name)}</span>'
        f'{status_badge_html(status)}'
        "</div>"
        f'<div style="font-size:0.78rem;color:#6B625F;line-height:1.35;">{html.escape(detail)}</div>'
        "</div>"
        for name, status, detail in dimensions
    )
    st.markdown(f'<div class="bt-health-strip">{pills}</div>', unsafe_allow_html=True)


_V3_STUDIO_PALETTE: list[str] = [
    "#657D9B",  # Slate Blue
    "#9E9EC4",  # Soft Lavender
    "#A9B7A1",  # Soft Sage
    "#D9B5A5",  # Dusty Peach
    "#C5A16B",  # Muted Champagne
    "#A8B8CC",  # Mist Blue
]


def altair_bar_chart(
    df: pd.DataFrame,
    *,
    category_col: str,
    value_col: str = "Count",
    color: str = "#657D9B",
    horizontal: bool = False,
    height: int = 230,
) -> alt.Chart:
    """Build a restrained Data Studio Altair bar chart with crisp typography."""
    if horizontal:
        enc = {
            "y": alt.Y(f"{category_col}:N", sort="-x", title=None),
            "x": alt.X(f"{value_col}:Q", title=value_col),
        }
    else:
        enc = {
            "x": alt.X(f"{category_col}:N", sort=None, title=None),
            "y": alt.Y(f"{value_col}:Q", title=value_col),
        }

    return (
        alt.Chart(df)
        .mark_bar(color=color, cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
        .encode(
            **enc,
            tooltip=[category_col, value_col],
        )
        .properties(height=height)
        .configure_view(strokeWidth=0, fill="transparent")
        .configure_axis(
            labelColor="#343943",
            titleColor="#5A606D",
            gridColor="#E8E5DC",
            domainColor="#D8D4C9",
            labelFontSize=11,
        )
    )


def altair_multi_tone_bar_chart(
    df: pd.DataFrame,
    *,
    category_col: str,
    value_col: str = "Count",
    title: Optional[str] = None,
    horizontal: bool = False,
    height: int = 240,
) -> alt.Chart:
    """Build a multi-tone V3.3 Data Studio Altair bar chart using Slate Blue, Lavender, Sage, Peach & Champagne."""
    if horizontal:
        enc = {
            "y": alt.Y(f"{category_col}:N", sort="-x", title=None),
            "x": alt.X(f"{value_col}:Q", title=value_col),
        }
    else:
        enc = {
            "x": alt.X(f"{category_col}:N", sort=None, title=None),
            "y": alt.Y(f"{value_col}:Q", title=value_col),
        }

    chart = (
        alt.Chart(df)
        .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
        .encode(
            **enc,
            color=alt.Color(
                f"{category_col}:N",
                scale=alt.Scale(range=_V3_STUDIO_PALETTE),
                legend=None,
            ),
            tooltip=[category_col, value_col],
        )
        .properties(height=height)
    )
    if title:
        chart = chart.properties(title=alt.TitleParams(text=title, anchor="start", fontSize=12, color="#343943"))

    return (
        chart.configure_view(strokeWidth=0, fill="transparent")
        .configure_axis(
            labelColor="#343943",
            titleColor="#5A606D",
            gridColor="#E8E5DC",
            domainColor="#D8D4C9",
            labelFontSize=11,
        )
    )


def render_brand_header(app_name: str, subtitle: str = "DISCOVER. TRACE. VERIFY.") -> None:
    """Render the custom animated geometric shield+document SVG brand header."""
    logo_svg = (
        '<svg class="bt-brand-logo" viewBox="0 0 36 36" fill="none" '
        'xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
        '<rect x="3" y="3" width="30" height="30" rx="5" fill="#E9EFF6" '
        'stroke="#343943" stroke-width="1.6"/>'
        '<path d="M11 9.5H21.5L25 13V26.5H11V9.5Z" fill="#FFFFFF" '
        'stroke="#343943" stroke-width="1.4" stroke-linejoin="round"/>'
        '<path d="M21 9.5V13.5H25" stroke="#343943" stroke-width="1.3" stroke-linejoin="round"/>'
        '<line x1="14" y1="16.5" x2="22" y2="16.5" stroke="#657D9B" stroke-width="1.4" stroke-linecap="round"/>'
        '<line x1="14" y1="20" x2="20" y2="20" stroke="#A8B8CC" stroke-width="1.4" stroke-linecap="round"/>'
        '<line class="bt-svg-scan" x1="12" y1="12" x2="24" y2="12" '
        'stroke="#C5A16B" stroke-width="1.6" stroke-linecap="round"/>'
        '<circle class="bt-svg-pulse" cx="24.5" cy="24.5" r="3" fill="#A9B7A1" '
        'stroke="#343943" stroke-width="1.2"/>'
        "</svg>"
    )
    st.markdown(
        '<div class="bt-brand">'
        f"{logo_svg}"
        '<div class="bt-brand-text">'
        f'<p class="bt-brand-title">{html.escape(app_name)}</p>'
        f'<p class="bt-brand-kicker">{html.escape(subtitle)}</p>'
        "</div>"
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
        display = html.escape(str(v)) if (v is not None and str(v).strip() != "") else '<span style="color:#6B625F;">Unavailable</span>'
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
        f'<span style="font-size:0.76rem;color:#6B625F;margin-right:0.2rem;">'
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
