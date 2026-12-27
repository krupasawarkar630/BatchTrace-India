# BatchTrace India — Databricks Deployment Capability Audit

**Review Date:** 2026-12-27

**Official Documentation Reviewed:**
- Databricks Apps Overview & Configuration: https://docs.databricks.com/aws/en/dev-tools/databricks-apps/
- Databricks Free Edition Limitations: https://docs.databricks.com/aws/en/getting-started/free-edition-limitations

> **Workspace Inspection Result:** Stopped after read-only local check. The `databricks` CLI is not installed on this machine, `.env` is absent, and `~/.databrickscfg` is absent. No live workspace connection or authentication was available or attempted. All workspace-specific observations are recorded honestly as `NOT_CHECKED`.

## Capability Matrix

| Capability | Official Documentation Support | Observed Workspace Availability | Evidence | Status | Remaining Action |
| --- | --- | --- | --- | --- | --- |
| Databricks CLI installed & authenticated | `SUPPORTED` (Databricks CLI v0.205+ for Apps) | Not installed locally; no `~/.databrickscfg` or `.env` | `Get-Command databricks` returned nothing; `Test-Path .env` & `.databrickscfg` returned `False` | `NOT_CHECKED` | Install Databricks CLI and authenticate with `databricks auth login` outside repo |
| Workspace identity & edition | `SUPPORTED` (Free Edition available) | Not inspected (no local auth) | No live workspace session | `NOT_CHECKED` | Run `databricks current-user me` after CLI login |
| Databricks Apps availability & quota | `SUPPORTED` (Free Edition allows up to 3 apps, 24h auto-stop) | Not inspected | Official Free Edition docs | `NOT_CHECKED` | Confirm Apps menu / `databricks apps list` in target workspace |
| App creation permissions | `SUPPORTED` (Workspace user permissions) | Not inspected | No live workspace session | `NOT_CHECKED` | Verify user can open Compute -> Apps -> Create App |
| Serverless SQL Warehouse (2X-Small) | `SUPPORTED` (Free Edition allows 1 SQL Warehouse, 2X-Small) | Not inspected | Official Free Edition docs | `NOT_CHECKED` | Locate existing warehouse ID via SQL Warehouses UI or `databricks warehouses list` |
| Unity Catalog (`batchtrace_dev`, `bronze`, `silver`, `gold`) | `SUPPORTED` | Not inspected | No live workspace session | `NOT_CHECKED` | Verify catalog/schema existence and `USE CATALOG` / `USE SCHEMA` / `SELECT` privileges |
| Databricks Apps Streamlit runtime | `SUPPORTED` (`command: ["streamlit", "run", "app/main.py"]` with dynamic platform port) | Compatible locally (`streamlit>=1.40,<2.0`, `app/main.py`, `.streamlit/config.toml`) | Verified locally via `AppTest` & `app/main.py` | `SUPPORTED` | Confirm live startup during future deployment |
| App service principal (`oauth-m2m`) | `SUPPORTED` (`DATABRICKS_CLIENT_ID` & `DATABRICKS_CLIENT_SECRET` injected automatically) | `DatabricksRepository` supports `oauth-m2m` via `databricks-sdk` `oauth_service_principal` | Inspected `backend/repositories/databricks.py` | `SUPPORTED` | Verify `oauth-m2m` token exchange in live Databricks App |
| Resource binding (`valueFrom: sql-warehouse`) | `SUPPORTED` (Injects `DATABRICKS_WAREHOUSE_ID` with `CAN_USE`) | Compatibility gap noted: `backend/core/config.py` / `settings_from_env()` currently require `DATABRICKS_HTTP_PATH` explicitly | Inspected `backend/core/config.py` & `backend/repositories/databricks.py` | `BLOCKED` | Either set `DATABRICKS_HTTP_PATH` in app env or add fallback deriving `/sql/1.0/warehouses/<DATABRICKS_WAREHOUSE_ID>` |

## Manual Workspace Checks Required Before Deployment

1. Install Databricks CLI and run `databricks auth login --host <your-workspace-url>`.
2. Verify edition & identity (`databricks current-user me`).
3. Verify existing SQL Warehouse ID (`databricks warehouses list`) — do not create a duplicate warehouse in Free Edition (limit: 1 warehouse).
4. Verify Unity Catalog schemas (`bronze`, `silver`, `gold`) and deployed tables/views.
5. Verify Databricks Apps availability and current app count (Free Edition limit: 3 apps).
