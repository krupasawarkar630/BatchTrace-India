# BatchTrace India — Analytics Service

> **Live Databricks execution status:** `NOT VERIFIED` — All analytics behavior is currently verified locally using deterministic synthetic `DEMO` fixtures and mocked `DatabricksRepository` tests. No live Databricks workspace queries have been executed.

## Overview

`backend/services/analytics.py` provides `AnalyticsService` and `create_analytics_service()` on top of the repository layer (`DemoBatchTraceRepository` for `BATCHTRACE_MODE=DEMO`, `DatabricksRepository` for `BATCHTRACE_MODE=DATABRICKS`).

The service keeps business logic out of Streamlit UI components, enforces strict runtime-mode separation (no silent fallback between `DEMO` and `DATABRICKS`), and never fabricates metrics or blends synthetic and real denominators.

## Source Gold Views

| Metric Area | Repository Method | Databricks Gold View |
| --- | --- | --- |
| Documents by agency | `get_analytics()` | `agency_summary` |
| Documents by category | `get_analytics()` | `category_summary` |
| Documents by publication month/year | `get_analytics()` | `agency_summary` (`time_period != 'UNKNOWN'`) |
| Source coverage | `get_analytics()` | `source_summary` |
| Document extraction-status distribution | `get_extraction_status_distributions()` | `document_search` (`GROUP BY extraction_status, is_synthetic`) |
| Batch extraction-status distribution | `get_extraction_status_distributions()` | `batch_search` (`GROUP BY extraction_status, is_synthetic`) |
| Data-quality summary | `get_analytics()` + `get_pipeline_status()` | `agency_summary`, `source_summary`, `pipeline_health` |

## Metric Definitions and Aggregation Rules

### Reconciled Distributions (`MetricItem`)

Each distribution entry exposes:

- `label`: Agency name, category name, `YYYY-MM` period, or extraction status.
- `count`: Sum of records matching `(label, is_synthetic)`.
- `denominator`: Total records with the **same `is_synthetic` flag**.
- `percentage`: `round((count / denominator) * 100.0, 2)`, or `None` when `denominator <= 0` (never divides by zero).
- `is_synthetic`: Boolean flag kept per row so synthetic demo rows and real regulatory rows are never blended inside a single percentage denominator.
- `data_mode`: Active runtime mode (`DEMO` or `DATABRICKS`).
- `time_period`: Populated for `documents_by_month` entries (`YYYY-MM`); `None` otherwise.
- `availability`: Defaults to `"AVAILABLE"`.

### Publication Month/Year Trend

- Aggregated from `agency_summary` rows where `time_period` is non-empty and not `"UNKNOWN"`.
- Rows with missing/unavailable publication dates (`time_period == "UNKNOWN"`) are **excluded** from `documents_by_month`.
- Reconciliation is preserved explicitly on `AnalyticsReport`:
  - `dated_document_count + excluded_missing_date_count == total_documents`
  - Percentages in `documents_by_month` use only `dated_document_count` (per `is_synthetic` cohort) as their denominator.

### Source Coverage

- Passed through directly from `source_summary` (`SourceSummaryRow`), preserving `source_id`, `is_synthetic`, `document_count`, `page_count`, `batch_record_count`, `missing_date_count`, `extraction_failure_count`, `latest_retrieved_at`, `latest_publication_date`, `source_verification_status`, and `data_freshness_at`.

### Extraction-Status Distributions

- Computed independently for documents (`document_search`) and batches (`batch_search`).
- In `DatabricksRepository`, aggregation runs server-side with `GROUP BY COALESCE(extraction_status, 'UNKNOWN'), is_synthetic` and is bounded by `MAX_ANALYTICS_ROWS`.
- In `MockBatchTraceRepository` / `DemoBatchTraceRepository`, counts are aggregated from the exact in-memory document and batch records.

### Data-Quality Summary (`DataQualitySummary`)

| Field | Source |
| --- | --- |
| `total_documents` | Sum of `agency_summary.document_count` |
| `missing_publication_date_count` | Sum of `agency_summary.missing_date_count` |
| `missing_date_percentage` | `_safe_pct(missing_publication_date_count, total_documents)` |
| `extraction_failure_count` | Sum of `source_summary.extraction_failure_count` |
| `extraction_failure_percentage` | `_safe_pct(extraction_failure_count, total_documents)` |
| `latest_silver_total` / `valid` / `invalid` / `duplicates` | `pipeline_health` |
| `latest_silver_missing_source_url` | `pipeline_health.silver_missing_source_url` |
| `latest_silver_batch_extraction_failures` | `pipeline_health.silver_batch_extraction_failures` |
| `silver_quarantine_count` / `silver_latest_run_quarantine_count` | `pipeline_health` |
| `availability` | `"AVAILABLE"` when `total_documents > 0`, else `"EMPTY"` |

Note: `missing_date_percentage` and `extraction_failure_percentage` use `total_documents` across the active report. If a single `DATABRICKS` Gold schema ever mixes real and synthetic rows, per-cohort percentages in the distribution lists remain strictly separated by `is_synthetic`.

## Freshness and Labeling

- `data_freshness_at` selects the chronologically latest valid UTC timestamp across `pipeline_health.data_freshness_at`, `agency_summary`, `category_summary`, and `source_summary` using `ingestion.silver._parse_utc_timestamp()`. Returns `None` when no valid timestamp is present.
- `indexed_scope_notice` carries `INDEXED_SOURCE_NOTICE` clarifying that counts reflect indexed documents only, not the entire pharmaceutical market or medicine safety status.
- `demo_notice` carries `DEMO_DATA_NOTICE` whenever `contains_synthetic` is `True` (and is always set in `DEMO` mode).

## Mode Separation

- `create_analytics_service(config)` creates:
  - `DemoBatchTraceRepository` when `config.mode is AppMode.DEMO`.
  - `DatabricksRepository` (via `settings_from_env()`) when `config.mode is AppMode.DATABRICKS`.
- Missing or invalid Databricks settings raise `RepositoryConfigError` immediately — no fallback to `DEMO`.
- `DEMO` mode never contacts Databricks.
