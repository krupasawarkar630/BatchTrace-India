"""Editorial design system tokens and CSS injection for BatchTrace India.

Design direction:
- Warm ivory foundation with subtle paper surfaces and hairline rules.
- Deep charcoal typography with serif headings and crisp tabular/monospace IDs.
- Restrained regulatory teal accents with muted semantic tones.
- High information density, clear hierarchy, no flashy gradients or animations.
"""

from __future__ import annotations

import streamlit as st

TOKENS: dict[str, str] = {
    "bg_canvas": "#F7F5F0",
    "bg_surface": "#FFFFFF",
    "bg_subtle": "#EFECE4",
    "bg_sidebar": "#F1EEE7",
    "text_primary": "#1F2421",
    "text_secondary": "#4E5752",
    "text_muted": "#68726C",
    "border": "#D9D3C7",
    "border_strong": "#BDB5A6",
    "accent": "#1B5E63",
    "accent_hover": "#15494D",
    "accent_tint": "#E6F0F0",
    "ok_text": "#235A40",
    "ok_bg": "#E7F2EC",
    "ok_border": "#B8D6C6",
    "warn_text": "#7F490C",
    "warn_bg": "#FBF3E4",
    "warn_border": "#E3C996",
    "err_text": "#7D2330",
    "err_bg": "#F9ECEE",
    "err_border": "#E0B6BC",
    "info_text": "#1B4E53",
    "info_bg": "#E8F1F2",
    "info_border": "#B7D0D2",
    "neutral_text": "#424B46",
    "neutral_bg": "#ECEAE3",
    "neutral_border": "#CEC9BD",
    "radius_sm": "4px",
    "radius_md": "6px",
}


def build_css() -> str:
    """Return the complete scoped stylesheet for BatchTrace India."""
    t = TOKENS
    return f"""
<style>
  :root {{
    --bt-canvas: {t["bg_canvas"]};
    --bt-surface: {t["bg_surface"]};
    --bt-subtle: {t["bg_subtle"]};
    --bt-sidebar: {t["bg_sidebar"]};
    --bt-ink: {t["text_primary"]};
    --bt-ink-2: {t["text_secondary"]};
    --bt-ink-3: {t["text_muted"]};
    --bt-border: {t["border"]};
    --bt-border-strong: {t["border_strong"]};
    --bt-accent: {t["accent"]};
    --bt-accent-tint: {t["accent_tint"]};
    --bt-radius-sm: {t["radius_sm"]};
    --bt-radius-md: {t["radius_md"]};
    --bt-serif: Georgia, "Times New Roman", Cambria, serif;
    --bt-sans: "Segoe UI", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
    --bt-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  }}

  html, body, [class*="css"] {{
    font-family: var(--bt-sans);
    color: var(--bt-ink);
  }}

  .stApp {{
    background-color: var(--bt-canvas);
  }}

  .block-container {{
    max-width: 1240px;
    padding-top: 1.5rem;
    padding-bottom: 2.5rem;
  }}

  /* Sidebar styling */
  section[data-testid="stSidebar"] {{
    background-color: var(--bt-sidebar);
    border-right: 1px solid var(--bt-border);
  }}

  section[data-testid="stSidebar"] .block-container {{
    padding-top: 1.25rem;
  }}

  .bt-brand {{
    border-bottom: 1px solid var(--bt-border);
    padding-bottom: 0.75rem;
    margin-bottom: 0.85rem;
  }}

  .bt-brand-title {{
    font-family: var(--bt-serif);
    font-size: 1.32rem;
    font-weight: 700;
    color: var(--bt-ink);
    letter-spacing: -0.01em;
    margin: 0;
    line-height: 1.2;
  }}

  .bt-brand-sub {{
    font-size: 0.78rem;
    color: var(--bt-ink-2);
    margin: 0.25rem 0 0 0;
    line-height: 1.35;
  }}

  /* Sidebar radio navigation */
  section[data-testid="stSidebar"] div[role="radiogroup"] {{
    gap: 0.2rem;
  }}

  section[data-testid="stSidebar"] div[role="radiogroup"] > label {{
    border: 1px solid transparent;
    border-radius: var(--bt-radius-sm);
    padding: 0.42rem 0.6rem;
    margin: 0;
    background: transparent;
  }}

  section[data-testid="stSidebar"] div[role="radiogroup"] > label:hover {{
    background-color: rgba(27, 94, 99, 0.06);
    border-color: var(--bt-border);
  }}

  section[data-testid="stSidebar"] div[role="radiogroup"] > label[data-checked="true"],
  section[data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) {{
    background-color: var(--bt-accent-tint);
    border-color: #B4CDCF;
    font-weight: 600;
  }}

  /* Persistent disclaimer strip */
  .bt-disclaimer {{
    background-color: #F4EFE3;
    border: 1px solid #D9CCB1;
    border-left: 3px solid {t["warn_text"]};
    border-radius: var(--bt-radius-sm);
    padding: 0.62rem 0.9rem;
    margin-bottom: 1.1rem;
    font-size: 0.82rem;
    line-height: 1.45;
    color: #3E3422;
  }}

  .bt-disclaimer strong {{
    color: {t["warn_text"]};
    text-transform: uppercase;
    font-size: 0.72rem;
    letter-spacing: 0.05em;
    margin-right: 0.45rem;
  }}

  /* Mode banners */
  .bt-mode-banner {{
    border-radius: var(--bt-radius-sm);
    padding: 0.58rem 0.9rem;
    margin-bottom: 1.0rem;
    font-size: 0.84rem;
    line-height: 1.4;
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    align-items: center;
  }}

  .bt-mode-demo {{
    background-color: {t["warn_bg"]};
    border: 1px solid {t["warn_border"]};
    color: {t["warn_text"]};
  }}

  .bt-mode-dbx {{
    background-color: {t["info_bg"]};
    border: 1px solid {t["info_border"]};
    color: {t["info_text"]};
  }}

  /* Section headers */
  .bt-header {{
    border-bottom: 1px solid var(--bt-border);
    padding-bottom: 0.65rem;
    margin-bottom: 1.1rem;
  }}

  .bt-eyebrow {{
    font-size: 0.7rem;
    font-weight: 700;
    letter-spacing: 0.09em;
    text-transform: uppercase;
    color: var(--bt-accent);
    margin: 0 0 0.2rem 0;
  }}

  .bt-title {{
    font-family: var(--bt-serif);
    font-size: 1.75rem;
    font-weight: 700;
    color: var(--bt-ink);
    margin: 0;
    line-height: 1.2;
    letter-spacing: -0.015em;
  }}

  .bt-subtitle {{
    font-size: 0.9rem;
    color: var(--bt-ink-2);
    margin: 0.3rem 0 0 0;
    line-height: 1.45;
  }}

  /* Metric cards */
  .bt-card {{
    background-color: var(--bt-surface);
    border: 1px solid var(--bt-border);
    border-top: 2px solid var(--bt-border-strong);
    border-radius: var(--bt-radius-md);
    padding: 0.85rem 1rem;
    height: 100%;
  }}

  .bt-card-accent {{
    border-top-color: var(--bt-accent);
  }}

  .bt-card-ok {{
    border-top-color: {t["ok_text"]};
  }}

  .bt-card-warn {{
    border-top-color: {t["warn_text"]};
  }}

  .bt-card-err {{
    border-top-color: {t["err_text"]};
  }}

  .bt-card-label {{
    font-size: 0.73rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--bt-ink-3);
    margin-bottom: 0.32rem;
  }}

  .bt-card-value {{
    font-family: var(--bt-serif);
    font-size: 1.55rem;
    font-weight: 700;
    color: var(--bt-ink);
    line-height: 1.2;
    font-variant-numeric: tabular-nums;
    word-break: break-word;
  }}

  .bt-card-caption {{
    font-size: 0.78rem;
    color: var(--bt-ink-2);
    margin-top: 0.3rem;
    line-height: 1.35;
  }}

  /* Badges */
  .bt-badge {{
    display: inline-block;
    font-family: var(--bt-mono);
    font-size: 0.69rem;
    font-weight: 600;
    letter-spacing: 0.03em;
    padding: 0.14rem 0.48rem;
    border-radius: 3px;
    border: 1px solid {t["neutral_border"]};
    background-color: {t["neutral_bg"]};
    color: {t["neutral_text"]};
    white-space: nowrap;
    vertical-align: middle;
  }}

  .bt-badge-ok {{
    background-color: {t["ok_bg"]};
    border-color: {t["ok_border"]};
    color: {t["ok_text"]};
  }}

  .bt-badge-warn {{
    background-color: {t["warn_bg"]};
    border-color: {t["warn_border"]};
    color: {t["warn_text"]};
  }}

  .bt-badge-err {{
    background-color: {t["err_bg"]};
    border-color: {t["err_border"]};
    color: {t["err_text"]};
  }}

  .bt-badge-info {{
    background-color: {t["info_bg"]};
    border-color: {t["info_border"]};
    color: {t["info_text"]};
  }}

  /* Content & evidence panels */
  .bt-panel {{
    background-color: var(--bt-surface);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius-md);
    padding: 0.95rem 1.05rem;
    margin-bottom: 0.85rem;
  }}

  .bt-panel-subtle {{
    background-color: var(--bt-subtle);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius-md);
    padding: 0.85rem 1rem;
    margin-bottom: 0.85rem;
  }}

  .bt-evidence-box {{
    background-color: #FCFBFA;
    border: 1px solid var(--bt-border);
    border-left: 3px solid var(--bt-accent);
    border-radius: var(--bt-radius-sm);
    padding: 0.85rem 1rem;
    font-family: var(--bt-mono);
    font-size: 0.82rem;
    line-height: 1.55;
    color: var(--bt-ink);
    white-space: pre-wrap;
    word-break: break-word;
  }}

  .bt-kv-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 0.65rem 1.1rem;
    margin-top: 0.35rem;
  }}

  .bt-kv-key {{
    font-size: 0.7rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--bt-ink-3);
    margin-bottom: 0.1rem;
  }}

  .bt-kv-val {{
    font-size: 0.86rem;
    color: var(--bt-ink);
    word-break: break-word;
  }}

  .bt-mono {{
    font-family: var(--bt-mono);
    font-size: 0.83rem;
  }}

  /* Empty / unavailable / error states */
  .bt-state-box {{
    border: 1px dashed var(--bt-border-strong);
    background-color: var(--bt-surface);
    border-radius: var(--bt-radius-md);
    padding: 1.05rem 1.15rem;
    margin: 0.5rem 0 0.85rem 0;
  }}

  .bt-state-error {{
    border-style: solid;
    border-color: {t["err_border"]};
    border-left: 3px solid {t["err_text"]};
    background-color: {t["err_bg"]};
  }}

  .bt-state-title {{
    font-weight: 650;
    font-size: 0.92rem;
    color: var(--bt-ink);
    margin: 0 0 0.25rem 0;
  }}

  .bt-state-error .bt-state-title {{
    color: {t["err_text"]};
  }}

  .bt-state-detail {{
    font-size: 0.84rem;
    color: var(--bt-ink-2);
    margin: 0;
    line-height: 1.45;
  }}

  .bt-freshness {{
    font-size: 0.78rem;
    color: var(--bt-ink-2);
    background-color: var(--bt-subtle);
    border: 1px solid var(--bt-border);
    border-radius: var(--bt-radius-sm);
    padding: 0.28rem 0.6rem;
    display: inline-block;
    font-variant-numeric: tabular-nums;
  }}

  /* Compact buttons and inputs */
  div.stButton > button {{
    border-radius: var(--bt-radius-sm);
    font-size: 0.84rem;
    font-weight: 500;
  }}

  div.stDownloadButton > button {{
    border-radius: var(--bt-radius-sm);
    font-size: 0.84rem;
    font-weight: 500;
  }}

  /* Responsive adjustment for narrower laptop screens */
  @media (max-width: 900px) {{
    .block-container {{
      padding-left: 1rem;
      padding-right: 1rem;
      padding-top: 1rem;
    }}
    .bt-title {{
      font-size: 1.45rem;
    }}
    .bt-card-value {{
      font-size: 1.3rem;
    }}
  }}
</style>
"""


def inject_theme() -> None:
    """Inject the BatchTrace India editorial CSS once per rerun."""
    st.markdown(build_css(), unsafe_allow_html=True)
