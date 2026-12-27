# BatchTrace India — UI Design System & Streamlit Architecture

> **Live Databricks execution status:** `NOT VERIFIED` — The UI has been tested locally against deterministic synthetic `DEMO` fixtures and mocked service bundles only. No live Databricks workspace queries have been executed.

## 1. Design Direction

BatchTrace India adopts a **modern editorial regulatory-intelligence aesthetic**:

- Calm, credible, information-dense layout built for reviewing regulatory documents, batch records, and provenance.
- Warm ivory / off-white canvas with crisp white paper surfaces and hairline stone borders.
- Deep charcoal typography using serif headings paired with clean system sans-serif UI text and monospace identifiers/batch numbers.
- Restrained regulatory teal accent with muted semantic status tones (sage, amber, brick).
- No decorative gradients, oversized hero banners, animations, or fabricated charts.

## 2. Color & Typography Tokens

Defined in [theme.py](file:///d:/batchtrace-india/app/styles/theme.py) and mirrored in [.streamlit/config.toml](file:///d:/batchtrace-india/.streamlit/config.toml):

| Token | Value | Purpose |
| --- | --- | --- |
| `bg_canvas` | `#F7F5F0` | Warm ivory page foundation |
| `bg_surface` | `#FFFFFF` | Paper cards, panels, forms |
| `bg_subtle` | `#EFECE4` | Freshness chips and subtle provenance panels |
| `bg_sidebar` | `#F1EEE7` | Persistent left navigation rail |
| `text_primary` | `#1F2421` | Deep charcoal primary text & headings |
| `text_secondary` | `#4E5752` | Body captions and metadata labels |
| `text_muted` | `#68726C` | Micro-labels and unavailable placeholders |
| `border` | `#D9D3C7` | Hairline rules and card borders |
| `accent` | `#1B5E63` | Restrained regulatory teal |
| `ok_text` / `ok_bg` | `#235A40` / `#E7F2EC` | Verified, healthy, extracted, accepted |
| `warn_text` / `warn_bg` | `#7F490C` / `#FBF3E4` | DEMO/synthetic, unverified, empty, unknown |
| `err_text` / `err_bg` | `#7D2330` / `#F9ECEE` | Failed, missing, unavailable, rejected |
| `info_text` / `info_bg` | `#1B4E53` / `#E8F1F2` | DATABRICKS mode and provenance origin tags |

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
