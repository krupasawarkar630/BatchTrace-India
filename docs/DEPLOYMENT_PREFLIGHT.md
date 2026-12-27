# BatchTrace India — Databricks Apps Deployment Preflight

**Preflight Date:** 2026-12-27
**Deployment authorization:** NOT GRANTED

> **Important:** This preflight is read-only and local. No Databricks App was created, no files were uploaded, and no workspace resources or permissions were modified.

## 1. Preflight Verification Table

| Requirement | Expected State | Actual Observed State | Evidence | Status | Owner Action Required |
| --- | --- | --- | --- | --- | --- |
| Local test suite (`pytest -q`) | All local unit, integration, E2E, and UI tests pass; live test skipped | All local tests pass; 1 `@pytest.mark.live_databricks` skipped | Executed `.\.venv\Scripts\python.exe -m pytest -q` | `PASS` | None |
| Python version & dependencies | Python 3.11+, `pip check` clean, `compileall` clean | Python `3.12.10`, `pip check` clean, `compileall` exit `0` | Verified locally in `.venv` | `PASS` | None |
| `app.yaml` configuration | Valid Databricks Apps YAML running `streamlit run app/main.py` with no secrets | Created in repo root (`BATCHTRACE_MODE=DATABRICKS`, `oauth-m2m`, `valueFrom: sql-warehouse`) | Inspected `app.yaml`; `PyYAML` not installed in `.venv` | `PASS` | None (optional: `PyYAML` check if desired) |
| `DATABRICKS_WAREHOUSE_ID` → `http_path` compatibility | Derives `/sql/1.0/warehouses/<id>` when `DATABRICKS_HTTP_PATH` is unset | Fixed in `backend/core/config.py` (`_resolve_http_path`) with regression tests | `tests/unit/test_config.py`, `tests/unit/test_databricks_repository.py` | `PASS` | None |
| No secrets in tracked/untracked repo files | Zero tokens, PATs, or `.env` committed | Secret-pattern scan clean; `.env` does not exist; `docs/PROMPTS.md` gitignored | Secret scan & `git check-ignore -v docs/PROMPTS.md` | `PASS` | None |
| `DEMO` / `DATABRICKS` mode separation | Zero silent fallback from `DATABRICKS` to `DEMO` | Enforced in `config.py`, services, and UI | `tests/unit/test_ui.py`, `tests/integration/test_full_integration.py` | `PASS` | None |
| Databricks CLI & workspace authentication | Databricks CLI v0.205+ installed & authenticated | `databricks` CLI not installed; `~/.databrickscfg` & `.env` absent | `Get-Command databricks`, `Test-Path` | `BLOCKED` | Install Databricks CLI and run `databricks auth login --host <workspace-url>` |
| Existing Free Edition workspace & SQL Warehouse | 1 Serverless SQL Warehouse (`2X-Small`) running/available | Not inspected (no workspace auth) | No live session | `NOT VERIFIED` | Confirm existing SQL Warehouse ID (`databricks warehouses list`) |
| Unity Catalog & deployed Bronze/Silver/Gold objects | Catalog, `silver.silver_pages`, and 6 `gold.*` views deployed | Not inspected (no workspace auth) | No live session | `NOT VERIFIED` | Deploy `bronze_ingestion.py`, `silver_transformation.py`, `gold_views.sql` |
| Databricks Apps availability & quota | Apps enabled, fewer than 3 existing apps | Not inspected (no workspace auth) | No live session | `NOT VERIFIED` | Confirm Apps availability in Compute → Apps |
| App Service Principal & least-privilege grants | `CAN_USE` on SQL Warehouse; `USE CATALOG`, `USE SCHEMA`, `SELECT` on 6 Gold views + `silver_pages` | Not granted (deployment not authorized) | Owner gate active | `BLOCKED` | Grant least-privilege permissions after app creation |

## 2. Pre-Deployment Resource Checklist (Least Privilege)

- **Databricks App name:** e.g. `batchtrace-india` (only after owner approval).
- **Application source directory:** Workspace folder synced from repo root (`app.yaml`, `requirements.txt`, `app/`, `backend/`, `ingestion/`, `.streamlit/config.toml`).
- **SQL Warehouse resource:** Existing Free Edition Serverless SQL Warehouse (`2X-Small`), bound as `sql-warehouse` (`CAN_USE`).
- **Unity Catalog privileges for App Service Principal:**
  - `USE CATALOG` on `<catalog>`
  - `USE SCHEMA` on `<catalog>.<schema_gold>` and `<catalog>.<schema_silver>`
  - `SELECT` on Gold views: `document_search`, `batch_search`, `agency_summary`, `category_summary`, `pipeline_health`, `source_summary`
  - `SELECT` on Silver table: `silver_pages`
- **Non-secret environment variables in App config:**
  - `BATCHTRACE_MODE=DATABRICKS` (in `app.yaml`)
  - `DATABRICKS_AUTH_TYPE=oauth-m2m` (in `app.yaml`)
  - `DATABRICKS_WAREHOUSE_ID` (`valueFrom: sql-warehouse` in `app.yaml`)
  - `DATABRICKS_CATALOG`, `DATABRICKS_SCHEMA_SILVER`, `DATABRICKS_SCHEMA_GOLD` (if non-default)
  - `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET` (injected automatically by Databricks Apps runtime)
