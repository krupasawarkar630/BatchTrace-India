# BatchTrace India — Safe CSV Export Service

**Live Databricks verification status:** **`NOT YET VERIFIED`**
Implemented in [`backend/services/export.py`](../backend/services/export.py). Tested against `DemoBatchTraceRepository` and mocked `DatabricksRepository` calls only.

---

## 1. Architecture

```text
Streamlit UI (Prompts 16–18)
     ↓
backend/services/export.py (ExportService / create_export_service)
     ↓
backend/services/search.py (SearchService — reused directly)
     ↓
DEMO / DATABRICKS Repository
```

`ExportService` reuses `SearchService` for all filtering, validation, sorting, and mode separation. It never reimplements filter logic and never falls back from `DATABRICKS` to `DEMO`.

---

## 2. CSV Safety & Formula-Injection Protection

- Uses Python's standard `csv.writer` (`dialect="excel"`, UTF-8, `lineterminator="\n"`).
- Correctly quotes commas, double quotes, and newlines.
- **`sanitize_csv_cell()`** is applied consistently to **both headers and data cells**:
  - Prefixes a leading single quote (`'`) to any cell starting with `=`, `+`, `-`, `@`, tab (`\t`), or carriage return (`\r`).
  - Also skips leading whitespace, Unicode BOM (`\ufeff`), and ASCII control characters (`ord(ch) < 32` or `ord(ch) == 127`) when checking for `=`, `+`, `-`, or `@`, neutralizing combined invisible/whitespace prefixes before formulas.
  - Stored repository/database values are **never mutated** — sanitization applies solely to the exported CSV representation.
- No secrets, tokens, connection strings, environment variables, or debug tracebacks are ever exported.

---

## 3. Bounded Row Limits & Truncation

- Default limit: `DEFAULT_MAX_EXPORT_ROWS = 500`.
- Hard maximum: `HARD_MAX_EXPORT_ROWS = 5000` (booleans, `<= 0`, and values above `5000` raise `RepositoryConfigError`).
- Fetches paginated batches via `SearchService` using `MAX_PAGE_SIZE = 100`.
- If matching records exceed `max_rows`, `truncated = True` and `status_message` explicitly reports the exported count vs `total_matching_count` — a partial export is **never** presented as complete.
- Supports optional `selected_document_ids` / `selected_batch_record_ids` restricted strictly within the active filter query. For explicit selected-ID exports, `truncated = True` only when an additional **matching selected** record exceeds `max_rows` (never triggered merely because total unfiltered/general search hits exceed `max_rows`).

---

## 4. Exported Columns

- **Document exports (`DOCUMENT_EXPORT_COLUMNS`):** `data_mode`, `is_synthetic`, `document_id`, `source_document_id`, `source_id`, `title`, `agency`, `category`, `publication_date`, `source_url`, `retrieved_at`, `original_filename`, `file_hash`, `file_type`, `extraction_status`, `document_status`, `page_count`, `batch_record_count`, `text_snippet`, `snippet_source_page`, `content_origin`, `data_freshness_at`.
- **Batch exports (`BATCH_EXPORT_COLUMNS`):** `data_mode`, `is_synthetic`, `batch_record_id`, `product_name`, `batch_number_original`, `batch_number_normalized`, `manufacturer`, `manufacturing_date`, `expiry_date`, `failure_reason`, `reporting_lab`, `alert_month`, `list_type`, `document_id`, `original_document_id`, `source_id`, `source_url`, `original_filename`, `document_title`, `document_agency`, `page_number`, `continued_on_pages`, `extraction_status`, `original_extracted_row`, `content_origin`, `data_freshness_at`, `match_rank`.

---

## 5. Known Limitations

- **Live Databricks export remains `NOT VERIFIED`.**
- Gold `batch_search` does not store `retrieved_at` per row; batch exports include `data_freshness_at` (document exports include `retrieved_at` directly).
- Exports do not include full multi-page extracted text (bounded `text_snippet` and `original_extracted_row` only).
- Formula neutralization uses standard single-quote prefixing, which prevents execution in common spreadsheet tools without altering stored data.
