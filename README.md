# BatchTrace India

**Public regulatory medicine-document discovery, batch-level extraction, local OCR bill/label scanning, and traceable evidence platform built on a modular-monolith Python backend and a Databricks Medallion Lakehouse (`Bronze` → `Silver` → `Gold`).**

> **Live Demo:** https://batchtrace-india.onrender.com
>
> **Verification Status:** All **285** local automated tests (`pytest`) pass (`1` optional live Databricks integration test skipped when workspace credentials are unavailable), and the **Bronze → Silver → Gold** lakehouse pipeline has been executed and verified in **Databricks Free Edition** (`batchtrace_dev`) using **explicitly labeled synthetic test fixtures** (`is_synthetic = true`). Automated real-source scraping of CDSCO/IPC is **not** enabled.

---

## 1. Project Overview & Problem Statement

Public regulatory drug quality alerts and recall notices are typically published as unstructured PDFs with multi-line tables, inconsistent date formats, and varying column layouts. Searching across notices by **medicine batch number** or **manufacturer** without losing exact source provenance—and without silently conflating identical batch numbers across different manufacturers—is error-prone when done manually.

**BatchTrace India** addresses this by:
1. Enforcing an auditable **Source Register** (`data/sources/source_register.json`) before any file is ingested.
2. Computing **SHA-256** content hashes, validating file signatures, and preserving original files and provenance metadata (`ingestion/engine.py`).
3. Extracting **1-based page text** (`pypdf`) and **batch-level table rows** (`pdfplumber`) without guessing missing values or silently overwriting ambiguous rows (`ingestion/pdf_extractor.py`, `ingestion/batch_extractor.py`).
4. Persisting immutable **Bronze**, deduplicated/quarantined **Silver**, and analytics/search **Gold** layers in **Databricks Unity Catalog & Delta Lake**.
5. Serving search, batch lookup, split-screen page evidence, safe CSV export, analytics, operational health checks, local OCR medicine bill & camera label scanning, suspicious-indicator evaluation, evidence-grounded Q&A, and `NOT SENT` vendor notification drafting through a multi-section **Streamlit** application (`app/main.py`).

---

## 2. Scope & Product Safety Disclaimer

BatchTrace India is a public regulatory document discovery and evidence platform only. It is **not**:

- A medicine-safety decision engine.
- A medical advice tool.
- A product authentication service.
- A substitute for official regulator guidance.
- A system that decides whether a person should consume or use a medicine.

Search results reflect only the sources and documents currently indexed. Absence from the indexed dataset must never be treated as proof of safety, approval, or non-existence. All synthetic demonstration records are explicitly marked `is_synthetic = true` and must never be represented as real regulatory findings.

---

## 3. Implemented Features

- **Source Governance & Secure File Ingestion (`ingestion/sources.py`, `ingestion/validators.py`, `ingestion/engine.py`):** Content-signature validation, configurable size limits, SHA-256 deduplication, quarantine handling, and explicit permission checks (`CDSCO` remains `PERMISSION_REQUIRED` and `IPC` remains `NOT_VERIFIED`, both with `auto_ingestion_allowed = false`).
- **Page & Batch Extraction (`ingestion/pdf_extractor.py`, `ingestion/batch_extractor.py`):** Deterministic 1-based page provenance, honest `OCR_PENDING` / `CORRUPTED` / `ENCRYPTED` flagging, wrapped-row continuation handling, and batch-number normalization that keeps original batch strings and separate manufacturer identities intact.
- **Canonical Normalization (`backend/core/models.py`, `backend/core/normalization.py`):** Ambiguous numeric dates (such as `03/04/2026`) stay `null` with explicit parse errors rather than guessing `DD/MM` vs. `MM/DD`.
- **Application Services (`backend/services/`):**
  - `SearchService`: Document search and exact-first, partial-second batch search.
  - `EvidenceService`: Document details, exact 1-based page text, batch evidence, and strict URL host verification.
  - `ExportService`: Formula-injection-sanitized UTF-8 CSV exports.
  - `AnalyticsService` & `PipelineHealthService`: Cohort-separated real vs. synthetic distributions and honest telemetry reporting (`Unavailable` for unrecorded fields).
  - **Medicine Bill Upload & Local OCR (`bill_upload.py`):** Strictly in-memory validation (PDF/JPG/JPEG/PNG up to 10 MiB, magic-byte & PDF active-content checks), digital PDF text extraction (`pypdf`), and local `rapidocr-onnxruntime` OCR (via `pypdfium2` page rendering) — zero raw bill persistence or cloud OCR.
  - **Hybrid Bill Parser (`bill_parser.py`):** Rule-based primary extraction of up to 50 medicine entries per bill with optional localhost-only Ollama fallback (`127.0.0.1` / `localhost`) enforcing strict source-evidence grounding.
  - **Bulk Batch Verification (`bill_verification.py`):** Explicit user-confirmation gating, deduplicated batch queries through `SearchService`, and mismatch flagging (missing metadata never creates false mismatches, and no match is never labeled counterfeit).
  - **Camera Medicine Scanner (`camera_scanner.py`):** In-memory camera capture (`st.camera_input`) and image-upload fallback reusing local `RapidOCR`, editable field review, and `SearchService` lookup.
  - **Suspicious Batch Indicators (`suspicious_indicators.py`):** Centralized, explainable `INFO` / `REVIEW_REQUIRED` / `HIGH_CONCERN` alerts comparing medicine name, manufacturer, expiry date, and conflicting indexed records across Batch Search, Bill Upload, and Camera Scan.
  - **Ask BatchTrace Chat Assistant (`chat_assistant.py`):** Deterministic, evidence-grounded Q&A reusing `SearchService` and `SuspiciousIndicatorService` with explicit source citations, non-fabrication guards, and no medical advice or counterfeit verdicts.
  - **Vendor Notification Draft System (`vendor_notification.py`):** Session-only, evidence-based clarification draft builder (`NOT SENT` status) with user editing and copy support — never invents emails or automatically contacts vendors/authorities.
- **Repository & Resilience Layer (`backend/repositories/`):** Strict separation between local `DEMO` fixtures (`DemoBatchTraceRepository`) and `DatabricksSqlRepository` (`databricks-sql-connector` with OAuth M2M `sql:restricted-query` scope, bounded connection retries, named `:param` bindings, and server-side statement timeouts), wrapped in `CachedDatabricksRepository` for read-only Gold cache fallback without silent fallback to `DEMO`.
- **Streamlit UI (`app/main.py`, `app/views/`, `app/components/`, `app/styles/theme.py`):** Public **Landing Page** (`app/views/landing.py`) plus a 10-section dashboard (**Overview**, **Document Explorer**, **Batch Search**, **Document Details / Evidence**, **Analytics**, **Pipeline Monitor**, **Upload Medicine Bill**, **Scan Medicine**, **Ask BatchTrace**, **Vendor Notification**), verified via Streamlit `AppTest` and local `DEMO` browser captures below.

### Application Screenshots (`DEMO` Mode — Synthetic Fixtures)

#### Public Landing Page
![BatchTrace India Public Landing Page](screenshots/app/landing.png)
*Public Landing Page introducing BatchTrace India, the pharmaceutical strip & batch-scan visual, verification workspace preview, and direct dashboard/scanner CTAs.*

#### Overview
![BatchTrace India Overview dashboard in DEMO mode](screenshots/app/overview.png)
*Overview dashboard showing the Soft Editorial hero, quick batch lookup, KPI cards (`3` synthetic documents, `2` sources, `5` batch records), ingestion telemetry, and data-quality summary.*

#### Upload Medicine Bill (Local OCR & Bulk Verification)
![Upload Medicine Bill view with privacy notice and RapidOCR upload dropzone](screenshots/app/bill_upload.png)
*Upload Medicine Bill page with strict in-memory processing notice (PDF/JPG/PNG up to 10 MiB, local `RapidOCR`, explicit confirmation gating).*

#### Scan Medicine (Camera Scanner)
![Scan Medicine camera capture and upload fallback interface](screenshots/app/camera_scan.png)
*Scan Medicine page supporting live camera capture (`st.camera_input`) and photo upload fallback with local `RapidOCR` label extraction.*

#### Suspicious Batch Indicators (Batch Search)
![Suspicious Batch Indicators showing HIGH_CONCERN and REVIEW_REQUIRED alerts for SYN-402](screenshots/app/suspicious_indicators.png)
*Batch Search for `SYN-402` (`SYN402`) surfacing explainable `HIGH_CONCERN` and `REVIEW_REQUIRED` indicators with compared products, manufacturers, and recommended next steps.*

#### Ask BatchTrace (Evidence-Grounded Chat Assistant)
![Ask BatchTrace chat assistant answering SYN-402 with indexed evidence and indicators](screenshots/app/ask_batchtrace.png)
*Ask BatchTrace answering a query for `SYN-402` using only indexed records and `SuspiciousIndicatorService`, with explicit non-diagnostic/non-counterfeit disclaimers.*

#### Vendor Notification (Draft System)
![Vendor Notification draft system showing NOT SENT safety notice](screenshots/app/vendor_notification.png)
*Vendor Notification workspace enforcing `NOT SENT` draft-only status, zero fabricated contacts, and session-only privacy.*

#### Document Explorer
![Document Explorer showing filtered synthetic document library cards](screenshots/app/document_explorer.png)
*Document Explorer showing filtered `Synthetic` document library cards with extraction/document status badges, page/batch counts, bounded snippets, and direct evidence/batch actions.*

#### Batch Search
![Batch Search showing exact normalized matches for SYN-402](screenshots/app/batch_search.png)
*Batch Search for `SYN-402` (`SYN402`) displaying structured exact-match cards while keeping distinct source documents (`demo_doc_001`, `demo_doc_002`) separate.*

#### Document Details / Evidence
![Document Details and Evidence split-screen reader for demo_doc_001](screenshots/app/document_details_evidence.png)
*Split-screen Evidence viewer for `demo_doc_001` separating normalized document metadata, unverified reserved `.example.invalid` source link disclosure, and 1-based machine-extracted page text.*

#### Analytics
![Analytics Data Studio page with Altair charts and reconciled tables](screenshots/app/analytics.png)
*Analytics page rendering multi-tone Altair distributions by agency, category, and publication period with explicit missing-date exclusion reconciliation.*

#### Pipeline Monitor
![Pipeline Monitor showing core health dimensions and four-stage pipeline flow](screenshots/app/pipeline_monitor.png)
*Pipeline Monitor separating Application Health, Warehouse Connectivity (`DEMO_ONLY`), and Data Freshness alongside the four-stage pipeline flow and `Unavailable` telemetry disclosures.*

---

## 4. Architecture & Data Flow

```text
Permitted Source Files / Synthetic Fixtures
        │
        ▼
[Local Ingestion, OCR & Parsing]  ingestion/ + backend/services/ (bill_upload, bill_parser, camera_scanner)
        │  JSONL Manifests + Page & Batch Records (SHA-256 + 1-based page provenance)
        │  (Uploaded bills & camera images stay strictly in memory; never persisted)
        ▼
[Databricks Lakehouse]          batchtrace_dev (Unity Catalog + Serverless Compute)
   ├── bronze.*   (Append-only Delta tables + raw_files Volume)
   ├── silver.*   (MERGE INTO deduplication, normalization, alias & quarantine tables)
   └── gold.*     (6 read-only analytical & search SQL views)
        │
        ▼
[Backend Services & UI]         backend/services/ ──► Streamlit UI (app/main.py: Landing + 10-Section Dashboard)
   ├── BATCHTRACE_MODE=DEMO       ──► DemoBatchTraceRepository (synthetic local fixtures)
   └── BATCHTRACE_MODE=DATABRICKS ──► CachedDatabricksRepository ──► DatabricksSqlRepository (OAuth M2M sql:restricted-query)
```

![Databricks Catalog Explorer showing all six deployed Gold views under batchtrace_dev.gold](screenshots/databricks/gold/gold_catalog_views.png)
*Databricks Unity Catalog (`batchtrace_dev.gold`) showing all six deployed Gold views (`agency_summary`, `batch_search`, `category_summary`, `document_search`, `pipeline_health`, `source_summary`).*

---

## 5. Databricks Lakehouse Implementation

All Databricks notebooks and SQL scripts are Serverless / Spark Connect compatible (no RDD APIs) and use strict Unity Catalog identifier validation.

### Bronze Layer (`databricks/bronze_ingestion.py`, `ingestion/bronze.py`)
- Reads validated manifest JSONL (`manifests/ingestion_manifest.jsonl`) and optional batch JSONL (`batches/raw_batch_records.jsonl`) from Unity Catalog Volume `/Volumes/batchtrace_dev/bronze/raw_files/`.
- Writes strictly append-only Delta tables (`bronze_ingestion_manifest`, `bronze_documents`, `bronze_raw_batch_records`, `bronze_pipeline_runs`), preserving malformed lines verbatim with `parse_status = 'MALFORMED'`.

![Databricks Catalog Explorer showing Bronze tables and raw_files Volume in batchtrace_dev.bronze](screenshots/databricks/bronze/bronze_catalog_tables.png)
*`batchtrace_dev.bronze` in Databricks Catalog Explorer showing all four Bronze Delta tables and the `raw_files` Unity Catalog Volume.*

### Silver Layer (`databricks/silver_transformation.py`, `ingestion/silver.py`, `databricks/silver_quality_checks.sql`)
- Reads `bronze_documents`, `bronze_raw_batch_records`, and optional page-extraction JSONL (`pages/page_extractions.jsonl`), normalizes dates and batch numbers, resolves duplicate-hash document aliases (`silver_document_aliases`), and routes invalid/orphan/conflicting records to `silver_quarantine`.
- Idempotently merges into `silver_documents`, `silver_document_aliases`, `silver_pages`, `silver_batches`, and `silver_quarantine` via `MERGE INTO ... WHEN NOT MATCHED THEN INSERT *` (creating empty Delta tables with exact `StructType` schemas when 0 rows exist), and logs run totals to `silver_quality_metrics`.
- *Note on duplicate breakdown:* `SilverQualityMetrics` distinguishes `already_persisted` records from `within_batch_duplicates` in Python and in the Silver notebook's printed output, while keeping the 38-column `silver_quality_metrics` Delta schema unchanged until a separate `ALTER TABLE` migration is approved.

![Databricks Catalog Explorer showing all six Silver Delta tables under batchtrace_dev.silver](screenshots/databricks/silver/silver_catalog_tables.png)
*`batchtrace_dev.silver` containing all six Delta tables (`silver_batches`, `silver_document_aliases`, `silver_documents`, `silver_pages`, `silver_quality_metrics`, `silver_quarantine`).*

![Databricks Jobs & Pipelines showing successful BatchTrace Silver Transformation runs](screenshots/databricks/jobs/silver_transformation_job_runs.png)
*Databricks Jobs & Pipelines view confirming three successful `BatchTrace Silver Transformation` job runs (`Succeeded`).*

### Gold Layer (`databricks/gold_views.sql`, `databricks/gold_views_deploy.sql`, `ingestion/gold.py`)
- Exposes six read-only views under `batchtrace_dev.gold` for search, batch lookup, cohort-separated summaries, and pipeline health monitoring.

![Databricks SQL Editor running SHOW TABLES IN batchtrace_dev.gold](screenshots/databricks/gold/gold_show_tables.png)
*Databricks SQL Editor confirming `SHOW TABLES IN batchtrace_dev.gold;` returns all 6 Gold views (`6 rows`, `0.065s`).*

---

## 6. Gold Analytics & Verified Query Outputs (Synthetic Dataset)

All screenshots below reflect live queries executed in Databricks SQL Editor against the **3 synthetic documents**, **3 extracted pages**, and **5 synthetic batch records** (`is_synthetic = true`).

### `document_search` (3 rows)
![Databricks SQL Editor output for SELECT * FROM batchtrace_dev.gold.document_search](screenshots/databricks/gold/gold_document_search.png)
*`SELECT * FROM batchtrace_dev.gold.document_search;` returning 3 unique canonical synthetic documents (`0.069s`).*

### `batch_search` (5 rows — distinct manufacturer preservation)
![Databricks SQL Editor output for SELECT * FROM batchtrace_dev.gold.batch_search](screenshots/databricks/gold/gold_batch_search.png)
*`SELECT * FROM batchtrace_dev.gold.batch_search;` returning 5 synthetic batch rows (`0.062s`). Note that shared batch number `SYN-402` (`SYN402`) remains separated across `Fictional Alpha Labs` and `Fictional Gamma Remedies`, and `SYN-510` displays clean extracted fields.*

### `pipeline_health` (1 row)
![Databricks SQL Editor output for SELECT * FROM batchtrace_dev.gold.pipeline_health](screenshots/databricks/gold/gold_pipeline_health.png)
*`SELECT * FROM batchtrace_dev.gold.pipeline_health;` returning 1 reconciled row (`0.053s`) with latest Bronze status `COMPLETED` (`discovered = 8`, `accepted = 8`).*

### `source_summary` (2 rows — synthetic cohort separation)
![Databricks SQL Editor output for SELECT * FROM batchtrace_dev.gold.source_summary](screenshots/databricks/gold/gold_source_summary.png)
*`SELECT * FROM batchtrace_dev.gold.source_summary;` returning 2 synthetic sources (`synthetic_state_unit`: 1 doc / 1 page / 1 batch / 1 missing date; `synthetic_demo_authority`: 2 docs / 2 pages / 4 batches / 0 missing dates, both marked `is_synthetic = true`).*

---

## 7. Technology Stack & Dependencies

- **Language & Runtime:** Python 3.11+ (verified locally on Python `3.12.10`)
- **Frontend & Visualization:** `streamlit>=1.40,<2.0`, `altair>=5.0,<7.0`, `pandas>=2.0,<4.0`
- **PDF & Local OCR Extraction:** `pypdf>=5.0,<7.0` (page-level text extraction), `pdfplumber>=0.11,<1.0` (table/batch extraction), `rapidocr-onnxruntime>=1.4,<2.0` (local in-memory OCR for scanned bills and camera labels)
- **Lakehouse & Warehouse:** Databricks Free Edition (Serverless Compute & `2X-Small` Serverless Starter SQL Warehouse), Unity Catalog, Delta Lake, PySpark, Databricks SQL, `databricks-sql-connector>=3.0,<5.0`, `databricks-sdk>=0.28,<1.0`
- **Hosting & Testing:** Render Web Service (`https://batchtrace-india.onrender.com`), `pytest>=8.0,<10.0`, Streamlit `AppTest`

---

## 8. Setup & Run Instructions

### Prerequisites
- Python 3.11+ (tested on Python 3.12.10)
- Git

### Local Setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

### Validate Configuration & Run Tests

```powershell
.\.venv\Scripts\python.exe -m backend.core.config --no-dotenv
.\.venv\Scripts\python.exe -m compileall -q app backend ingestion tests
git diff --check
.\.venv\Scripts\python.exe -m pytest -q
```

### Launch the Streamlit Application (`DEMO` mode)

```powershell
.\.venv\Scripts\python.exe -m streamlit run app/main.py
```

To configure `DATABRICKS` mode, set `BATCHTRACE_MODE=DATABRICKS`, `DATABRICKS_HOST`, `DATABRICKS_WAREHOUSE_ID` (or `DATABRICKS_HTTP_PATH`), `DATABRICKS_CATALOG`, `DATABRICKS_SCHEMA_SILVER`, `DATABRICKS_SCHEMA_GOLD`, and authentication (`DATABRICKS_AUTH_TYPE=oauth-m2m` with `DATABRICKS_CLIENT_ID` / `DATABRICKS_CLIENT_SECRET`) in `.env` (never commit `.env`). Optional cache tuning variables: `BATCHTRACE_CACHE_DIR` and `BATCHTRACE_CACHE_TTL_SECONDS`. See [docs/DATABRICKS_SETUP.md](docs/DATABRICKS_SETUP.md) and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

---

## 9. Testing & Verification

- **Local Automated Suite (`.\.venv\Scripts\python.exe -m pytest -q`):**
  - **285 passed, 1 skipped** (the `1` skipped test is the optional live Databricks integration test in `tests/integration/test_full_integration.py`, which is skipped when live workspace credentials / `BATCHTRACE_LIVE_DATABRICKS_TEST=1` are unavailable).
  - Covers unit tests across ingestion, PDF/batch extraction, bill upload & local RapidOCR, hybrid bill parsing, bulk verification, camera scanning, suspicious indicators, Ask BatchTrace chat assistant, vendor notification drafting, Bronze/Silver/Gold logic, repositories/caching, services, configuration, and Streamlit `AppTest` UI tests, plus synthetic end-to-end validation (`tests/e2e/test_synthetic_end_to_end.py`).
- **Live Databricks Verification (Synthetic Data Only):**
  - Verified `batchtrace_dev.bronze` (4 tables), `batchtrace_dev.silver` (6 tables), `BatchTrace Silver Transformation` job runs, and `batchtrace_dev.gold` (6 views + live SQL outputs) on synthetic fixtures.

---

## 10. Data Provenance, Synthetic-Data Disclaimer & Limitations

- **Official Source Status:** `data/sources/source_register.json` marks **CDSCO** as `PERMISSION_REQUIRED` and **IPC** as `NOT_VERIFIED`, both with `auto_ingestion_allowed = false`. No real regulatory documents have been automatically scraped or ingested.
- **Synthetic Data Separation:** All Databricks pipeline runs and query outputs shown above use fictional manufacturers, products, batch numbers, and `.example` URLs with `is_synthetic = true`.
- **Current Limitations:**
  - Public Render demo (`https://batchtrace-india.onrender.com`) runs against the Databricks Free Edition `2X-Small` SQL Warehouse; `/tmp` Gold cache is ephemeral across Render restarts and only warms after at least one successful live query (see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).
  - Databricks Apps deployment is prepared (`app.yaml`, [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)) as an alternative workspace-hosted target.
  - `silver_documents.extraction_status` defaults to `PENDING` when `bronze_documents` does not supply document-level extraction status, while `silver_pages.extraction_status` tracks `EXTRACTED` per page.
  - `already_persisted` and `within_batch_duplicates` are reported in `SilverQualityMetrics` and notebook stdout, not yet stored as columns in `silver_quality_metrics`.

---

## 11. Future Scope

- Onboard permitted public regulatory sources once explicit reuse permissions and terms are confirmed.
- Add opt-in delivery workflows (requiring explicit user confirmation) for vendor clarification drafts.
- Persist `already_persisted` and `within_batch_duplicates` columns in `silver_quality_metrics` via an approved Delta schema migration.

---

## 12. License

MIT License — see [LICENSE](LICENSE).
