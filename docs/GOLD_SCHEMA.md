# BatchTrace India — Gold Analytics Layer Schema

**Live Databricks execution status:** **`NOT YET VERIFIED`**
Local pure-Python builder is implemented and unit-tested in [`ingestion/gold.py`](../ingestion/gold.py). Parameterized Databricks SQL views live in [`databricks/gold_views.sql`](../databricks/gold_views.sql) and have **not** yet been executed against a live Databricks Free Edition workspace or SQL Warehouse.

> **Important Safety Disclaimers:**
> - BatchTrace India is a regulatory document intelligence platform — **not** a medicine-safety decision engine.
> - Absence of a record in `document_search` or `batch_search` **never** proves a medicine is safe, approved, or non-existent.
> - Results cover **indexed sources only**.
> - Synthetic/demo records carry `is_synthetic = true` and are kept **explicitly separate** from real records in all summary views.

---

## 1. Information-Layer Tags (`content_origin`)

| Tag | Meaning |
| --- | --- |
| `normalized_metadata` | Silver document-level metadata (nullable fields never fabricated) |
| `machine_extracted_text` | Silver page-level extracted text (`silver_pages`, kept out of list views) |
| `machine_extracted_table` | Silver batch-level extracted row (`silver_batches`) |
| `gold_search_projection` | Bounded document search projection (`document_search`) |
| `gold_batch_projection` | Separate batch search projection (`batch_search`) |
| `aggregated_analytics` | Summary counts derived strictly from validated Silver records |

---

## 2. Gold Views — Grain, Keys & Expected Schemas

### 2.1 `document_search`
- **Grain:** 1 row per unique canonical `document_id` (defensively deduplicated by `file_hash` so duplicates are never counted twice).
- **Primary key:** `document_id`
- **Snippet rule:** Bounded to `max_snippet_chars` (default `300`) from the first non-empty page in `silver_pages` ordered by `(page_number, page_id)`. Full page text stays in `silver_pages`.
- **Key columns:** `document_id`, `source_document_id`, `source_id`, `title`, `agency`, `category`, `publication_date`, `publication_period` (`YYYY-MM` or `'UNKNOWN'`), `source_url`, `retrieved_at`, `original_filename`, `file_hash`, `file_type`, `extraction_status`, `document_status`, `page_count`, `batch_record_count`, `text_snippet`, `snippet_truncated`, `snippet_source_page`, `content_origin`, `is_synthetic`, `data_freshness_at`.

### 2.2 `batch_search`
- **Grain:** 1 row per unique `batch_record_id` (strictly separate from `document_search`).
- **Primary key:** `batch_record_id` (**never** `batch_number_normalized` alone — different manufacturers can share a batch number).
- **Required display context:** `product_name`, `manufacturer`, `batch_number_original`, `batch_number_normalized`, `document_id` (plus `original_document_id`), `source_url`, `original_filename`, and exact 1-based `page_number`.
- **Full columns:** `batch_record_id`, `product_name`, `batch_number_original`, `batch_number_normalized`, `manufacturer`, `manufacturing_date`, `expiry_date`, `failure_reason`, `reporting_lab`, `alert_month`, `list_type`, `document_id`, `original_document_id`, `source_id`, `source_url`, `original_filename`, `document_title`, `document_agency`, `page_number`, `continued_on_pages`, `extraction_status`, `original_extracted_row`, `content_origin`, `is_synthetic`, `data_freshness_at`.

### 2.3 `agency_summary`
- **Grain:** 1 row per `(agency, time_period, is_synthetic)`.
- **Missing metadata:** Null `agency` maps to `'UNSPECIFIED'`; null `publication_date` maps to `time_period = 'UNKNOWN'` and increments `missing_date_count`.
- **Columns:** `agency`, `time_period`, `is_synthetic`, `document_count`, `page_count`, `batch_record_count`, `missing_date_count`, `content_origin`, `data_freshness_at`.

### 2.4 `category_summary`
- **Grain:** 1 row per `(category, time_period, is_synthetic)`.
- **Missing metadata:** Null `category` maps to `'UNSPECIFIED'`; null `publication_date` maps to `time_period = 'UNKNOWN'`.
- **Columns:** `category`, `time_period`, `is_synthetic`, `document_count`, `page_count`, `batch_record_count`, `missing_date_count`, `content_origin`, `data_freshness_at`.

### 2.5 `pipeline_health`
- **Grain:** 1 row representing the latest Bronze run (`bronze_pipeline_runs`) and latest Silver run (`silver_quality_metrics`), plus total `silver_quarantine` count.
- **Honesty rule:** When no run exists, numeric counts are `NULL` and statuses are `'UNKNOWN'` — never fabricated as healthy.
- **Columns:** `bronze_latest_run_id`, `bronze_latest_ingested_at`, `bronze_latest_status`, `bronze_discovered`, `bronze_accepted`, `bronze_duplicates`, `bronze_rejected`, `silver_latest_run_id`, `silver_latest_processed_at`, `silver_latest_status`, `silver_total`, `silver_valid`, `silver_invalid`, `silver_duplicates`, `silver_missing_source_url`, `silver_missing_date`, `silver_missing_date_valid_docs`, `silver_extraction_failures`, `silver_document_extraction_failures`, `silver_page_extraction_failures`, `silver_batch_extraction_failures`, `silver_quarantine_count`, `silver_latest_run_quarantine_count`, `silver_submitted_documents`, `silver_inserted_documents`, `silver_submitted_batches`, `silver_inserted_batches`, `data_freshness_at`.

### 2.6 `source_summary`
- **Grain:** 1 row per `(source_id, is_synthetic)`.
- **Columns:** `source_id`, `is_synthetic`, `document_count`, `page_count`, `batch_record_count`, `missing_date_count`, `extraction_failure_count`, `latest_retrieved_at`, `latest_publication_date`, `source_verification_status` (single status, `'MIXED'`, or `NULL`), `content_origin`, `data_freshness_at`.

---

## 3. Running `databricks/gold_views.sql` (After Live Silver Verification)

1. Validate template identifiers strictly against `^[A-Za-z_][A-Za-z0-9_]*$`:
   - `${catalog}`, `${schema_bronze}`, `${schema_silver}`, `${schema_gold}`
   - `${max_snippet_chars}` (positive integer, default `300`)
2. Never substitute untrusted user input for identifier placeholders.
3. For batch-number queries against `batch_search`, bind user input via Databricks SQL named parameter `:batch_query` (never string interpolation).

---

## 4. Known Limitations & Freshness Rules

- SQL views in `databricks/gold_views.sql` are statically checked only (`NOT YET VERIFIED` in a live Databricks SQL Warehouse).
- When no real data or run timestamps exist, `data_freshness_at` is `null` (never fabricated as wall-clock `now()`). Build execution time is exposed separately as `built_at` on `GoldBuildResult`.
- SQL freshness CTEs and `source_summary.latest_retrieved_at` compare timestamps chronologically via `TRY_TO_TIMESTAMP()` + `MAX_BY()` (with `MAX()` fallback only when all timestamps are unparseable). Timestamp sentinel literals assume a UTC SQL Warehouse session.
- `pipeline_health.silver_quarantine_count` counts all historical rows in `silver_quarantine`, whereas `silver_latest_run_quarantine_count` counts quarantine rows belonging to `silver_latest_run_id` (`null` when no Silver run exists).
- `source_summary.doc_ver` and `batch_search` both join against canonical deduplicated documents so dropped duplicate-`file_hash` rows cannot alter `source_verification_status` or multiply counts.
- `GoldReconciliation` verifies canonical Silver document count, canonical Silver batch count, unique Silver page count vs summed `document_search.page_count`, and batch totals across `agency_summary`, `category_summary`, and `source_summary`. Orphan pages or orphan batches set `all_reconciled = false`.
