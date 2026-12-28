# Databricks Free Edition Setup & Readiness Guide

This guide documents how to prepare, inspect, and safely configure a **Databricks Free Edition** workspace for **BatchTrace India** without assuming workspace capabilities or exposing credentials.

> **Important:** Do **not** paste real workspace URLs, warehouse IDs, tokens, passwords, or private account details into Git, issues, pull requests, screenshots, or chat.

---

## 1. Status Separation: What Is Confirmed vs. Documented vs. Verified vs. Planned

To prevent misleading claims, this guide keeps four categories strictly separate:

| Category | Current Status in BatchTrace India |
| --- | --- |
| **1. Confirmed local project configuration** | Local `DEMO` mode, `backend/core/config.py` validation, `.env.example`, truthful `backend/core/status.py`, `.gitignore` rules, and GitHub Actions CI definition (`.github/workflows/ci.yml`) exist. Local `.venv` runs **Python 3.12.10** (compatible with `databricks-sql-connector >= 3.9` per PyPI). **No** `.env`, **no** `~/.databrickscfg`, **no** Databricks environment variables, **no** `databricks` CLI, and **no** `databricks-sql-connector` / `databricks-sdk` are currently present locally. |
| **2. Capabilities documented by Databricks** | Official docs describe serverless-only compute, 1× `2X-Small` SQL Warehouse, Unity Catalog & Volumes, up to 3 Databricks Apps (24-hour auto-stop), fair-usage quotas, restricted outbound internet, 5 concurrent job tasks, 1 active Lakeflow pipeline per type, and no GPU serving / no SLA. See [Section 7](#7-free-edition-limitations--design-implications) and [Official References](#official-references). |
| **3. Capabilities actually verified in the owner's workspace (synthetic fixtures only)** | **Confirmed:** Unity Catalog `batchtrace_dev`, schemas `bronze`/`silver`/`gold`, Volume `raw_files`, `2X-Small` Serverless SQL Warehouse, `databricks` CLI authentication, Bronze (`4` tables), Silver (`6` tables + `BatchTrace Silver Transformation` job), and Gold (`6` views + live SQL queries) all verified on `is_synthetic=true` test fixtures. |
| **4. Capabilities not yet verified** | Hosted **Databricks Apps** deployment, hosted app runtime, deployed smoke tests, anonymous/viewer public access, and real regulatory source ingestion (`cdsco_drug_alerts` remains `PERMISSION_REQUIRED`; `ipc_pvpi` remains `NOT_VERIFIED`). |

---

## 2. Workspace Inspection & SQL Warehouse Setup

*(Manual steps performed by the project owner directly in the Databricks UI. Do not share secret values.)*

### 2.1 Sign In & Inspect Workspace
1. Sign in to your Databricks Free Edition workspace and confirm it is active (check for any account or fair-usage quota banners).
2. Confirm **Notebooks** can open and execute a trivial serverless Python check (e.g., `spark.sql("SELECT 1").show()`).
3. Check whether **Jobs / Workflows**, **Catalog Explorer**, and **Apps** appear in the workspace navigation. Availability in your specific account must be recorded in [Section 8](#8-workspace-readiness-checklist).

### 2.2 SQL Warehouse Setup
Official Free Edition documentation notes a limit of **1 SQL Warehouse** capped at **`2X-Small`** cluster size.

1. Open **SQL Warehouses** in the workspace sidebar.
2. Check whether a serverless SQL Warehouse already exists. If none exists, create one (`2X-Small`, serverless if offered, with auto-stop enabled to conserve fair-usage quota).
3. Open the warehouse's **Connection details** tab and note (for your local, gitignored `.env` **only**):
   - **Server hostname** → copy hostname only (no `https://` prefix) into `DATABRICKS_HOST`.
   - **HTTP path** → copy path into `DATABRICKS_HTTP_PATH`.
4. Confirm the warehouse starts cleanly and can run `SELECT 1;` in the SQL Editor. *(Expect brief cold-start latency when waking a stopped warehouse.)*

---

## 3. Unity Catalog, Schemas, and Volumes

Official Databricks documentation describes Free Edition as Unity Catalog-enabled, using **Unity Catalog Volumes** (and workspace files) rather than legacy DBFS mounts for raw file storage. Confirm actual catalog names and privileges in your workspace — do **not** assume default names.

### 3.1 Inspect Catalog & Permissions
1. Open **Catalog Explorer** and list the catalogs visible to your account.
2. Choose an existing writable catalog or create a dedicated catalog (if your workspace permissions allow it).
3. Decide actual names for:
   - Catalog (`<catalog>`)
   - Bronze schema (`<bronze_schema>`)
   - Silver schema (`<silver_schema>`)
   - Gold schema (`<gold_schema>`)
   - Raw-input Volume (`<volume_name>`) for permitted imported files and manifests (e.g., `/Volumes/<catalog>/<bronze_schema>/<volume_name>/`).

### 3.2 Placeholder SQL Reference (Do Not Run With Literal Placeholders)
Replace every `<...>` placeholder with real names verified in your workspace:

```sql
-- Create schemas (only if your account has CREATE SCHEMA privileges)
CREATE SCHEMA IF NOT EXISTS <catalog>.<bronze_schema>;
CREATE SCHEMA IF NOT EXISTS <catalog>.<silver_schema>;
CREATE SCHEMA IF NOT EXISTS <catalog>.<gold_schema>;

-- Create a managed Volume for permitted raw source files (when supported)
CREATE VOLUME IF NOT EXISTS <catalog>.<bronze_schema>.<volume_name>;
```

### 3.3 Least-Privilege Grants (Future Deployment / Service Principal)
When **future** Databricks Apps deployment (Prompts 22–23) is implemented, grant the app's dedicated service principal **only** the privileges it requires to serve queries:

```sql
-- Replace <app_service_principal_id> with the app's real principal ID from its Authorization tab
GRANT USE CATALOG ON CATALOG <catalog> TO `<app_service_principal_id>`;
GRANT USE SCHEMA ON SCHEMA <catalog>.<gold_schema> TO `<app_service_principal_id>`;
GRANT SELECT ON SCHEMA <catalog>.<gold_schema> TO `<app_service_principal_id>`;

-- Grant Silver SELECT only if evidence/page tables queried by the app reside in Silver
GRANT USE SCHEMA ON SCHEMA <catalog>.<silver_schema> TO `<app_service_principal_id>`;
GRANT SELECT ON TABLE <catalog>.<silver_schema>.<page_or_evidence_table> TO `<app_service_principal_id>`;
```

*(If the app only reads Gold views/tables, omit Silver grants. Never grant `ALL PRIVILEGES` or unnecessary write permissions to the reader app identity.)*

---

## 4. Authentication & Secure Credential Storage

| Context | Recommended Approach | Status in This Repo |
| --- | --- | --- |
| **Local development (preferred)** | **OAuth User-to-Machine (U2M)** (supported by `databricks-sql-connector >= 2.1.0` and Databricks CLI/SDK), subject to workspace compatibility. Avoids long-lived static secrets. | **Planned** (connector/auth not implemented yet; Prompt 12) |
| **Local development (fallback only)** | **Personal Access Token (PAT)** stored **only** in a local gitignored `.env` (`DATABRICKS_TOKEN`) with the shortest practical lifetime — **only** if enabled/permitted in your workspace and OAuth U2M is unavailable. | **Placeholder only** in `.env.example` (never stored in `AppConfig` or logged) |
| **Deployed Databricks Apps (preferred future approach)** | **App authorization (built-in dedicated service principal)** with OAuth credentials injected automatically by Databricks and the SQL Warehouse attached as an App Resource (`Can use` permission). | **Future deployment approach — NOT yet implemented** (Prompts 22–23) |
| **Username / password** | Not supported by `databricks-sql-connector`. Do **not** use. | Unsupported |

### Credential Hygiene Rules
- Keep local settings only in `.env` (copied from `.env.example`) or `~/.databrickscfg` — both are ignored by `.gitignore`.
- Never commit `.env`, `.databrickscfg`, `*.token`, `*.pem`, `*.key`, `credentials*.json`, or `.streamlit/secrets.toml`.
- If a real token or credential is ever accidentally committed or shared, **revoke and rotate it immediately** in the Databricks UI before cleaning Git history.
- Never disable or bypass `.gitignore` rules with `git add -f`.

---

## 5. Environment Configuration

### 5.1 Currently Supported Variables (Exact Names from `backend/core/config.py` and `.env.example`)

| Variable | Required in `DEMO` | Required in `DATABRICKS` | Current Code Status | Description |
| --- | :---: | :---: | --- | --- |
| `BATCHTRACE_MODE` | No (defaults to `DEMO`) | Yes (`DATABRICKS`) | **Supported** | Explicit runtime mode switch (`DEMO` or `DATABRICKS`). |
| `DATABRICKS_HOST` | No | Yes | **Supported** | Workspace hostname only (no `https://` prefix, no whitespace, no `<...>` placeholder). |
| `DATABRICKS_HTTP_PATH` | No | Yes | **Supported** | SQL Warehouse HTTP path (no whitespace, no `<...>` placeholder). |
| `DATABRICKS_TOKEN` | No | Optional (PAT fallback only) | **Placeholder in `.env.example`** (intentionally excluded from `AppConfig` / logs / UI) | Only used later if PAT fallback auth is chosen. Omit when using OAuth U2M or Apps service principal. |
| `DATABRICKS_CATALOG` | No | Optional today (pipeline/SQL later) | **Supported (optional)** | Unity Catalog name from your real workspace. |
| `DATABRICKS_SCHEMA_BRONZE` | No | Optional today (pipeline later) | **Supported (optional)** | Bronze schema name. |
| `DATABRICKS_SCHEMA_SILVER` | No | Optional today (pipeline later) | **Supported (optional)** | Silver schema name. |
| `DATABRICKS_SCHEMA_GOLD` | No | Optional today (pipeline/app queries later) | **Supported (optional)** | Gold schema name. |

### 5.2 Planned Variables (NOT Currently Supported)

Do **not** expect `backend/core/config.py` to read or validate these yet:

| Variable | Planned Milestone | Planned Purpose |
| --- | --- | --- |
| `DATABRICKS_AUTH_TYPE` | Prompt 12 | Explicit local authentication selector (e.g., `oauth-u2m` vs. `pat`) once `databricks-sql-connector` is added. |
| `DATABRICKS_WAREHOUSE_ID` | Prompt 22 | Warehouse identifier injected via Databricks Apps `app.yaml` resource `valueFrom` binding. |

### 5.3 Safe Local Configuration Check (No Live Query)
Copy the placeholder template locally (optional for `DEMO` mode):

- **Windows (PowerShell):**
  ```powershell
  Copy-Item .env.example .env
  # Edit .env locally with your own values (never commit .env)
  .\.venv\Scripts\python.exe -m backend.core.config
  ```
- **macOS / Linux:**
  ```bash
  cp .env.example .env
  # Edit .env locally with your own values (never commit .env)
  .venv/bin/python -m backend.core.config
  ```

To validate process environment variables only and skip reading `.env`:
```text
python -m backend.core.config --no-dotenv
```

`backend/core/config.py` prints only mode, validity, and missing variable *names* — never values or tokens. It explicitly states that live Databricks connectivity is **not** checked.

---

## 6. Future Connectivity Verification Procedure (NOT YET IMPLEMENTED)

> **Current status:** `NOT VERIFIED`. `databricks-sql-connector` is **not** installed in `.venv` yet, and no live repository adapter exists yet (planned for **Prompt 12**).

Once Prompt 12 is approved and `databricks-sql-connector` (compatible with Python `3.12`) is installed in `.venv`:

1. Confirm configuration validation passes: `python -m backend.core.config` exits `0` with `Mode: DATABRICKS` and `Configuration status: VALID`.
2. Ensure the SQL Warehouse is running (or allow sufficient timeout for cold start).
3. Run the **planned** Prompt 12 read-only diagnostic command executing `SELECT 1` with parameterized/bounded timeout handling and OAuth U2M (or PAT fallback if enabled).
4. Record only non-secret evidence: timestamp, pass/fail, warehouse cold-start behavior, and whether the target catalog/schemas are readable (never print tokens, full connection strings, or private hostnames in committed docs).
5. Only **after** a real query succeeds against your workspace may connectivity status be updated from `NOT VERIFIED` to `VERIFIED`.

---

## 7. Free Edition Limitations & Design Implications

Based on official Databricks Free Edition documentation (must still be confirmed inside your actual workspace):

| Area | Documented Free Edition Limit | Design Implication for BatchTrace India |
| --- | --- | --- |
| **Compute model** | **Serverless compute only**; custom/classic VM clusters are not supported. | Write PySpark using Spark Connect-compatible DataFrame/SQL APIs only; **avoid Spark RDD APIs**. |
| **Fair-usage quota** | Strict daily/monthly fair-usage caps. Exceeding quota shuts down compute temporarily (data & settings are preserved). | Keep datasets compact, avoid unnecessary loops/re-runs, and retain local `DEMO` mode as a fallback for demos. |
| **SQL Warehouses** | **1 SQL Warehouse**, capped at **`2X-Small`**. | Use pagination, bounded query limits, safe caching, and lightweight Gold tables/views. |
| **Outbound internet** | Restricted to a limited set of trusted domains. | Do **not** assume notebooks can scrape arbitrary public regulator websites; prefer manual permitted file import into Unity Catalog Volumes (Prompt 5). |
| **Jobs & Pipelines** | Max **5 concurrent job tasks**; **1 active Lakeflow pipeline** per pipeline type. | Keep Bronze → Silver → Gold orchestration sequential and simple. |
| **Databricks Apps** | Up to **3 apps**; apps **auto-stop after 24 hours** of continuous runtime (can be manually restarted). | Rehearse/restart the app shortly before a live judge demo; document cold-start behavior and `DEMO` fallback honestly. |
| **External / judge access** | Workspace access/sharing rules apply; no public-hosting guarantee. | Verify whether intended judges can open the deployed app URL without workspace accounts (Prompts 22–23). |
| **AI / GPU serving** | No GPU serving endpoints, provisioned throughput, or batch GPU inference; certain models unavailable. | Do not depend on GPU/paid AI endpoints (consistent with Prompt 0 constraints). |
| **Reliability & support** | No guaranteed uptime, technical support, or SLAs. | Never promise permanent uptime or unlimited free compute. |

---

## 8. Troubleshooting

| Symptom | Likely Cause | Action |
| --- | --- | --- |
| `Configuration status: INVALID` naming `DATABRICKS_HOST` / `DATABRICKS_HTTP_PATH` | Required env vars missing, blank, whitespace-containing, or still set to `<placeholder>` values. | Update your local `.env` (or process env vars) with real values from SQL Warehouse *Connection details*, or set `BATCHTRACE_MODE=DEMO`. |
| `python -m backend.core.config --no-dotenv` ignores `.env` | Expected behavior — `--no-dotenv` checks process environment variables only. | Run `python -m backend.core.config` without `--no-dotenv` when validating values stored in `.env`. |
| App stays `NOT VERIFIED` even when host & HTTP path are set | Expected in Milestones 1–4 — the SQL connector/repository adapter is not implemented yet. | Proceed in `DEMO` mode until Prompt 12 implements and tests the real connector. |
| Connection timeout / warehouse unavailable *(future Prompt 12)* | Serverless SQL Warehouse is stopped (cold start) or account hit fair-usage quota. | Check warehouse state and quota notices in the Databricks UI; retry after reset or use `DEMO` fallback. |
| Permission denied on catalog / schema / volume *(future)* | Missing `USE CATALOG`, `USE SCHEMA`, `SELECT`, or Volume privileges. | Confirm grants in Catalog Explorer (avoid overly broad privileges). |
| Authentication failure *(future)* | Expired OAuth session, disabled/expired PAT, or hostname mistakenly prefixed with `https://`. | Re-authenticate via OAuth U2M (or rotate PAT if used); verify `DATABRICKS_HOST` is hostname only. |
| Outbound download blocked from notebook *(future)* | Free Edition restricts outbound internet access to trusted domains. | Download permitted files locally and upload manually to the Unity Catalog Volume. |
| Deployed app stopped / unreachable *(future Prompt 23)* | Free Edition auto-stops apps after 24 hours, or viewer lacks workspace access. | Restart the app in the Databricks UI before demos and document the local `DEMO` fallback. |

---

## 9. Workspace Readiness Checklist

Fill in non-secret observations only (**Confirmed** / **Unavailable** / **Not Yet Verified**). Do **not** record hostnames, warehouse IDs, tokens, or personal emails in this file.

| # | Check | Status | Notes (non-secret only) |
| --- | --- | --- | --- |
| 1 | Databricks Free Edition account active & workspace opens | `Confirmed` | Verified in owner workspace |
| 2 | Serverless Python notebook runs `SELECT 1` | `Confirmed` | Serverless Jobs & SQL Warehouse verified |
| 3 | SQL Warehouse exists / starts (`2X-Small` serverless) | `Confirmed` | `Serverless Starter Warehouse` (`2XS`) |
| 4 | SQL Warehouse connection details copied to local gitignored `.env` only | `Confirmed` | Kept local/gitignored only |
| 5 | Unity Catalog visible and writable catalog identified | `Confirmed` | `batchtrace_dev` |
| 6 | Can create/use Bronze, Silver, and Gold schemas | `Confirmed` | `bronze`, `silver`, `gold` populated with synthetic data |
| 7 | Can create/use a Unity Catalog Volume for raw permitted files | `Confirmed` | `batchtrace_dev.bronze.raw_files` |
| 8 | Delta Lake SQL & PySpark DataFrame APIs work (no RDDs) | `Confirmed` | Bronze, Silver, and Gold verified |
| 9 | Local auth method confirmed (OAuth U2M preferred; PAT fallback availability) | `Confirmed` | `databricks` CLI authenticated |
| 10 | Jobs / Workflows available (up to 5 concurrent tasks) | `Confirmed` | `BatchTrace Silver Transformation` succeeded |
| 11 | Databricks Apps menu available & Streamlit app creation permitted | `Not Yet Verified` | Pending hosted App creation |
| 12 | App resource binding (`SQL warehouse`) & service-principal grants available | `Not Yet Verified` | Pending hosted App creation |
| 13 | Intended judge/viewer access to deployed app checked | `Not Yet Verified` | Pending hosted App creation |
| 14 | Live `SELECT 1` via `databricks-sql-connector` executed | `Not Yet Verified` | Pending hosted App / connector test |

---

## Official References

- [Databricks Free Edition limitations](https://docs.databricks.com/aws/en/getting-started/free-edition-limitations)
- [Databricks SQL Connector for Python](https://docs.databricks.com/aws/en/dev-tools/python-sql-connector)
- [PyPI — `databricks-sql-connector`](https://pypi.org/project/databricks-sql-connector/)
- [Unity Catalog Volumes](https://docs.databricks.com/en/volumes/index.html)
- [Add resources to a Databricks app](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/resources)
- [Authorization in Databricks Apps](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/auth)
