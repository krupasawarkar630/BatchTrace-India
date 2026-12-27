# BatchTrace India — Overview & Document Explorer Guide

> **Live Databricks execution status:** `NOT VERIFIED` — All UI pages have been verified locally against deterministic synthetic `DEMO` fixtures and mocked `DatabricksRepository` / service responses. No live Databricks workspace queries have been executed.

## 1. Overview Page (`app/views/overview.py`)

### Service Sources & Metrics

| UI Element | Service Source | Rules & Honesty Guarantees |
| --- | --- | --- |
| `Data Mode` | `AppConfig.mode` | Strictly `DEMO` or `DATABRICKS`; never a UI toggle. |
| `Indexed Documents` | `AnalyticsService.get_analytics_report().total_documents` | Labeled synthetic in `DEMO` mode; `Unavailable` on query failure. |
| `Represented Sources` | `len(report.source_coverage)` | Count of sources returned by Gold `source_summary`. |
| `Batch Records` | `AnalyticsService.get_analytics_report().total_batches` | Distinct batch-level rows (`batch_record_id` grain). |
| `Pipeline Status` | `PipelineHealthService.get_health_report().run_status` | Never inferred from connectivity; `UNKNOWN` is not healthy. |
| `Latest Successful Ingestion` | `health_report.latest_successful_update` | `None` (`Unavailable`) if latest run failed or lacks a valid UTC timestamp; never inferred from earlier runs. |
| `Data-Quality Summary` | `report.data_quality` | Missing publication dates, extraction failures, Silver quarantine count, and latest Silver valid/total counts. |
| `Documents by Agency` / `Category` | `report.documents_by_agency` / `documents_by_category` | Charts rendered directly from service counts; real and synthetic cohorts keep separate denominators (`(Synthetic)` suffix when mixed). |
| `Document & Batch Extraction` | `report.document_extraction_status` / `batch_extraction_status` | Distribution tables from Gold summary queries. |
| `Publication Periods` | `report.documents_by_month` | Excludes missing-date documents explicitly and displays `dated_document_count` vs `excluded_missing_date_count`. |
| `Source Coverage` | `report.source_coverage` | Per-source counts, verification status, failures, and latest retrieval timestamp. |
| `Health Dimensions` | `health_report` | Separates `Application Health`, `Warehouse Connectivity`, and `Data Freshness`. |

### Partial Service Failures

`AnalyticsService` and `PipelineHealthService` calls run in independent `try / except` blocks. If one service fails, its panel renders `render_error_panel()` / `render_unavailable_state()` while the other service's data remains visible.

### Quick Batch-Number Entry Point

`overview_quick_batch_form` lets users enter an exact or partial batch number directly on Overview and invokes `open_batch_search(batch_query=...)`, pre-populating Batch Search and navigating cleanly to `Batch Search`.

---

## 2. Document Explorer (`app/views/document_explorer.py`)

### Supported Filters

All filters map directly to `DocumentSearchFilters` in [search.py](file:///d:/batchtrace-india/backend/services/search.py):

- `query`: Free-text matched independently per field (`title`, `agency`, `category`, `document_id`, `source_document_id`, `text_snippet`) — never concatenated across fields.
- `agency`, `category`, `source_id`
- `extraction_status` (`EXTRACTED`, `PARTIAL`, `OCR_PENDING`, `FAILED`, `EMPTY`, `UNSUPPORTED`)
- `document_status` (`ACCEPTED`, `QUARANTINED`, `REJECTED`)
- `published_from`, `published_to` (ISO `YYYY-MM-DD`)

### Pagination, Sorting & Reset

- Supported sort orders (`DOCUMENT_SORT_OPTIONS`): `document_id`, `publication_date_desc`, `publication_date_asc`, `title_asc`.
- Changing any filter, sort order, or page size (`filter_sig`) resets pagination offset (`bt_doc_offset`) to `0` and clears any cached CSV export payload.
- **Clear Filters** invokes `reset_document_filters()`, resetting filters, pagination, cached CSV, and dependent selected document state.
- **Previous Page** / **Next Page** preserve active filters and step by `limit`.

### Document Selection & Cross-Navigation

- Each result row provides **Open Details / Evidence**, passing the exact `doc.document_id` and `doc.snippet_source_page or 1` via `open_document_evidence()`.
- Each result row also provides **Search Batches in Doc**, invoking `open_batch_search(document_id=doc.document_id)` to filter Batch Search to that document.
- `prune_selected_document()` clears stale `bt_selected_document_id` values whenever the active result page no longer contains them.

---

## 3. Batch Search Entry Point (`app/views/batch_search.py`)

- Accessible directly from the sidebar, Overview's **Quick Batch-Number Lookup**, or Document Explorer's **Search Batches in Doc**.
- Uses `SearchService.search_batches()` with `BatchSearchFilters` (`batch_query`, `product_name`, `manufacturer`, `reporting_lab`, `alert_month`, `list_type`, `document_id`, `sort_by`).
- Ranks exact normalized batch matches before partial matches while preserving separate rows for identical batch numbers across different manufacturers or source documents.
- Opens evidence strictly by unique `batch_record_id` via `open_batch_evidence()`.

---

## 4. DEMO vs. DATABRICKS Handling & Unavailable States

- **DEMO mode:** Uses `DemoBatchTraceRepository` with explicit `DEMO MODE` + `SYNTHETIC DATA` banners and `DEMO_DATA_NOTICE`; never contacts Databricks.
- **DATABRICKS mode:** Uses `DatabricksRepository` via `ServiceBundle` with zero direct SQL in UI files and zero silent fallback to `DEMO`.
- Missing telemetry (`latest_successful_update`, `run_started_at`, `uptime_percentage`, `success_rate_percentage`, missing publication dates) remains `Unavailable` / `None` and is never fabricated.
