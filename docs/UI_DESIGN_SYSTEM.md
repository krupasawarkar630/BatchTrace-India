# BatchTrace India — UI Design System & Streamlit Architecture

> **Live Databricks execution status:** `NOT VERIFIED` — The UI has been tested locally against deterministic synthetic `DEMO` fixtures and mocked service bundles only. No live Databricks workspace queries have been executed.

## 1. Design Direction (Soft Editorial + Restrained Neo-Brutalist V3.3)

BatchTrace India combines **Soft Editorial Design** and **Restrained Neo-Brutalism** (selective 2px Graphite outlines and soft offset shadows) with **Modern Data Studio** Altair visualizations:

- Cloud White (`#F8F7F3`) light sidebar and outer page canvas paired with White (`#FFFFFF`) cards, forms, and evidence reading surfaces.
- Slate Blue (`#657D9B`) primary brand accent, active navigation state, and primary actions, complemented by Mist Blue (`#A8B8CC`), Soft Lavender (`#D5D5E8`), and Warm Sand (`#E8E5DC`).
- Graphite (`#343943`) typography, selective 2px outlines, and subtle offset shadows (`2px 2px 0px rgba(52, 57, 67, 0.14)`).
- Supporting accents: Soft Sage (`#A9B7A1`), Dusty Peach (`#D9B5A5`), and Muted Champagne (`#C5A16B`).
- Animated inline SVG brand logo (`bt-svg-scan`, `bt-svg-pulse`) and Soft Lavender/Mist Blue hero illustration with `prefers-reduced-motion` support and zero external assets.
- Distinct page layouts: Soft Lavender/Blue Hero + KPI strip + Compact Health Strip (Overview), Library Cards (Document Explorer), Precision Exact/Partial Batch Cards (Batch Search), Split-Screen Reader (Document Details / Evidence), Multi-Tone Altair Data Studio (Analytics), and 4-Stage Pipeline Flow (Pipeline Monitor).

## 2. Color & Typography Tokens

Defined in [theme.py](file:///d:/batchtrace-india/app/styles/theme.py):

| Token | Value | Purpose |
| --- | --- | --- |
| `slate_blue` | `#657D9B` | Primary brand accent, active nav, primary CTAs |
| `mist_blue` | `#A8B8CC` | Soft blue highlights and secondary series |
| `soft_lavender` | `#D5D5E8` | Hero gradient tint, pastel card accents, secondary series |
| `warm_sand` | `#E8E5DC` | Subtle dividers, sidebar environment card, warm borders |
| `cloud_white` | `#F8F7F3` | Light sidebar rail and outer page canvas |
| `graphite` | `#343943` | Primary typography, selective 2px outlines, subtle shadows |
| `text_secondary` | `#5A606D` | Captions and metadata labels |
| `soft_sage` | `#A9B7A1` | Healthy, verified, and success accents |
| `dusty_peach` | `#D9B5A5` | Warning, quarantine, and disclaimer accents |
| `muted_champagne` | `#C5A16B` | Editorial details and pending/batch highlights |
| `white` | `#FFFFFF` | Cards, forms, tables, and evidence reading surfaces |

Typography:
- **Headings / KPI values:** `Georgia, "Times New Roman", Cambria, serif` (`font-variant-numeric: tabular-nums`)
- **UI & prose:** `"Segoe UI", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif`
- **IDs, batch numbers, extracted text:** `ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace`

## 3. Navigation Architecture

Entry point: `streamlit run app/main.py` ([main.py](file:///d:/batchtrace-india/app/main.py)).

Persistent left sidebar displays:
- BatchTrace India branding and tagline.
- Active data mode badge (`DEMO` + `SYNTHETIC` or `DATABRICKS`, read strictly from `BATCHTRACE_MODE` — never a UI toggle).
- Functional six-section radio navigation (`NAV_SECTIONS`, with page renderers located in `app/views/` so Streamlit does not auto-generate duplicate multipage sidebar links, and `showSidebarNavigation = false` in `.streamlit/config.toml`):
  1. **Overview** — `app/views/overview.py`
  2. **Document Explorer** — `app/views/document_explorer.py`
  3. **Batch Search** — `app/views/batch_search.py`
  4. **Document Details / Evidence** — `app/views/document_details.py`
  5. **Analytics** — `app/views/analytics_page.py`
  6. **Pipeline Monitor** — `app/views/pipeline_monitor.py`

A non-dismissible scope disclaimer (`UI_SCOPE_DISCLAIMER`) and active mode banner remain visible across every section.

## 4. Reusable Component Library

Defined in [widgets.py](file:///d:/batchtrace-india/app/components/widgets.py):

- `render_disclaimer()` — Persistent, non-dismissible regulatory scope notice.
- `render_mode_banner()` — Explicit `DEMO` / `DATABRICKS` mode indicator.
- `render_section_header()` — Editorial serif page heading with eyebrow and rule.
- `render_metric_card()` — Bordered KPI card with tabular numerals.
- `render_status_badge()` / `status_badge_html()` — Monospace semantic status badges (`ok`, `warn`, `err`, `info`, `neutral`).
- `render_freshness_label()` — Honest timestamp chip (`Unavailable` when absent).
- `render_kv_panel()` — Responsive CSS-grid metadata panel.
- `render_provenance_strip()` — Inline strip of content origin, extraction, and synthetic badges.
- `render_empty_state()` / `render_unavailable_state()` / `render_error_panel()` — Consistent non-alarmist empty/unavailable/error blocks.
- `safe_error_message()` — Sanitizes repository and unexpected exceptions (no tracebacks, tokens, or connection strings).
- `documents_to_dataframe()` / `batches_to_dataframe()` — Compact table projections preserving distinct manufacturer/document batch rows.

All dynamic strings inserted into custom HTML are escaped with `html.escape()`.

## 5. Session-State Strategy

Centralized in [state.py](file:///d:/batchtrace-india/app/state.py):

- Keeps minimal keys for active section (`bt_nav_section`), selected document/page/batch (`bt_selected_document_id`, `bt_selected_page_number`, `bt_selected_batch_record_id`, `bt_evidence_focus`), and search form/pagination state.
- `filter_sig` detects changed filters and resets pagination offset to `0`.
- `prune_selected_document()` and `prune_selected_batch()` clear stale selections automatically whenever the active result page no longer contains them.
- `reset_document_filters()` and `reset_batch_filters()` clear filters, pagination, and dependent selections cleanly.

## 6. Service Integration Map

No business logic lives in UI pages. All data flows through `ServiceBundle`:

| UI Section | Backend Service(s) |
| --- | --- |
| Overview | `AnalyticsService`, `PipelineHealthService` |
| Document Explorer | `SearchService.search_documents()`, `ExportService.export_documents()` |
| Batch Search | `SearchService.search_batches()`, `ExportService.export_batches()` |
| Document Details / Evidence | `EvidenceService` (`get_document_details`, `get_page_evidence`, `get_batch_evidence`), `SearchService.search_batches()` (linked batches) |
| Analytics | `AnalyticsService.get_analytics_report()` |
| Pipeline Monitor | `PipelineHealthService.get_health_report()` |

## 7. Loading, Empty, Error & Unavailable States

- Every service call runs inside `st.spinner(...)` and catches exceptions via `safe_error_message()`.
- Failures render `render_error_panel()` and are **never** converted into empty successful results.
- When `ServiceBundle.init_error` is set (e.g., missing Databricks credentials), the sidebar and all six sections remain navigable and show honest `UNAVAILABLE` panels with zero fallback to `DEMO`.
- `Pipeline Monitor` keeps **Application Health**, **Warehouse Connectivity**, and **Data Freshness** strictly separate, marks `UNKNOWN` and `EMPTY` honestly (never healthy), and discloses `UNAVAILABLE_TELEMETRY_FIELDS`.
- `Document Details / Evidence` distinguishes original source info, normalized metadata, and machine-extracted text, and never displays unverified or reserved (`example.invalid`) hosts as confirmed official sources.

## 8. DEMO vs. DATABRICKS Labeling

- **DEMO mode:** Yellow-amber `DEMO MODE` + `SYNTHETIC DATA` banner, synthetic badge in sidebar, synthetic fixture suffix on freshness chip, and `DEMO` notices on all results/analytics.
- **DATABRICKS mode:** Teal-slate `DATABRICKS MODE` banner explaining that connectivity and freshness are verified only when queries succeed — never assumed from configuration and never falling back to `DEMO`.

## 9. Responsive Behavior

- CSS `@media (max-width: 900px)` tightens padding and heading scale for smaller laptop screens.
- Metadata panels use CSS Grid (`repeat(auto-fit, minmax(210px, 1fr))`).
- Document Explorer and Batch Search pair compact tables with expandable per-record cards containing full metadata and direct evidence actions.
