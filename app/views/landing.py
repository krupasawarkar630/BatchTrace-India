"""Enterprise SaaS Public Landing Page for BatchTrace India."""

from __future__ import annotations

import streamlit as st

from app.components import (
    render_mode_banner,
    render_stage_pipeline,
    status_badge_html,
)
from app.state import (
    NAV_CAMERA_SCAN,
    NAV_OVERVIEW,
    enter_dashboard,
)
from backend.core.config import AppConfig, AppMode


def render_landing_page(config: AppConfig) -> None:
    """Render the professional Enterprise SaaS public landing page."""
    # 1. Professional Header
    hdr_left, hdr_right = st.columns([4.0, 1.2], vertical_alignment="center")
    with hdr_left:
        st.markdown(
            '<div class="bt-lp-topbar">'
            '<div><span class="bt-lp-brand">BatchTrace India</span>'
            '<span class="bt-lp-brand-sub">Healthcare Data Intelligence</span></div>'
            '<div class="bt-lp-links">'
            '<a href="#lp-overview">Overview</a>'
            '<a href="#lp-workflow">How It Works</a>'
            '<a href="#lp-capabilities">Capabilities</a>'
            '<a href="#lp-preview">Dashboard Preview</a>'
            '<a href="#lp-trust">Trust &amp; Governance</a>'
            "</div>"
            "</div>",
            unsafe_allow_html=True,
        )
    with hdr_right:
        st.button(
            "Open Dashboard",
            key="bt_lp_header_open",
            type="primary",
            width="stretch",
            on_click=enter_dashboard,
            args=(NAV_OVERVIEW,),
        )

    # 2. Premium Split Hero + Realistic Verification Workspace Preview
    hero_left, hero_right = st.columns([1.25, 1.0], gap="large", vertical_alignment="center")
    with hero_left:
        st.markdown(
            '<div class="bt-lp-hero-panel">'
            '<div class="bt-lp-eyebrow">Medicine Batch Traceability &amp; Regulatory Intelligence</div>'
            '<h1 class="bt-lp-h1">Every Medicine Has a Story. Verify Its Batch Before You Trust It.</h1>'
            '<p class="bt-lp-lead">'
            "BatchTrace India connects public regulatory drug-alert records, in-memory pharmacy bill and label "
            "extraction, and evidence-grounded discrepancy detection in a single auditable workspace."
            "</p>"
            "</div>",
            unsafe_allow_html=True,
        )
        c1, c2, _sp = st.columns([1.2, 1.2, 0.8], gap="small")
        with c1:
            st.button(
                "Explore Dashboard",
                key="bt_landing_explore_cta",
                type="primary",
                width="stretch",
                on_click=enter_dashboard,
                args=(NAV_OVERVIEW,),
            )
        with c2:
            st.button(
                "Scan Medicine",
                key="bt_landing_scan_cta",
                width="stretch",
                on_click=enter_dashboard,
                args=(NAV_CAMERA_SCAN,),
            )

    with hero_right:
        st.markdown(
            '<div class="bt-lp-visual-stage">'
            '<div class="bt-lp-pharma-card">'
            '<div>'
            '<div style="font-size:0.7rem;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:#5A606D;margin-bottom:0.35rem;">'
            'Pharmaceutical Strip &amp; Packaging</div>'
            '<div class="bt-blister-pack" aria-hidden="true">'
            '<div class="bt-blister-cell"><div class="bt-capsule"></div></div>'
            '<div class="bt-blister-cell"><div class="bt-capsule bt-capsule--sage"></div></div>'
            '<div class="bt-blister-cell"><div class="bt-capsule"></div></div>'
            '<div class="bt-blister-cell"><div class="bt-capsule bt-capsule--sage"></div></div>'
            '<div class="bt-blister-cell"><div class="bt-capsule bt-capsule--sage"></div></div>'
            '<div class="bt-blister-cell"><div class="bt-capsule"></div></div>'
            '<div class="bt-blister-cell"><div class="bt-capsule bt-capsule--sage"></div></div>'
            '<div class="bt-blister-cell"><div class="bt-capsule"></div></div>'
            '</div>'
            '</div>'
            '<div class="bt-barcode-box">'
            '<div style="font-size:0.68rem;font-weight:650;color:#1B2A4A;margin-bottom:0.3rem;">Batch Identification Scan</div>'
            '<div class="bt-barcode-bars" aria-hidden="true"></div>'
            '<div class="bt-scan-line" aria-hidden="true"></div>'
            '<div style="font-family:var(--bt-mono);font-size:0.68rem;color:#5A606D;margin-top:0.28rem;">BATCH: SYN-402 · EXP: 12/2027</div>'
            '</div>'
            '</div>'
            '<div class="bt-lp-mock">'
            '<div class="bt-lp-mock-head">'
            "<span>Verification Workspace Preview</span>"
            f'<span class="bt-lp-status-live">{status_badge_html("Illustrative Format", "info")}</span>'
            "</div>"
            '<div class="bt-lp-mock-row" style="font-weight:650;color:#5A606D;font-size:0.72rem;">'
            "<span>MEDICINE / BATCH</span><span>STATUS</span><span>PROVENANCE</span>"
            "</div>"
            '<div class="bt-lp-mock-row">'
            "<span><strong>Paracetamol 500mg</strong><br><code>SYN-402</code></span>"
            f"<span>{status_badge_html('MATCH_FOUND', 'ok')}</span>"
            "<span>Doc Index · Page 1</span>"
            "</div>"
            '<div class="bt-lp-mock-row">'
            "<span><strong>Amoxicillin 250mg</strong><br><code>LOT-88A</code></span>"
            f"<span>{status_badge_html('REVIEW_REQUIRED', 'warn')}</span>"
            "<span>Name Discrepancy</span>"
            "</div>"
            '<div class="bt-lp-mock-row">'
            "<span><strong>Cefixime 200mg</strong><br><code>CF-123</code></span>"
            f"<span>{status_badge_html('NO_INDEXED_MATCH', 'info')}</span>"
            "<span>0 Indexed Matches</span>"
            "</div>"
            "</div>"
            "</div>",
            unsafe_allow_html=True,
        )

    # 3. Product Overview
    st.markdown(
        '<div id="lp-overview" class="bt-lp-section-title">Product Overview</div>'
        '<p class="bt-lp-section-sub">Four integrated pillars connecting raw regulatory notices to verifiable batch decisions.</p>',
        unsafe_allow_html=True,
    )
    o1, o2, o3, o4 = st.columns(4, gap="medium")
    pillars = [
        ("01", "Medicine Batch Verification", "Normalize and cross-check confirmed batch numbers against indexed regulatory alert records without silent guessing."),
        ("02", "Document Intelligence", "Index multi-page regulatory PDFs with exact 1-based page provenance and extract uploaded bills/labels in memory."),
        ("03", "Discrepancy Detection", "Surface explainable INFO, REVIEW_REQUIRED, and HIGH_CONCERN indicators with compared values and next steps."),
        ("04", "Data Analytics", "Track agency coverage, category distributions, extraction health, and warehouse freshness transparently."),
    ]
    for col, (num, title, body) in zip((o1, o2, o3, o4), pillars):
        with col:
            st.markdown(
                f'<div class="bt-lp-card">'
                f'<div class="bt-lp-card-num">{num}</div>'
                f'<div class="bt-lp-card-title">{title}</div>'
                f'<p class="bt-lp-card-body">{body}</p>'
                "</div>",
                unsafe_allow_html=True,
            )

    # 4. How It Works
    st.markdown(
        '<div id="lp-workflow" class="bt-lp-section-title">How It Works</div>'
        '<p class="bt-lp-section-sub">A human-in-the-loop verification pipeline with explicit confirmation before every lookup.</p>',
        unsafe_allow_html=True,
    )
    render_stage_pipeline(
        [
            ("Step 01", "Upload / Scan", "Capture a medicine strip/box or upload a PDF, JPG, or PNG bill (up to 10 MiB)."),
            ("Step 02", "Extract", "Local RapidOCR and rule-based parsing extract medicine, batch, manufacturer, and dates in memory."),
            ("Step 03", "Verify", "Review and edit extracted rows, confirm explicitly, and query indexed Gold batch records."),
            ("Step 04", "Review Evidence", "Inspect matched documents, 1-based page text, discrepancy alerts, and next actions."),
        ]
    )

    # 5. Platform Capabilities
    st.markdown(
        '<div id="lp-capabilities" class="bt-lp-section-title">Platform Capabilities</div>'
        '<p class="bt-lp-section-sub">Production-conscious modules available inside the BatchTrace workspace today.</p>',
        unsafe_allow_html=True,
    )
    cap1, cap2 = st.columns(2, gap="medium")
    with cap1:
        st.markdown(
            '<div class="bt-lp-card">'
            f'{status_badge_html("Available", "ok")}'
            '<div class="bt-lp-card-title" style="margin-top:0.45rem;">In-Memory Bill Upload &amp; Camera Scanner</div>'
            '<p class="bt-lp-card-body">Signature-validated PDF/JPG/PNG uploads and live camera capture processed locally with RapidOCR. No raw bill or image bytes are ever written to disk or Databricks.</p>'
            "</div>",
            unsafe_allow_html=True,
        )
    with cap2:
        st.markdown(
            '<div class="bt-lp-card">'
            f'{status_badge_html("Available", "ok")}'
            '<div class="bt-lp-card-title" style="margin-top:0.45rem;">Batch Search, Page Evidence &amp; Ask BatchTrace</div>'
            '<p class="bt-lp-card-body">Exact-first batch search, deduplicated bulk verification (up to 50 entries), 1-based page evidence reader, evidence-grounded Ask BatchTrace assistant, CSV export, and discrepancy indicators.</p>'
            "</div>",
            unsafe_allow_html=True,
        )

    # 6. Dashboard Preview
    st.markdown(
        '<div id="lp-preview" class="bt-lp-section-title">Dashboard Preview</div>'
        '<p class="bt-lp-section-sub">Inside the BatchTrace workspace: 8 integrated views backed by Databricks Gold views or local DEMO fixtures.</p>',
        unsafe_allow_html=True,
    )
    p1, p2, p3, p4 = st.columns(4, gap="medium")
    preview_items = [
        ("8", "Workspace Views", "Overview, Explorer, Batch Search, Evidence, Analytics, Monitor, Bill Upload, Camera Scan"),
        ("10 MiB", "In-Memory Upload Cap", "Strict signature, PDF active-content, and decompression-bomb validation"),
        ("50", "Bulk Batch Cap", "Deduplicated normalized batch queries with explicit confirmation gate"),
        ("DEMO / DBX", "Strict Mode Isolation", "Honest connection states (Live, Cached Data, Unavailable) with zero silent fallback"),
    ]
    for col, (val, lbl, sub) in zip((p1, p2, p3, p4), preview_items):
        with col:
            st.markdown(
                f'<div class="bt-lp-card">'
                f'<div class="bt-lp-card-title" style="font-size:1.25rem;margin-bottom:0.15rem;">{val}</div>'
                f'<div class="bt-lp-card-title" style="font-size:0.86rem;">{lbl}</div>'
                f'<p class="bt-lp-card-body">{sub}</p>'
                "</div>",
                unsafe_allow_html=True,
            )

    # 7. Trust and Transparency
    st.markdown(
        '<div id="lp-trust" class="bt-lp-section-title">Trust &amp; Transparency</div>',
        unsafe_allow_html=True,
    )
    demo_li = (
        "<li><strong>Synthetic DEMO data:</strong> When running in DEMO mode, displayed records are synthetic/illustrative fixtures, not real regulatory findings.</li>"
        if config.mode is AppMode.DEMO
        else ""
    )
    st.markdown(
        '<div class="bt-trust-box">'
        '<ul class="bt-trust-list">'
        "<li><strong>Indexed data limitations:</strong> Results reflect only the regulatory notices currently indexed in BatchTrace India and may be incomplete.</li>"
        "<li><strong>Evidence-based results:</strong> Every match links to its source document ID and 1-based page reference; missing fields remain explicitly unavailable.</li>"
        "<li><strong>No counterfeit verdict:</strong> A discrepancy or batch match is not proof of counterfeit medicine, and no indexed match is not proof of authenticity or safety.</li>"
        f"{demo_li}"
        "</ul>"
        "</div>",
        unsafe_allow_html=True,
    )

    # 8. Final CTA
    st.markdown(
        '<div class="bt-lp-closing">'
        "<h3>Make Every Batch Decision Evidence-Based.</h3>"
        "<p>Open the BatchTrace India workspace to search indexed regulatory notices, scan medicine labels, or verify pharmacy bills.</p>"
        "</div>",
        unsafe_allow_html=True,
    )
    fc1, _fc_sp = st.columns([1.4, 3.6])
    with fc1:
        st.button(
            "Enter BatchTrace Dashboard",
            key="bt_lp_final_cta",
            type="primary",
            width="stretch",
            on_click=enter_dashboard,
            args=(NAV_OVERVIEW,),
        )

    st.markdown('<div class="bt-section-gap"></div>', unsafe_allow_html=True)
    render_mode_banner(config.mode)
