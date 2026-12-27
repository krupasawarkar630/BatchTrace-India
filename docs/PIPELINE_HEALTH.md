# BatchTrace India — Pipeline Health Service

> **Live Databricks execution status:** `NOT VERIFIED` — All health-reporting behavior is currently verified locally using deterministic synthetic `DEMO` fixtures and mocked `DatabricksRepository` tests. No live Databricks workspace checks have been executed.

## Overview

`backend/services/pipeline_health.py` provides `PipelineHealthService` and `create_pipeline_health_service()` on top of the repository layer (`DemoBatchTraceRepository` for `BATCHTRACE_MODE=DEMO`, `DatabricksRepository` for `BATCHTRACE_MODE=DATABRICKS`).

## Three Independent Health Dimensions

The service deliberately refuses to collapse operational state into a single misleading "Healthy" badge:

1. **Application Health (`application_health`)**
   - Reflects whether the local BatchTrace service layer initialized.
   - Always independent of Databricks connectivity and data freshness.
2. **Warehouse Connectivity (`warehouse_connectivity`)**
   - In `DEMO` mode: `DEMO_ONLY` (Databricks is never contacted).
   - In `DATABRICKS` mode: executes a real bounded read-only `SELECT 1 AS ok` diagnostic probe via `check_warehouse_connectivity()`.
   - Never inferred from credentials, environment configuration, or local app health.
   - Error classifications: `PERMISSION_DENIED`, `TIMEOUT`, `UNAVAILABLE`, `ERROR`, or `UNKNOWN`.
3. **Data Freshness (`data_freshness`)**
   - Derived solely from valid timestamps returned by `pipeline_health.data_freshness_at` (parsed via `ingestion.silver._parse_utc_timestamp()`).
   - Never inferred from successful warehouse connectivity.
   - Status values: `AVAILABLE` (`DATABRICKS` with valid timestamp), `AVAILABLE_SYNTHETIC` (`DEMO` with valid timestamp), or `UNKNOWN` (missing/invalid timestamp).

## Gold View Availability

Each view in `GOLD_VIEWS` is checked individually via `check_gold_table_availability(view_name)`:

- `document_search`
- `batch_search`
- `agency_summary`
- `category_summary`
- `pipeline_health`
- `source_summary`

### Security

- `check_gold_table_availability()` validates `view_name` against a strict allowlist before resolving the qualified Gold view identifier. Unsupported view names raise `RepositoryConfigError`.

### States

| Status | Meaning |
| --- | --- |
| `POPULATED` | View exists and returns at least 1 row (`SELECT 1 AS present FROM <view> LIMIT 1`). |
| `EMPTY` | View exists and returns 0 rows. Explicitly noted as **not** proof of a healthy pipeline. |
| `MISSING` | View raised `TableNotFoundError` in the configured Gold schema. |
| `ERROR` | Check raised another `RepositoryError` (e.g., timeout, permission denied, warehouse unavailable). |

## Partial-Failure Resilience

Individual checks are isolated in separate `try / except RepositoryError` blocks and recorded in `PipelineHealthReport.checks` (`CheckOutcome`):

- A failing `get_pipeline_status()` call does not prevent `source_freshness` or `gold_tables` checks from running.
- A failing `get_analytics()` call does not hide connectivity or pipeline status results.
- A failing Gold view check records `status="ERROR"` and `succeeded=False` without aborting checks for remaining views.
- No failed check is ever reported as healthy or succeeded.

## Unavailable Telemetry Fields

The current Bronze, Silver, and Gold schemas do **not** record the following fields, so `PipelineHealthService` declares them explicitly in `UNAVAILABLE_TELEMETRY_FIELDS` and never fabricates values:

- `run_started_at` — Always `None` (current schemas record completion/ingestion timestamps only: `bronze_ingested_at` and `processed_at`).
- `uptime_percentage` — Not tracked.
- `success_rate_percentage` — Not tracked.

### `latest_successful_update` Limitation

The Gold `pipeline_health` view tracks only the **latest** pipeline run. Therefore:

- If `silver_latest_status` is `"COMPLETED"` or `"DEMO_SYNTHETIC"` and `silver_latest_processed_at` parses as a valid UTC timestamp, `latest_successful_update` is set to `silver_latest_processed_at`.
- If the latest run failed, is unknown, or lacks a valid timestamp, `latest_successful_update` is `None` rather than guessing an earlier run timestamp.

## Run Metrics Precedence

- `run_status`: Uses `silver_latest_status` when `silver_latest_run_id` is present; otherwise falls back to `bronze_latest_status` when `bronze_latest_run_id` is present; otherwise `"UNKNOWN"`.
- `input_count`, `accepted_count`, `rejected_count`, `duplicate_count`: Prefer Silver counts (`silver_total`, `silver_valid`, `silver_invalid`, `silver_duplicates`) when populated; otherwise use Bronze counts (`bronze_discovered`, `bronze_accepted`, `bronze_rejected`, `bronze_duplicates`).

## Mode Separation

- `create_pipeline_health_service(config)` binds strictly to `config.mode`:
  - `AppMode.DEMO` -> `DemoBatchTraceRepository` (`is_synthetic=True`, `demo_notice=DEMO_DATA_NOTICE`).
  - `AppMode.DATABRICKS` -> `DatabricksRepository` (`is_synthetic=False`, `demo_notice=None`).
- Missing Databricks settings raise `RepositoryConfigError` immediately — no fallback to `DEMO`.
