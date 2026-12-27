# BatchTrace India — End-to-End Validation Results

> **Important Notice:** All records used in this validation are **SYNTHETIC** test fixtures generated inside temporary pytest directories (`tmp_path`). They are **NOT** real CDSCO, IPC, or regulatory findings.
>
> **Live Databricks status:** `NOT VERIFIED` — No live Databricks workspace connection, SQL execution, or resource creation occurred.

---

## A. Synthetic Fixture Details

- **Fixture generator:** `_build_synthetic_e2e_pdf()` in [test_synthetic_end_to_end.py](file:///d:/batchtrace-india/tests/e2e/test_synthetic_end_to_end.py) (2-page PDF 1.4 with ruled grid tables and multi-line wrapped cells).
- **Source identity:** `synthetic_e2e_source` (`https://example.invalid/synthetic/e2e_alert.pdf`, `is_synthetic=True`).
- **Page 1 rows:**
  1. `SynthPara 500 Tablet` — Batch `SYN-901`, `Fictional Alpha Labs`, `01/2026`–`12/2027`, `Assay variance (SYNTHETIC)`, `Synth Lab A` (expected `ACCEPTED`).
  2. `SynthAmox 250\nCapsule` + wrapped continuation row (`Wrapped Strength`, `(SYNTHETIC)`) — Batch `SYN-902/A`, `Fictional Beta Pharma`, `02/2026`–`01/2028` (expected `ACCEPTED`, merged).
  3. `Ambiguous Synth Syrup` — missing `Batch No` with non-empty `Sl No=3`, `Fictional Gamma Corp` (expected `QUARANTINED`).
- **Page 2 rows:**
  1. `SynthCip 500 Tablet` — Batch `SYN 901` (normalized `SYN901`), `Fictional Delta Remedies`, `04/2026`–`03/2028`, `Labeling note (SYNTHETIC)`, `Synth Lab D` (expected `ACCEPTED`, distinct from `Fictional Alpha Labs`).

---

## B. Local Ingestion Workflow

| Test case | Expected result | Actual result | Status | Evidence/log reference |
| --- | --- | --- | --- | --- |
| File validation & SHA-256 (`ingest_file`) | `ACCEPTED`, exact SHA-256, read-only stored PDF | `ACCEPTED`, SHA-256 matched `compute_sha256`, file stored | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |
| Duplicate re-ingestion (`ingest_file`) | Second identical PDF marked `DUPLICATE` | `DUPLICATE` returned | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |
| PDF page extraction (`extract_pdf_pages`) | 2 pages extracted with 1-based page numbers `[1, 2]` | `page_count == 2`, `pages == [1, 2]` | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |
| Batch table extraction (`extract_batch_records`) | 3 `ACCEPTED` (incl. wrapped row + shared `SYN901`), 1 `QUARANTINED` | `accepted_records == 3`, `quarantined_records == 1` | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |

---

## C. Bronze / Silver / Gold Validation

| Test case | Expected result | Actual result | Status | Evidence/log reference |
| --- | --- | --- | --- | --- |
| Bronze preparation (`prepare_bronze_batch`) | 1 document row written, 4 raw batch rows written, 0 rejected | `document_rows_written == 1`, `batch_rows_written == 4`, `rejected == 0` | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |
| Silver transformation & quarantine (`transform_to_silver`) | 1 doc, 2 pages, 3 valid batches, 1 quarantined row | `document_rows=1`, `page_rows=2`, `batch_rows=3`, `quarantine_rows=1` | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |
| Gold construction & reconciliation (`build_gold_layer`) | 1 `document_search`, 3 `batch_search`, `all_reconciled=True` | `document_search=1`, `batch_search=3`, `all_reconciled=True` | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |

---

## D. Repository & Service Workflows

| Test case | Expected result | Actual result | Status | Evidence/log reference |
| --- | --- | --- | --- | --- |
| Batch search (`SYN-901`) across manufacturers | Both `Fictional Alpha Labs` (p.1) and `Fictional Delta Remedies` (p.2) returned | `total_count == 2`, both manufacturers & pages `[1, 2]` preserved | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |
| Filtered CSV export (`ExportService`) | 2 sanitized synthetic CSV rows with both manufacturers | `exported_count == 2`, both manufacturers present | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |
| Built-in `DEMO` repository workflows | Search, evidence, analytics, health, and export pass on `DemoBatchTraceRepository` | All 7 service assertions passed | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_demo_repository_service_workflows` |
| Mocked `DATABRICKS` parameterized SQL & retry | Parameter binding `:doc_query`, connection close, bounded transient retry | Passed with fake connector | `PASS` | `tests/integration/test_full_integration.py` |

---

## E. Streamlit UI Workflows (`AppTest`)

| Test case | Expected result | Actual result | Status | Evidence/log reference |
| --- | --- | --- | --- | --- |
| App startup & `DEMO` mode banner | Disclaimer, `DEMO MODE`, `SYNTHETIC DATA`, 6 nav sections | Rendered cleanly | `PASS` | `tests/unit/test_ui.py`, `tests/e2e/test_synthetic_end_to_end.py` |
| Pipeline-fed Overview in `AppTest` | Displays `1` document & `3` accepted batches from real Gold output | `>1<` and `>3<` rendered | `PASS` | `tests/e2e/test_synthetic_end_to_end.py::test_full_synthetic_pdf_to_ui_and_csv_end_to_end` |
| Document Explorer, Batch Search, Evidence, Export, Monitor | Search, filters, page nav, batch-to-doc, CSV export, degraded health | All 23 UI tests passed | `PASS` | `tests/unit/test_ui.py` |

---

## F. Databricks Live Workflow (`NOT VERIFIED`)

| Test case | Expected result | Actual result | Status | Evidence/log reference |
| --- | --- | --- | --- | --- |
| 1. Workspace & SQL Warehouse configuration | Valid `DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH`, auth | Not configured/accessed in this environment | `NOT VERIFIED` | `docs/DATABRICKS_SETUP.md` |
| 2. Unity Catalog catalog/schema readiness | Catalog & bronze/silver/gold schemas accessible | Not executed | `NOT VERIFIED` | `docs/INTEGRATION_GAPS.md` |
| 3. Bronze table availability | `bronze_documents`, `bronze_raw_batch_records`, etc. populated | Not executed | `NOT VERIFIED` | `databricks/bronze_ingestion.py` |
| 4. Silver transformation execution | Silver Delta tables & quarantine populated | Not executed | `NOT VERIFIED` | `databricks/silver_transformation.py` |
| 5. Gold views availability | 6 Gold views created and queryable | Not executed | `NOT VERIFIED` | `databricks/gold_views.sql` |
| 6. SQL repository connectivity (`SELECT 1`) | `Databricks Connectivity: VERIFIED` | Skipped (`BATCHTRACE_LIVE_DATABRICKS_TEST` unset) | `NOT VERIFIED` | `tests/integration/test_full_integration.py::test_optional_live_databricks_connectivity_when_explicitly_enabled` |
| 7. Parameterized document & batch searches | Live Gold SQL queries succeed | Not executed | `NOT VERIFIED` | `backend/repositories/databricks.py` |
| 8. Live Streamlit `DATABRICKS`-mode verification | UI displays live Databricks data | Not executed | `NOT VERIFIED` | `app/main.py` |

---

## G. Defects Discovered and Root Causes

- **Production defects discovered during Prompt 21:** None. All production modules (`ingest_file`, `extract_pdf_pages`, `extract_batch_records`, `prepare_bronze_batch`, `transform_to_silver`, `build_gold_layer`, repository adapters, services, and Streamlit UI) executed end-to-end without requiring production code changes.
- **Test-authoring adjustments made while building the new E2E test:** Aligned initial test calls with the actual production signatures (`IngestionConfig.storage_root`, `IngestionRequest.file_path`, `IngestionRecord.stored_path`, `extract_pdf_pages(Path(...))`, `BatchExtractionResult.accepted_records`, `batch_record_to_bronze_dict(...)`, `BronzeConfig.volume_path`, `BronzeRunMetrics`, `transform_to_silver(...)`, `GoldReconciliation.all_reconciled`, and `GoldBuildResult.pipeline_health`).

## H. Fixes and Regression Tests

- Added [test_synthetic_end_to_end.py](file:///d:/batchtrace-india/tests/e2e/test_synthetic_end_to_end.py) (`2` E2E tests) covering the full synthetic PDF → ingestion → PDF/batch extraction → Bronze → Silver → Gold → repository → services → CSV export → Streamlit `AppTest` pipeline.

## I. Remaining Blockers

- **Live Databricks workspace access & execution** remains `NOT VERIFIED` until the owner configures workspace credentials and deploys the Bronze/Silver/Gold notebooks and SQL views.
- **Interactive Chrome browser inspection** remains unrun because Chrome remote debugging (`DevToolsActivePort`) was not active in this environment (UI verified via Streamlit `AppTest`).

## J. Overall Acceptance Decision

**ACCEPTED WITH DOCUMENTED BLOCKERS** — Complete local end-to-end workflow is verified (`213 passed, 1 skipped`), while live Databricks workspace execution remains `NOT VERIFIED` per project boundary.
