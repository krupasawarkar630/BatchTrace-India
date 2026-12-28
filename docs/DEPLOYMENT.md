# BatchTrace India — Databricks Apps Deployment Guide

**Review Date:** 2026-12-27

**Official Documentation Reviewed:**
- Databricks Apps: https://docs.databricks.com/aws/en/dev-tools/databricks-apps/
- Databricks Free Edition Limitations: https://docs.databricks.com/aws/en/getting-started/free-edition-limitations

> **Verification Status:**
> - **Verified (Synthetic Data Only):** Live Bronze (`4` tables), Silver (`6` tables), and Gold (`6` views + SQL queries) pipeline in `batchtrace_dev` on Databricks Free Edition Serverless.
> - **Not Yet Verified:** Hosted **Databricks Apps** deployment, hosted application runtime, deployed smoke tests, and anonymous public access. Commands marked **(Illustrative)** below have not been executed as a hosted App deployment.

---

## A. Prerequisites

- Python 3.11+ (verified locally on Python `3.12.10`).
- Existing Databricks Free Edition workspace with Unity Catalog enabled.
- Bronze, Silver, and Gold assets (`databricks/bronze_ingestion.py`, `databricks/silver_transformation.py`, `databricks/gold_views.sql`) deployed in the target workspace.
- `requirements.txt` and `app.yaml` in the repository root.

## B. Workspace Capability Requirements

- **Databricks Apps:** Enabled in the workspace (Free Edition allows up to **3 apps**).
- **SQL Warehouse:** 1 Serverless SQL Warehouse (`2X-Small` max in Free Edition).
- **Unity Catalog:** Existing catalog (e.g., `batchtrace_dev`) and `silver` / `gold` schemas.

## C. Databricks CLI Installation and Version Verification

Install the Databricks CLI (v0.205+ required for Apps) on Windows and verify:

```powershell
# Illustrative — verify installation locally after installing CLI
databricks --version
```

*(Note: `databricks` CLI is installed and authenticated for workspace inspection; CLI app-deploy commands below remain illustrative until executed.)*

## D. Authentication Without Exposing Credentials

- Never store PATs, client secrets, or `.env` files in Git or `app.yaml`.
- For local CLI work, use OAuth U2M **(Illustrative)**:

```powershell
databricks auth login --host https://<your-workspace-host>
```

## E. App Creation Steps Through the Workspace UI

1. Open **Compute** → **Apps** → **Create app** in your Databricks workspace.
2. Choose a custom app name (e.g., `batchtrace-india`).
3. Databricks automatically provisions a dedicated **App Service Principal** (`DATABRICKS_CLIENT_ID` / `DATABRICKS_CLIENT_SECRET` injected at runtime).

## F. Resource Binding and Permission Configuration

Grant **least-privilege** permissions only to the App Service Principal:

| Resource | Resource Key / Object | Minimum Permission | Purpose |
| --- | --- | --- | --- |
| SQL Warehouse | `sql-warehouse` | `CAN_USE` | Execute read-only Gold/Silver SQL queries |
| Unity Catalog | `<catalog>` | `USE CATALOG` | Access catalog |
| Gold Schema | `<catalog>.<schema_gold>` | `USE SCHEMA`, `SELECT` on 6 Gold views (`document_search`, `batch_search`, `agency_summary`, `category_summary`, `pipeline_health`, `source_summary`) | Search, evidence metadata, analytics, health |
| Silver Schema | `<catalog>.<schema_silver>` | `USE SCHEMA`, `SELECT` on `silver_pages` | 1-based page-level extracted text evidence |

Do **not** grant `CAN_MANAGE`, `MODIFY`, or write permissions to the Streamlit app service principal.

## G. App Source Upload or Git-Based Deployment

- Ensure `.env`, `.venv/`, `__pycache__/`, and `docs/PROMPTS.md` are excluded before syncing/uploading source files.
- Upload or sync the repository root containing `app.yaml`, `requirements.txt`, `app/`, `backend/`, `ingestion/`, and `.streamlit/config.toml` **(Illustrative)**:

```powershell
databricks sync . /Workspace/Users/<your-user>/batchtrace-india
```

## H. Deployment and Startup

Deploy from the workspace directory **(Illustrative)**:

```powershell
databricks apps deploy batchtrace-india --source-code-path /Workspace/Users/<your-user>/batchtrace-india
```

`app.yaml` runs:

```yaml
command:
  - "streamlit"
  - "run"
  - "app/main.py"
```

The Databricks Apps runtime sets the listening port automatically.

## I. Environment Configuration

`app.yaml` sets non-secret runtime defaults:
- `BATCHTRACE_MODE=DATABRICKS`
- `DATABRICKS_AUTH_TYPE=oauth-m2m`
- `DATABRICKS_WAREHOUSE_ID` bound via `valueFrom: "sql-warehouse"`
- `DATABRICKS_CATALOG=batchtrace_dev`
- `DATABRICKS_SCHEMA_SILVER=silver`
- `DATABRICKS_SCHEMA_GOLD=gold`

`backend/core/config.py` (`load_config()`) and `settings_from_env()` automatically derive `DATABRICKS_HTTP_PATH=/sql/1.0/warehouses/<DATABRICKS_WAREHOUSE_ID>` from `DATABRICKS_WAREHOUSE_ID`, and accept `DATABRICKS_HOST` as either a bare hostname or an `https://` URL. `DATABRICKS_CLIENT_ID` and `DATABRICKS_CLIENT_SECRET` are injected at runtime by Databricks Apps.

## J. App Logs and Troubleshooting

- View runtime logs in **Compute** → **Apps** → `<app-name>` → **Logs** (or `databricks apps logs batchtrace-india`, **Illustrative**).
- If the app shows `UNAVAILABLE` / configuration error: confirm `BATCHTRACE_MODE=DATABRICKS`, `DATABRICKS_AUTH_TYPE=oauth-m2m`, `DATABRICKS_HOST`, and `DATABRICKS_HTTP_PATH` are set; BatchTrace will never silently fall back to `DEMO`.
- If queries return `PERMISSION_DENIED`: verify `CAN_USE` on the SQL Warehouse and `USE CATALOG` / `USE SCHEMA` / `SELECT` grants for the app service principal.

## K. Restart and Redeployment

- Restart or redeploy via the Apps UI (**Start** / **Deploy**) or CLI (`databricks apps start batchtrace-india` / `databricks apps deploy ...`, **Illustrative**).

## L. Updating Application Dependencies

- Update `requirements.txt` with pinned/bounded compatible versions (keep `pytest` dev-only or lightweight; no paid services).
- Redeploy the app so the Databricks Apps Python environment reinstalls dependencies from `requirements.txt`.

## M. App Shutdown and Quota Considerations (Free Edition)

- Free Edition apps **automatically stop after 24 hours** of continuous runtime and can be restarted manually.
- Free Edition limits: **3 Databricks Apps**, **1 SQL Warehouse (`2X-Small`)**, **serverless-only compute**, and fair-usage quotas.

## N. Rollback Instructions

- Redeploy the previous known-good Git commit or workspace source snapshot via `databricks apps deploy`, or stop the app in the Apps UI if a bad configuration is active.

## O. Render Deployment & Gold Cache Persistence

When hosting the Streamlit UI on Render (in `BATCHTRACE_MODE=DATABRICKS` with OAuth M2M):

- **Ephemeral `/tmp` filesystem:** By default, `CachedDatabricksRepository` stores read-only Gold-view cache files under `<tempdir>/batchtrace_gold_cache` (e.g., `/tmp/batchtrace_gold_cache` on Linux/Render). Render's container filesystem is ephemeral — cached files disappear on service restart, redeploy, or container recycling, and are **not shared across multiple Render instances**.
- **Configuration variables:**
  - `BATCHTRACE_CACHE_DIR`: Optional directory path for JSON cache files (defaults to `<tempdir>/batchtrace_gold_cache`).
  - `BATCHTRACE_CACHE_TTL_SECONDS`: Cache entry lifetime in seconds (defaults to `3600.0`). Expired entries are evicted and never served as fallback.
- **Cache warm-up requirement:** Cache fallback only works after **at least one successful live Databricks query** has populated the cache for that view/query. If the SQL Warehouse is stopped before any query has succeeded on the current container, the UI honestly shows `Unavailable` rather than inventing data.

---

## Deployed Smoke-Test Plan (Status: `NOT VERIFIED`)

1. App starts without startup/import exceptions.
2. App service principal identity (`oauth-m2m`) is active.
3. SQL Warehouse resource is accessible (`Pipeline Monitor` → `Warehouse Connectivity: CONNECTED`).
4. Required Unity Catalog Gold views and `silver_pages` are accessible (`POPULATED` or `EMPTY`, not `MISSING`/`ERROR`).
5. Document search executes against Gold `document_search`.
6. Batch search executes against Gold `batch_search`.
7. Analytics executes against Gold summary views.
8. Pipeline health reports actual run/freshness state honestly.
9. Zero silent `DEMO` fallback occurs.
