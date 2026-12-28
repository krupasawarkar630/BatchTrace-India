"""Soft Editorial + Restrained Neo-Brutalist Design System V3.3.

Approved Colour Palette:
- Slate Blue:      #657D9B (primary brand accent, active nav, primary CTAs)
- Mist Blue:       #A8B8CC (soft blue highlights & secondary series)
- Soft Lavender:   #D5D5E8 (hero tint, subtle pastel accents, secondary series)
- Warm Sand:       #E8E5DC (subtle dividers, secondary surfaces, warm borders)
- Cloud White:     #F8F7F3 (light sidebar & outer page canvas)
- Graphite:        #343943 (primary typography, selective 2px outlines, subtle shadows)
- Soft Sage:       #A9B7A1 (healthy/verified/success accents)
- Dusty Peach:     #D9B5A5 (warning/quarantine/soft peach accents)
- Muted Champagne: #C5A16B (editorial details, pending/batch accents)
- White:           #FFFFFF (cards, forms, evidence & reading surfaces)
"""

from __future__ import annotations

import streamlit as st

TOKENS: dict[str, str] = {
    "slate_blue": "#657D9B",
    "slate_blue_dark": "#516885",
    "mist_blue": "#A8B8CC",
    "soft_lavender": "#D5D5E8",
    "warm_sand": "#E8E5DC",
    "cloud_white": "#F8F7F3",
    "graphite": "#343943",
    "text_secondary": "#5A606D",
    "border": "#D8D4C9",
    "soft_sage": "#A9B7A1",
    "dusty_peach": "#D9B5A5",
    "muted_champagne": "#C5A16B",
    "white": "#FFFFFF",
    "blue_tint": "#E9EFF6",
    "lavender_tint": "#ECECF6",
    "sage_tint": "#E8EFE5",
    "peach_tint": "#F7ECE7",
    "champagne_tint": "#F7F1E6",
    "error": "#A64B4B",
    "error_tint": "#F8EAEA",
    "radius": "6px",
}


def build_css() -> str:
    """Return the consolidated V3.3 Soft Editorial + Restrained Neo-Brutalist stylesheet."""
    t = TOKENS
    return f"""
<style>
  :root {{
    --bt-slate: {t["slate_blue"]};
    --bt-slate-dark: {t["slate_blue_dark"]};
    --bt-mist: {t["mist_blue"]};
    --bt-lavender: {t["soft_lavender"]};
    --bt-sand: {t["warm_sand"]};
    --bt-cloud: {t["cloud_white"]};
    --bt-graphite: {t["graphite"]};
    --bt-ink-2: {t["text_secondary"]};
    --bt-border: {t["border"]};
    --bt-sage: {t["soft_sage"]};
    --bt-peach: {t["dusty_peach"]};
    --bt-champagne: {t["muted_champagne"]};
    --bt-white: {t["white"]};
    --bt-blue-tint: {t["blue_tint"]};
    --bt-lavender-tint: {t["lavender_tint"]};
    --bt-sage-tint: {t["sage_tint"]};
    --bt-peach-tint: {t["peach_tint"]};
    --bt-champagne-tint: {t["champagne_tint"]};
    --bt-error: {t["error"]};
    --bt-error-tint: {t["error_tint"]};
    --bt-radius: {t["radius"]};
    --bt-shadow-sm: 2px 2px 0px rgba(52, 57, 67, 0.14);
    --bt-shadow-md: 3px 3px 0px rgba(52, 57, 67, 0.16);
    --bt-serif: Georgia, "Times New Roman", Cambria, serif;
    --bt-sans: "Segoe UI", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
    --bt-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  }}

  html, body, [class*="css"] {{
    font-family: var(--bt-sans);
    color: var(--bt-graphite);
  }}

  .stApp,
  [data-testid="stAppViewContainer"] {{
    background-color: var(--bt-cloud);
  }}

  [data-testid="stHeader"] {{
    background-color: var(--bt-cloud);
    border-bottom: 1px solid var(--bt-sand);
  }}

  .block-container,
  [data-testid="stMainBlockContainer"] {{
    max-width: 1240px;
    padding: 2.6rem 2rem 2.75rem 2rem;
  }}

  /* =====================================================================
     SIDEBAR — Light Cloud White rail (#F8F7F3) with Slate Blue active nav
     ===================================================================== */
  section[data-testid="stSidebar"] {{
    background-color: var(--bt-cloud);
    border-right: 1px solid var(--bt-sand);
    color: var(--bt-graphite);
  }}

  section[data-testid="stSidebar"] [data-testid="stSidebarHeader"] {{
    padding: 0.4rem 0.75rem 0 0.75rem;
    min-height: 1.75rem;
    height: 1.75rem;
    margin-bottom: 0;
  }}

  section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
    padding-top: 0.15rem;
  }}

  section[data-testid="stSidebar"] [data-testid="stSidebarContent"],
  section[data-testid="stSidebar"] .block-container {{
    padding: 0.25rem 1rem 1.25rem 1rem;
  }}

  section[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{
    gap: 0.35rem;
  }}

  .bt-brand {{
    display: flex;
    align-items: center;
    gap: 0.72rem;
    padding: 0.15rem 0.15rem 0.9rem 0.15rem;
    margin-bottom: 0.55rem;
    border-bottom: 2px solid var(--bt-graphite);
  }}

  .bt-brand-logo {{
    flex: 0 0 38px;
    width: 38px;
    height: 38px;
    display: block;
  }}

  .bt-brand-text {{
    min-width: 0;
  }}

  .bt-brand-title {{
    font-family: var(--bt-serif);
    font-size: 1.22rem;
    font-weight: 700;
    color: var(--bt-graphite);
    letter-spacing: -0.01em;
    margin: 0;
    line-height: 1.15;
  }}

  .bt-brand-kicker {{
    font-size: 0.62rem;
    font-weight: 700;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--bt-slate);
    margin: 0.18rem 0 0 0;
    line-height: 1.2;
  }}

  @keyframes bt-scan {{
    0%, 100% {{ transform: translateY(0px); opacity: 0.35; }}
    50%      {{ transform: translateY(14px); opacity: 0.95; }}
  }}

  @keyframes bt-pulse {{
    0%, 100% {{ opacity: 0.55; }}
    50%      {{ opacity: 1; }}
  }}

  .bt-svg-scan {{ animation: bt-scan 3.4s ease-in-out infinite; }}
  .bt-svg-pulse {{ animation: bt-pulse 3.4s ease-in-out infinite; }}

  @media (prefers-reduced-motion: reduce) {{
    .bt-svg-scan,
    .bt-svg-pulse {{
      animation: none !important;
    }}
    .bt-card,
    .bt-doc-card,
    section[data-testid="stSidebar"] button[data-testid="stBaseButton-secondary"],
    section[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"],
    [data-testid="stMain"] button[data-testid="stBaseButton-primary"],
    [data-testid="stMain"] button[data-testid="stBaseButton-secondary"] {{
      transition: none !important;
    }}
  }}

  section[data-testid="stSidebar"] button[data-testid="stBaseButton-secondary"],
  section[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"] {{
    width: 100%;
    min-height: 2.45rem;
    height: 2.45rem;
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 0.5rem;
    text-align: left;
    border-radius: var(--bt-radius);
    padding: 0 0.75rem;
    font-size: 0.85rem;
    line-height: 1.25;
    transition: background-color 0.14s ease, border-color 0.14s ease, box-shadow 0.14s ease;
  }}

  section[data-testid="stSidebar"] button[data-testid="stBaseButton-secondary"] > div,
  section[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"] > div {{
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 0.5rem;
    width: 100%;
  }}

  section[data-testid="stSidebar"] button[data-testid="stBaseButton-secondary"] p,
  section[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"] p {{
    margin: 0;
    line-height: 1.25;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}

  section[data-testid="stSidebar"] button[data-testid="stBaseButton-secondary"] {{
    background-color: transparent;
    border: 1px solid transparent;
    color: var(--bt-graphite);
    font-weight: 500;
    box-shadow: none;
  }}

  section[data-testid="stSidebar"] button[data-testid="stBaseButton-secondary"]:hover {{
    background-color: var(--bt-blue-tint);
    border-color: var(--bt-mist);
    color: var(--bt-graphite);
  }}

  section[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"] {{
    background-color: var(--bt-slate);
    border: 2px solid var(--bt-graphite);
    color: var(--bt-white);
    font-weight: 650;
    box-shadow: var(--bt-shadow-sm);
  }}

  section[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"]:hover {{
    background-color: var(--bt-slate-dark);
  }}

  section[data-testid="stSidebar"] button:focus-visible {{
    outline: 2px solid var(--bt-slate);
    outline-offset: 2px;
  }}

  .bt-sidebar-env {{
    margin-top: 1.15rem;
    padding: 0.72rem 0.8rem;
    background-color: var(--bt-sand);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
    color: var(--bt-graphite);
  }}

  .bt-sidebar-env .bt-kv-key {{
    color: var(--bt-ink-2);
  }}

  /* =====================================================================
     TOP BANNERS, SOFT EDITORIAL HERO & SECTION HEADER
     ===================================================================== */
  .bt-disclaimer {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-left: 4px solid var(--bt-peach);
    border-radius: var(--bt-radius);
    padding: 0.58rem 0.9rem;
    margin-bottom: 0.55rem;
    font-size: 0.8rem;
    line-height: 1.45;
    color: var(--bt-graphite);
  }}

  .bt-disclaimer strong {{
    color: var(--bt-slate);
    text-transform: uppercase;
    font-size: 0.68rem;
    letter-spacing: 0.08em;
    margin-right: 0.5rem;
  }}

  .bt-mode-banner {{
    border-radius: var(--bt-radius);
    padding: 0.5rem 0.9rem;
    margin-bottom: 1.05rem;
    font-size: 0.81rem;
    line-height: 1.4;
    display: flex;
    flex-wrap: wrap;
    gap: 0.48rem;
    align-items: center;
    border: 1px solid var(--bt-border);
  }}

  .bt-mode-demo {{
    background-color: var(--bt-champagne-tint);
    border-color: var(--bt-champagne);
    color: var(--bt-graphite);
  }}

  .bt-mode-dbx {{
    background-color: var(--bt-blue-tint);
    border-color: var(--bt-mist);
    color: var(--bt-graphite);
  }}

  .bt-header {{
    border-bottom: 2px solid var(--bt-graphite);
    padding-bottom: 0.65rem;
    margin-bottom: 1.1rem;
  }}

  .bt-eyebrow {{
    font-size: 0.68rem;
    font-weight: 700;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--bt-slate);
    margin: 0 0 0.22rem 0;
  }}

  .bt-title {{
    font-family: var(--bt-serif);
    font-size: 1.88rem;
    font-weight: 700;
    color: var(--bt-graphite);
    margin: 0;
    line-height: 1.18;
    letter-spacing: -0.015em;
  }}

  .bt-subtitle {{
    font-size: 0.89rem;
    color: var(--bt-ink-2);
    margin: 0.32rem 0 0 0;
    line-height: 1.45;
  }}

  /* Soft muted blue/lavender editorial hero with restrained neo-brutalist outline */
  .bt-hero {{
    background: linear-gradient(125deg, var(--bt-lavender) 0%, var(--bt-blue-tint) 62%, var(--bt-champagne-tint) 100%);
    border: 2px solid var(--bt-graphite);
    border-radius: var(--bt-radius);
    padding: 1.25rem 1.45rem;
    margin-bottom: 1.05rem;
    box-shadow: var(--bt-shadow-md);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1.25rem;
  }}

  .bt-hero-content {{
    flex: 1 1 auto;
    min-width: 0;
  }}

  .bt-hero-kicker {{
    display: inline-block;
    font-size: 0.66rem;
    font-weight: 700;
    letter-spacing: 0.11em;
    text-transform: uppercase;
    color: var(--bt-graphite);
    background-color: rgba(255, 255, 255, 0.72);
    border: 1px solid var(--bt-mist);
    border-radius: 999px;
    padding: 0.18rem 0.6rem;
    margin: 0 0 0.55rem 0;
  }}

  .bt-hero-heading {{
    font-family: var(--bt-serif);
    font-size: 1.75rem;
    font-weight: 700;
    color: var(--bt-graphite);
    margin: 0 0 0.35rem 0;
    line-height: 1.15;
    letter-spacing: -0.015em;
  }}

  .bt-hero-body {{
    font-size: 0.92rem;
    line-height: 1.52;
    color: var(--bt-ink-2);
    margin: 0;
    max-width: 68ch;
  }}

  .bt-hero-art {{
    flex: 0 0 116px;
    width: 116px;
    height: 92px;
    display: block;
  }}

  /* =====================================================================
     NATIVE STREAMLIT SURFACES (White content surfaces on Cloud White)
     ===================================================================== */
  [data-testid="stMain"] [data-testid="stForm"],
  [data-testid="stMain"] [data-testid="stExpander"] {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
  }}

  [data-testid="stMain"] [data-testid="stExpander"] summary {{
    background-color: var(--bt-white);
    color: var(--bt-graphite);
  }}

  [data-testid="stMain"] [data-baseweb="input"] > div,
  [data-testid="stMain"] [data-baseweb="select"] > div {{
    background-color: var(--bt-white);
    border-color: var(--bt-border);
    color: var(--bt-graphite);
  }}

  [data-testid="stMain"] [data-testid="stDataFrame"] {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
    max-width: 100%;
    overflow-x: auto;
  }}

  /* =====================================================================
     DATA STUDIO KPI GRID — White cards, selective 2px outline, distinct accents
     ===================================================================== */
  .bt-kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    gap: 0.85rem;
    margin: 0.45rem 0 0.95rem 0;
    align-items: stretch;
  }}

  .bt-card {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-top: 4px solid var(--bt-slate);
    border-radius: var(--bt-radius);
    padding: 0.85rem 0.95rem;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    height: 100%;
    box-shadow: var(--bt-shadow-sm);
    transition: border-color 0.14s ease, transform 0.14s ease;
  }}

  .bt-card:hover {{
    border-color: var(--bt-graphite);
    transform: translateY(-1px);
  }}

  .bt-card-slate     {{ border-top-color: var(--bt-slate); border-color: var(--bt-graphite); }}
  .bt-card-lavender  {{ border-top-color: var(--bt-lavender); }}
  .bt-card-sage      {{ border-top-color: var(--bt-sage); }}
  .bt-card-peach     {{ border-top-color: var(--bt-peach); }}
  .bt-card-champagne {{ border-top-color: var(--bt-champagne); }}
  .bt-card-mist      {{ border-top-color: var(--bt-mist); }}
  .bt-card-error     {{ border-top-color: var(--bt-error); }}
  .bt-card-sand      {{ border-top-color: var(--bt-border); background-color: var(--bt-cloud); }}

  .bt-card-label {{
    font-size: 0.67rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--bt-ink-2);
    margin-bottom: 0.32rem;
  }}

  .bt-card-value {{
    font-family: var(--bt-serif);
    font-size: 1.44rem;
    font-weight: 700;
    color: var(--bt-graphite);
    line-height: 1.2;
    font-variant-numeric: tabular-nums;
    word-break: break-word;
  }}

  .bt-card-caption {{
    font-size: 0.76rem;
    color: var(--bt-ink-2);
    margin-top: 0.38rem;
    line-height: 1.35;
  }}

  /* =====================================================================
     PIPELINE STAGE FLOW (Pipeline Monitor)
     ===================================================================== */
  .bt-stage-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 0.75rem;
    margin: 0.4rem 0 1rem 0;
  }}

  .bt-stage-card {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-left: 4px solid var(--bt-slate);
    border-radius: var(--bt-radius);
    padding: 0.75rem 0.9rem;
    box-shadow: var(--bt-shadow-sm);
  }}

  .bt-stage-num {{
    font-family: var(--bt-mono);
    font-size: 0.66rem;
    font-weight: 700;
    color: var(--bt-slate);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    margin-bottom: 0.2rem;
  }}

  .bt-stage-title {{
    font-family: var(--bt-serif);
    font-size: 0.98rem;
    font-weight: 700;
    color: var(--bt-graphite);
    margin-bottom: 0.25rem;
  }}

  .bt-stage-meta {{
    font-size: 0.78rem;
    color: var(--bt-ink-2);
    line-height: 1.38;
  }}

  /* =====================================================================
     DOCUMENT LIBRARY CARDS & BADGES
     ===================================================================== */
  .bt-doc-card {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-left: 4px solid var(--bt-slate);
    border-radius: var(--bt-radius);
    padding: 0.9rem 1.05rem;
    margin-bottom: 0.55rem;
    box-shadow: var(--bt-shadow-sm);
    transition: border-color 0.12s ease;
  }}

  .bt-doc-card:hover {{
    border-color: var(--bt-graphite);
  }}

  .bt-doc-title {{
    font-family: var(--bt-serif);
    font-size: 1.05rem;
    font-weight: 700;
    color: var(--bt-graphite);
    margin: 0 0 0.3rem 0;
    line-height: 1.28;
  }}

  .bt-doc-meta {{
    font-size: 0.81rem;
    color: var(--bt-ink-2);
    line-height: 1.45;
    margin-bottom: 0.35rem;
  }}

  .bt-doc-snippet {{
    font-size: 0.8rem;
    color: var(--bt-graphite);
    background-color: var(--bt-lavender-tint);
    border-left: 3px solid var(--bt-slate);
    padding: 0.38rem 0.65rem;
    margin-top: 0.35rem;
    border-radius: 3px;
    line-height: 1.45;
  }}

  /* =====================================================================
     BATCH SEARCH RESULT CARDS (Exact vs Partial visual distinction)
     ===================================================================== */
  .bt-batch-group-label {{
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--bt-graphite);
    border-bottom: 2px solid var(--bt-sand);
    padding-bottom: 0.3rem;
    margin: 0.85rem 0 0.6rem 0;
  }}

  .bt-batch-card {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-left: 4px solid var(--bt-slate);
    border-radius: var(--bt-radius);
    padding: 0.85rem 1rem;
    margin-bottom: 0.55rem;
    box-shadow: var(--bt-shadow-sm);
  }}

  .bt-batch-card-exact {{ border-left-color: var(--bt-slate); border-color: var(--bt-graphite); }}
  .bt-batch-card-partial {{ border-left-color: var(--bt-lavender); }}
  .bt-batch-card-filtered {{ border-left-color: var(--bt-champagne); }}

  .bt-batch-header {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: baseline;
    gap: 0.4rem 0.75rem;
    margin-bottom: 0.45rem;
  }}

  .bt-batch-num {{
    font-family: var(--bt-mono);
    font-size: 0.96rem;
    font-weight: 700;
    color: var(--bt-slate-dark);
  }}

  .bt-batch-product {{
    font-family: var(--bt-serif);
    font-size: 1rem;
    font-weight: 700;
    color: var(--bt-graphite);
  }}

  .bt-batch-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 0.45rem 0.9rem;
    font-size: 0.8rem;
  }}

  /* =====================================================================
     OVERVIEW HEALTH STRIP & SPLIT READER
     ===================================================================== */
  .bt-health-strip {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 0.65rem;
    margin: 0.35rem 0 0.85rem 0;
  }}

  .bt-health-pill {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
    padding: 0.65rem 0.82rem;
    box-shadow: var(--bt-shadow-sm);
  }}

  .bt-reader-header {{
    background-color: var(--bt-blue-tint);
    border: 1px solid var(--bt-mist);
    border-radius: var(--bt-radius);
    padding: 0.55rem 0.8rem;
    margin-bottom: 0.55rem;
    font-size: 0.78rem;
    color: var(--bt-ink-2);
  }}

  .bt-badge {{
    display: inline-block;
    font-family: var(--bt-mono);
    font-size: 0.67rem;
    font-weight: 600;
    letter-spacing: 0.03em;
    padding: 0.14rem 0.48rem;
    border-radius: 3px;
    border: 1px solid var(--bt-border);
    background-color: var(--bt-cloud);
    color: var(--bt-graphite);
    white-space: nowrap;
    vertical-align: middle;
  }}

  .bt-badge-ok {{ background-color: var(--bt-sage-tint); border-color: var(--bt-sage); color: #2D4729; }}
  .bt-badge-warn {{ background-color: var(--bt-champagne-tint); border-color: var(--bt-champagne); color: #6B4D16; }}
  .bt-badge-info {{ background-color: var(--bt-blue-tint); border-color: var(--bt-mist); color: #2D4259; }}
  .bt-badge-err {{
    background-color: var(--bt-error-tint);
    border-color: var(--bt-error);
    color: #6B2323;
  }}

  .bt-panel {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
    padding: 0.95rem 1.05rem;
    margin-bottom: 0.9rem;
    box-shadow: var(--bt-shadow-sm);
  }}

  .bt-panel-subtle {{
    background-color: var(--bt-cloud);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
    padding: 0.85rem 1rem;
    margin-bottom: 0.9rem;
  }}

  .bt-evidence-box {{
    background-color: var(--bt-white);
    border: 2px solid var(--bt-graphite);
    border-left: 4px solid var(--bt-slate);
    border-radius: var(--bt-radius);
    padding: 0.95rem 1.05rem;
    font-family: var(--bt-mono);
    font-size: 0.82rem;
    line-height: 1.6;
    color: var(--bt-graphite);
    white-space: pre-wrap;
    word-break: break-word;
    box-shadow: var(--bt-shadow-sm);
  }}

  .bt-kv-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
    gap: 0.68rem 1.1rem;
    margin-top: 0.35rem;
  }}

  .bt-kv-key {{
    font-size: 0.67rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--bt-ink-2);
    margin-bottom: 0.1rem;
  }}

  .bt-kv-val {{
    font-size: 0.85rem;
    color: var(--bt-graphite);
    word-break: break-word;
  }}

  .bt-mono {{
    font-family: var(--bt-mono);
    font-size: 0.82rem;
  }}

  .bt-state-box {{
    border: 1px dashed var(--bt-border);
    background-color: var(--bt-white);
    border-radius: var(--bt-radius);
    padding: 0.95rem 1.05rem;
    margin: 0.45rem 0 0.85rem 0;
  }}

  .bt-state-error {{
    border-style: solid;
    border-color: var(--bt-error);
    border-left: 4px solid var(--bt-error);
    background-color: var(--bt-error-tint);
  }}

  .bt-state-title {{
    font-weight: 650;
    font-size: 0.9rem;
    color: var(--bt-graphite);
    margin: 0 0 0.22rem 0;
  }}

  .bt-state-error .bt-state-title {{ color: #6B2323; }}

  .bt-state-detail {{
    font-size: 0.83rem;
    color: var(--bt-ink-2);
    margin: 0;
    line-height: 1.45;
  }}

  .bt-freshness {{
    font-size: 0.77rem;
    color: var(--bt-graphite);
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
    padding: 0.26rem 0.6rem;
    display: inline-block;
    margin: 0.25rem 0 0.85rem 0;
    font-variant-numeric: tabular-nums;
  }}

  .bt-section-gap {{
    height: 0.55rem;
  }}

  .bt-hero-tagline {{
    font-family: var(--bt-serif);
    font-size: 1.06rem;
    font-weight: 600;
    color: var(--bt-slate-dark);
    margin: 0.15rem 0 0.45rem 0;
    line-height: 1.35;
  }}

  .bt-entry-card {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
    padding: 0.9rem 0.95rem 0.75rem 0.95rem;
    box-shadow: var(--bt-shadow-sm);
    min-height: 132px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    margin-bottom: 0.45rem;
  }}

  .bt-entry-card--active {{
    border-color: var(--bt-slate);
    border-top: 3px solid var(--bt-slate);
  }}

  .bt-entry-title {{
    font-size: 0.96rem;
    font-weight: 650;
    color: var(--bt-graphite);
    margin: 0.35rem 0 0.25rem 0;
  }}

  .bt-entry-desc {{
    font-size: 0.8rem;
    color: var(--bt-ink-2);
    line-height: 1.42;
    margin: 0;
  }}

  .bt-trust-box {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-left: 4px solid var(--bt-sage);
    border-radius: var(--bt-radius);
    padding: 0.95rem 1.15rem;
    box-shadow: var(--bt-shadow-sm);
    margin: 0.45rem 0 1.05rem 0;
  }}

  .bt-trust-title {{
    font-family: var(--bt-serif);
    font-size: 1rem;
    font-weight: 650;
    color: var(--bt-graphite);
    margin: 0 0 0.4rem 0;
  }}

  .bt-trust-list {{
    margin: 0;
    padding-left: 1.15rem;
    font-size: 0.84rem;
    color: var(--bt-graphite);
    line-height: 1.55;
  }}

  /* =====================================================================
     ENTERPRISE SAAS LANDING PAGE
     ===================================================================== */
  .bt-lp-topbar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0.65rem 0 0.85rem 0;
    border-bottom: 1px solid var(--bt-sand);
    margin-bottom: 1.5rem;
    gap: 1rem;
    flex-wrap: wrap;
  }}

  .bt-lp-brand {{
    font-family: var(--bt-serif);
    font-size: 1.18rem;
    font-weight: 700;
    color: #1B2A4A;
    letter-spacing: -0.01em;
  }}

  .bt-lp-brand-sub {{
    font-family: var(--bt-sans);
    font-size: 0.72rem;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--bt-slate);
    margin-left: 0.55rem;
  }}

  .bt-lp-links {{
    display: flex;
    gap: 1.35rem;
    align-items: center;
    flex-wrap: wrap;
  }}

  .bt-lp-links a {{
    font-size: 0.84rem;
    font-weight: 550;
    color: var(--bt-ink-2);
    text-decoration: none;
  }}

  .bt-lp-links a:hover {{
    color: #1B2A4A;
  }}

  .bt-lp-hero-panel {{
    background: linear-gradient(135deg, #ECEEF7 0%, #E7EFF7 58%, #F8F7F3 100%);
    border: 1px solid var(--bt-border);
    border-radius: 8px;
    padding: 2rem 2.1rem;
    box-shadow: 0 8px 24px rgba(27, 42, 74, 0.06);
    margin-bottom: 1.35rem;
  }}

  .bt-lp-eyebrow {{
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--bt-slate-dark);
    margin-bottom: 0.55rem;
  }}

  .bt-lp-h1 {{
    font-family: var(--bt-serif);
    font-size: 2.05rem;
    font-weight: 700;
    line-height: 1.18;
    color: #1B2A4A;
    margin: 0 0 0.85rem 0;
  }}

  .bt-lp-lead {{
    font-size: 0.96rem;
    line-height: 1.6;
    color: var(--bt-graphite);
    margin: 0;
  }}

  .bt-lp-mock {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: 8px;
    padding: 1rem 1.1rem;
    box-shadow: 0 10px 28px rgba(27, 42, 74, 0.08);
  }}

  .bt-lp-mock-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-bottom: 0.6rem;
    border-bottom: 1px solid var(--bt-sand);
    margin-bottom: 0.65rem;
    font-size: 0.76rem;
    font-weight: 650;
    color: #1B2A4A;
  }}

  .bt-lp-mock-row {{
    display: grid;
    grid-template-columns: 1.4fr 0.9fr 1.1fr;
    gap: 0.5rem;
    padding: 0.45rem 0;
    border-bottom: 1px solid #F1EFE9;
    font-size: 0.78rem;
    align-items: center;
  }}

  .bt-lp-mock-row:last-child {{
    border-bottom: none;
  }}

  .bt-lp-section-title {{
    font-family: var(--bt-serif);
    font-size: 1.32rem;
    font-weight: 700;
    color: #1B2A4A;
    margin: 1.65rem 0 0.35rem 0;
  }}

  .bt-lp-section-sub {{
    font-size: 0.88rem;
    color: var(--bt-ink-2);
    margin: 0 0 0.95rem 0;
  }}

  .bt-lp-card {{
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: 8px;
    padding: 1.05rem 1.15rem;
    box-shadow: 0 2px 8px rgba(27, 42, 74, 0.04);
    height: 100%;
  }}

  .bt-lp-card-num {{
    font-family: var(--bt-mono);
    font-size: 0.74rem;
    font-weight: 700;
    color: var(--bt-champagne);
    margin-bottom: 0.35rem;
  }}

  .bt-lp-card-title {{
    font-size: 0.95rem;
    font-weight: 650;
    color: #1B2A4A;
    margin-bottom: 0.3rem;
  }}

  .bt-lp-card-body {{
    font-size: 0.82rem;
    color: var(--bt-ink-2);
    line-height: 1.5;
    margin: 0;
  }}

  .bt-lp-closing {{
    background: linear-gradient(135deg, #1B2A4A 0%, #2C4167 100%);
    color: var(--bt-white);
    border-radius: 8px;
    padding: 1.8rem 2rem;
    margin: 1.6rem 0 0.8rem 0;
    box-shadow: 0 8px 24px rgba(27, 42, 74, 0.12);
  }}

  .bt-lp-closing h3 {{
    font-family: var(--bt-serif);
    font-size: 1.45rem;
    color: var(--bt-white);
    margin: 0 0 0.4rem 0;
  }}

  .bt-lp-closing p {{
    font-size: 0.88rem;
    color: #DCE5F2;
    margin: 0;
  }}

  /* Pharmaceutical visual composition & subtle animations */
  @keyframes bt-fade-up {{
    from {{ opacity: 0; transform: translateY(8px); }}
    to {{ opacity: 1; transform: translateY(0); }}
  }}

  @keyframes bt-scan-sweep {{
    0% {{ top: 8%; opacity: 0.35; }}
    50% {{ top: 84%; opacity: 0.9; }}
    100% {{ top: 8%; opacity: 0.35; }}
  }}

  @keyframes bt-panel-highlight {{
    0%, 100% {{ box-shadow: 0 10px 28px rgba(27, 42, 74, 0.08); border-color: var(--bt-border); }}
    50% {{ box-shadow: 0 12px 32px rgba(101, 125, 155, 0.16); border-color: var(--bt-mist); }}
  }}

  @keyframes bt-status-pulse {{
    0%, 100% {{ opacity: 1; }}
    50% {{ opacity: 0.72; }}
  }}

  .bt-lp-visual-stage {{
    animation: bt-fade-up 0.55s ease-out both;
    display: flex;
    flex-direction: column;
    gap: 0.85rem;
  }}

  .bt-lp-mock {{
    animation: bt-panel-highlight 5s ease-in-out infinite;
  }}

  .bt-lp-status-live {{
    animation: bt-status-pulse 3.2s ease-in-out infinite;
  }}

  .bt-lp-pharma-card {{
    background: linear-gradient(145deg, #FFFFFF 0%, #F3F5FA 100%);
    border: 1px solid var(--bt-border);
    border-radius: 8px;
    padding: 0.95rem 1.05rem;
    box-shadow: 0 6px 18px rgba(27, 42, 74, 0.05);
    display: grid;
    grid-template-columns: 1.15fr 1fr;
    gap: 0.9rem;
    align-items: center;
  }}

  .bt-blister-pack {{
    background: linear-gradient(135deg, #EAECEF 0%, #DFE5EE 100%);
    border: 1px solid #C6CEDB;
    border-radius: 6px;
    padding: 0.55rem;
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 0.38rem;
  }}

  .bt-blister-cell {{
    background: radial-gradient(circle at 35% 35%, #FFFFFF 0%, #D9E2EE 85%);
    border: 1px solid #B7C3D4;
    border-radius: 999px;
    height: 20px;
    display: flex;
    align-items: center;
    justify-content: center;
  }}

  .bt-capsule {{
    width: 14px;
    height: 7px;
    border-radius: 999px;
    background: linear-gradient(90deg, #657D9B 50%, #E8E5DC 50%);
    border: 1px solid rgba(27, 42, 74, 0.25);
  }}

  .bt-capsule--sage {{
    background: linear-gradient(90deg, #A9B7A1 50%, #FFFFFF 50%);
  }}

  .bt-barcode-box {{
    position: relative;
    background-color: var(--bt-white);
    border: 1px solid var(--bt-border);
    border-radius: 6px;
    padding: 0.55rem 0.65rem;
    overflow: hidden;
  }}

  .bt-barcode-bars {{
    height: 28px;
    background: repeating-linear-gradient(
      90deg,
      #1B2A4A 0px, #1B2A4A 2px,
      transparent 2px, transparent 5px,
      #1B2A4A 5px, #1B2A4A 6px,
      transparent 6px, transparent 9px,
      #1B2A4A 9px, #1B2A4A 12px,
      transparent 12px, transparent 14px
    );
    opacity: 0.86;
  }}

  .bt-scan-line {{
    position: absolute;
    left: 4%;
    right: 4%;
    height: 2px;
    background: linear-gradient(90deg, transparent, #657D9B, #A9B7A1, transparent);
    box-shadow: 0 0 6px rgba(101, 125, 155, 0.55);
    animation: bt-scan-sweep 3.4s ease-in-out infinite;
  }}

  @media (prefers-reduced-motion: reduce) {{
    .bt-lp-visual-stage,
    .bt-lp-mock,
    .bt-lp-status-live,
    .bt-scan-line {{
      animation: none !important;
    }}
  }}

  /* =====================================================================
     MAIN CONTENT BUTTONS (Streamlit 1.69.0 stBaseButton-* selectors)
     ===================================================================== */
  [data-testid="stMain"] button[data-testid="stBaseButton-primary"] {{
    background-color: var(--bt-slate);
    color: var(--bt-white);
    border: 2px solid var(--bt-graphite);
    border-radius: var(--bt-radius);
    font-size: 0.84rem;
    font-weight: 600;
    min-height: 2.35rem;
    box-shadow: var(--bt-shadow-sm);
  }}

  [data-testid="stMain"] button[data-testid="stBaseButton-primary"]:hover {{
    background-color: var(--bt-slate-dark);
  }}

  [data-testid="stMain"] button[data-testid="stBaseButton-secondary"],
  [data-testid="stMain"] [data-testid="stDownloadButton"] button {{
    background-color: var(--bt-white);
    color: var(--bt-graphite);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius);
    font-size: 0.84rem;
    font-weight: 550;
    min-height: 2.35rem;
  }}

  [data-testid="stMain"] button[data-testid="stBaseButton-secondary"]:hover,
  [data-testid="stMain"] [data-testid="stDownloadButton"] button:hover {{
    background-color: var(--bt-blue-tint);
    border-color: var(--bt-slate);
  }}

  [data-testid="stMain"] button:focus-visible {{
    outline: 2px solid var(--bt-slate);
    outline-offset: 2px;
  }}

  @media (max-width: 1280px) {{
    .block-container,
    [data-testid="stMainBlockContainer"] {{ padding: 1.75rem 1.5rem 2.5rem 1.5rem; }}
  }}

  @media (max-width: 1024px) {{
    .block-container,
    [data-testid="stMainBlockContainer"] {{ padding: 1.5rem 1.2rem 2.25rem 1.2rem; }}
    .bt-kpi-grid {{ grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 0.7rem; }}
  }}

  @media (max-width: 900px) {{
    .block-container,
    [data-testid="stMainBlockContainer"] {{ padding: 1.15rem 0.9rem 2rem 0.9rem; }}
    .bt-title {{ font-size: 1.45rem; }}
    .bt-card-value {{ font-size: 1.22rem; }}
    .bt-batch-grid {{ grid-template-columns: 1fr; }}
    .bt-hero {{ flex-direction: column; align-items: flex-start; }}
    .bt-hero-art {{ display: none; }}
  }}
</style>
"""


def inject_theme() -> None:
    """Inject the BatchTrace India V3.3 Soft Editorial CSS once per rerun."""
    st.markdown(build_css(), unsafe_allow_html=True)
