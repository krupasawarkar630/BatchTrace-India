# BatchTrace India — Databricks Workspace Verification (Read-Only)

**Verification Date:** 2026-12-27
**Workspace:** `https://dbc-309f50bd-51af.cloud.databricks.com` (AWS `us-east-2` metastore)
**CLI Profile:** `dbc-309f50bd-51af`
**Deployment / Modification Authorization:** NOT GRANTED (strict read-only inspection only; stopped warehouse was NOT started)

## 1. Read-Only Verification Results

| Check | Status | Actual Evidence | Required Owner Action |
| --- | --- | --- | --- |
| 1. Databricks CLI & authenticated profile | `PASS` | `Databricks CLI v1.32.0`; `databricks auth profiles` shows `dbc-309f50bd-51af` (`Valid: YES`); `current-user me` confirmed `active: true` (`users` & `admins` groups) | None |
| 2. Existing SQL Warehouse | `PASS` | `warehouses get 0128e6a222933bc5` confirmed `Serverless Starter Warehouse` (`2X-Small`, `enable_serverless_compute: true`, `httpPath: /sql/1.0/warehouses/0128e6a222933bc5`, `state: STOPPED`) | Approve starting/using warehouse when deploying |
| 3. Existing catalogs | `PASS` (workspace `workspace` exists; `batchtrace_dev` absent) | `catalogs list` returned `workspace` (`MANAGED_CATALOG`), `system`, `samples` | Decide whether to use `workspace` catalog or create `batchtrace_dev` (with approval) |
| 4. Existing schemas | `BLOCKED` | `schemas list workspace` returned `default`, `information_schema`, `signalgrid` (separate project — do not touch). No BatchTrace `bronze`, `silver`, or `gold` schemas exist | Approve creating BatchTrace `bronze`, `silver`, and `gold` schemas |
| 5. Required Silver table (`silver_pages`) | `BLOCKED` | Silver schema and `silver_pages` do not exist yet | Approve deploying `databricks/silver_transformation.py` |
| 6. Required Gold views (`document_search`, `batch_search`, `agency_summary`, `category_summary`, `pipeline_health`, `source_summary`) | `BLOCKED` | Gold schema and all 6 Gold views do not exist yet | Approve deploying `databricks/gold_views.sql` |
| 7. Databricks Apps availability | `PASS` | `apps list` succeeded (`[]`, 0 existing apps — Apps API available within Free Edition 3-app quota) | Approve creating `batchtrace-india` app in Phase 3 |
| 8. Existing app resources | `NOT VERIFIED` | `apps list` returned `[]`; no BatchTrace app exists yet to bind resources to | Approve app creation & `sql-warehouse` binding |
| 9. Permissions & service-principal access | `BLOCKED` | `permissions get warehouses 0128e6a222933bc5` shows `users: CAN_USE`, `admins: CAN_MANAGE`; `service-principals list` returned `[]` (no app service principal provisioned yet) | After app creation, grant App Service Principal `CAN_USE` on warehouse and `USE CATALOG`/`USE SCHEMA`/`SELECT` on Gold views + `silver_pages` |

## 2. Summary of Workspace State

- **Ready:** Authenticated CLI (`v1.32.0`), `Serverless Starter Warehouse` (`0128e6a222933bc5`, `2X-Small`, `STOPPED`), `workspace` managed catalog, and Databricks Apps API (`0/3` apps used).
- **Missing / Blocked Before Live App Queries:** BatchTrace `bronze`, `silver`, and `gold` schemas, `silver_pages`, the 6 Gold views, the Databricks App (`batchtrace-india`), and the App Service Principal's `CAN_USE` / `SELECT` grants.
- **Unrelated Resource Preserved:** `workspace.signalgrid` belongs to another project and was left untouched.
