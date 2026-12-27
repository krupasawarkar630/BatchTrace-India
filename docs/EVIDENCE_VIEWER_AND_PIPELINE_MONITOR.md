# BatchTrace India — Evidence Viewer, Analytics, Export & Pipeline Monitor

> **Live Databricks execution status:** `NOT VERIFIED` — All views and services have been verified locally using deterministic synthetic `DEMO` fixtures and mocked `DatabricksRepository` responses. No live Databricks workspace queries have been executed.

## 1. Document Evidence Presentation (`app/views/document_details.py`)

- Integrated strictly with `EvidenceService` (`get_document_details`, `get_page_evidence`, `get_batch_evidence`) and `SearchService.search_batches` (for linked batch records).
- Displays normalized document metadata (`document_id`, `source_document_id`, `title`, `agency`, `category`, `publication_date`, `source_id`, `retrieved_at`, `file_type`, `file_hash`, `page_count`, `batch_record_count`).
- Distinguishes clearly between:
  - **Original Source Information** (URL, verification status, original filename).
  - **Normalized Document / Batch Metadata** (structured fields).
  - **Machine-Extracted Page Text / Extracted Table Row** (accompanied by `EXTRACTED_TEXT_DISCLAIMER`).
- **No fabricated summaries or findings:** Generated summaries are not displayed.

### Page-Level Provenance

- Uses exact 1-based page numbers (`page_number >= 1`).
- Provides **Previous Page** / **Next Page** controls bounded by `doc.page_count` when available, plus direct page lookup.
- Missing or unindexed pages display an explicit unavailable panel (`Page X unavailable`) rather than substituting another page or inventing text.

### Source Verification Labels

| URL State | Rendered Badge / Panel |
| --- | --- |
| `SourceLinkStatus.VALID` + in verified host register | `OFFICIAL HOST CONFIRMED` |
| `SourceLinkStatus.VALID` + `example.invalid` (or subdomain) | `RESERVED DEMO HOST (UNVERIFIED)` |
| `SourceLinkStatus.VALID` + unconfirmed host | `UNVERIFIED SOURCE HOST` (never presented as confirmed official) |
| `SourceLinkStatus.MISSING` | `Original source URL unavailable` |
| `SourceLinkStatus.INVALID` | `Recorded source URL rejected` (link not rendered) |

---

## 2. Batch Evidence Presentation

- Always resolves batch evidence by unique `batch_record_id` — never by batch number alone.
- Displays `batch_record_id`, `product_name`, `batch_number_original`, `batch_number_normalized`, `manufacturer`, `manufacturing_date`, `expiry_date`, `Source-Stated Failure Reason`, `reporting_lab`, `alert_month`, `list_type`, and exact `page_number` (plus `continued_on_pages` when present).
- Missing optional fields display as `Unavailable`.
- Displays the machine-extracted `original_extracted_row` and linked source page text, with **View Full Document Details** to jump back to the parent document.

---

## 3. Analytics Service Integration (`app/views/analytics_page.py`)

- Consumes `AnalyticsService.get_analytics_report()` exclusively (zero SQL or aggregation logic in UI code).
- Displays `Documents by Agency`, `Documents by Category`, `Documents by Publication Month / Year`, `Document Extraction Status`, `Batch Extraction Status`, `Source Coverage`, and `Data-Quality Summary`.
- Excludes missing publication dates (`time_period == "UNKNOWN"`) from time trends and explicitly discloses `dated_document_count` vs `excluded_missing_date_count`.
- Keeps real (`is_synthetic=False`) and synthetic (`is_synthetic=True`) denominators separate; when both appear in a single chart, synthetic labels are suffixed `(Synthetic)` to prevent cohort blending.

---

## 4. Pipeline-Health Dimensions (`app/views/pipeline_monitor.py`)

Consumes `PipelineHealthService.get_health_report()` exclusively:

1. **Application Health** — Local service layer readiness (independent of warehouse connectivity).
2. **Warehouse Connectivity** — `DEMO_ONLY` in `DEMO` mode; `SELECT 1` diagnostic result in `DATABRICKS` mode (`CONNECTED`, `UNAVAILABLE`, `PERMISSION_DENIED`, `TIMEOUT`, `ERROR`, `UNKNOWN`).
3. **Data Freshness** — Derived solely from valid UTC timestamps (`AVAILABLE`, `AVAILABLE_SYNTHETIC`, `UNKNOWN`).

Also displays `Latest Ingestion Run` telemetry, `Gold View Availability` (`POPULATED`, `EMPTY`, `MISSING`, `ERROR`), `Source Freshness`, `Individual Check Outcomes`, and `UNAVAILABLE_TELEMETRY_FIELDS` (`run_started_at`, `uptime_percentage`, `success_rate_percentage`). Empty tables and unknown states are never labeled healthy.

---

## 5. CSV Export (`app/views/document_explorer.py`, `app/views/batch_search.py`)

- Delegates strictly to `ExportService.export_documents()` and `ExportService.export_batches()`.
- Produces UTF-8 CSVs with spreadsheet formula-injection neutralization (`sanitize_csv_cell`), bounded row limits (`DEFAULT_MAX_EXPORT_ROWS = 500`, `HARD_MAX_EXPORT_ROWS = 5000`), and explicit truncation notices.
- Cached CSV payloads are cleared automatically whenever `filter_sig` changes or filters are reset.

---

## 6. DEMO vs. DATABRICKS Behavior

- **DEMO mode:** Deterministic synthetic fixtures, explicit `DEMO MODE` + `SYNTHETIC DATA` banners, zero Databricks calls.
- **DATABRICKS mode:** Uses `DatabricksRepository` through backend services; never falls back silently to `DEMO`; displays honest unavailable/error panels without exposing secrets or stack traces.
