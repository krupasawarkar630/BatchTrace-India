# BatchTrace India — Integration Gaps & Readiness Report

> **Live Databricks integration:** `NOT VERIFIED` — No live Databricks workspace execution, catalog/schema creation, or SQL Warehouse connection has been performed.

## 1. Code Defects (Resolved During Prompt 19 Audit)

- **Transient read retry:** `DatabricksRepository._fetch_all()` previously executed each read query once with no retry on transient `WarehouseUnavailableError` / `ConnectionTimeoutError` (e.g., serverless SQL Warehouse cold-start hiccup). Added bounded retry (`DEFAULT_READ_MAX_ATTEMPTS = 2`, `DEFAULT_RETRY_BACKOFF_SECONDS = 0.25`) strictly for idempotent read queries and strictly limited to `WarehouseUnavailableError` and `ConnectionTimeoutError`. Authentication, permission, malformed SQL, missing-table, configuration, and `QueryTimeoutError` failures are never retried.
- **No remaining known code-level integration defects** across UI → Services → Repositories → Gold/Silver object contracts. All six Gold views (`document_search`, `batch_search`, `agency_summary`, `category_summary`, `pipeline_health`, `source_summary`) and Silver table (`silver_pages`) referenced by `DatabricksRepository` match `databricks/gold_views.sql` and `databricks/silver_transformation.py`.

## 2. Configuration Requirements (Before Live Databricks Execution)

1. Set `BATCHTRACE_MODE=DATABRICKS`.
2. Provide valid `DATABRICKS_HOST` and `DATABRICKS_HTTP_PATH` for an active SQL Warehouse.
3. Configure `DATABRICKS_CATALOG`, `DATABRICKS_SCHEMA_BRONZE`, `DATABRICKS_SCHEMA_SILVER`, and `DATABRICKS_SCHEMA_GOLD` (defaults: `batchtrace_dev`, `bronze`, `silver`, `gold`).
4. Configure supported authentication (`DATABRICKS_AUTH_TYPE`: `oauth-u2m` [recommended local], `oauth-m2m`, or `pat`).
5. Ensure the executing identity has `USE CATALOG`, `USE SCHEMA`, and `SELECT` privileges on the Gold views and `silver_pages`.

## 3. Live Workspace Verification Requirements (Currently `NOT VERIFIED`)

- Execute `databricks/bronze_ingestion.py`, `databricks/silver_transformation.py`, and `databricks/gold_views.sql` in the target Databricks Free Edition workspace.
- Run `python -m backend.repositories.databricks` against the live warehouse and confirm `Databricks Connectivity: VERIFIED`.
- Verify `Pipeline Monitor` reports `CONNECTED` and inspects actual `POPULATED`/`EMPTY` Gold views.
- Confirm `STATEMENT_TIMEOUT` session configuration is accepted by the target SQL Warehouse compute tier.

## 4. Known Limitations & Optional Future Improvements

- **Unavailable telemetry fields:** `run_started_at`, `uptime_percentage`, and `success_rate_percentage` are not recorded in current Bronze/Silver/Gold schemas and are disclosed honestly via `UNAVAILABLE_TELEMETRY_FIELDS`.
- **Single-run history in Gold `pipeline_health`:** `latest_successful_update` is `None` when the latest Silver run failed, because `pipeline_health` tracks only the latest run.
- **No `st.cache_data` / `st.cache_resource`:** UI pages execute fresh service calls per rerun and store only bounded UI state (`bt_*` session keys, CSV payloads invalidated on filter change). If latency optimization is needed after live Databricks benchmarking, TTL-bounded `st.cache_data` keyed on mode + filter signature (never caching credentials) can be added cleanly.
- **Verified official host register:** `validate_source_url()` defaults `is_official_source_confirmed=False` until a curated official-host allowlist is wired from the verified source register.
