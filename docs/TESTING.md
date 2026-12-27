# BatchTrace India — Testing Guide

> **Live Databricks test status:** `NOT VERIFIED` — All normal test runs execute locally without network access or real Databricks credentials. Live Databricks tests are explicitly isolated behind `@pytest.mark.live_databricks` and skip unless `BATCHTRACE_LIVE_DATABRICKS_TEST=1` is set.

## 1. Test Directory Structure

```text
tests/
  unit/
    test_analytics.py             # AnalyticsService reconciliation, cohort separation, zero-denominator safety
    test_batch_extractor.py       # Medicine batch-level PDF table extraction & quarantine rules
    test_bronze.py                # Bronze SQL identifiers, Volume paths, manifest & raw batch idempotency
    test_config.py                # Environment configuration, .env isolation, CLI safety
    test_databricks_repository.py # DatabricksRepository settings, auth, timeouts, SQL binding, errors
    test_evidence_export.py       # EvidenceService URL/page/batch checks & ExportService CSV sanitization
    test_gold.py                  # Gold analytics views, chronological timestamps, reconciliation, parity
    test_ingestion.py             # File validation (PDF/CSV/XLSX), SHA-256, deduplication, quarantine
    test_models.py                # Canonical models & date/metadata normalization
    test_pdf_extractor.py         # Page-level PDF text extraction, OCR_PENDING, encryption/corruption
    test_pipeline_health.py       # PipelineHealthService 3-dimension separation & partial-failure handling
    test_search_service.py        # Document/batch search, literal escaping, sorting, pagination
    test_silver.py                # Silver deduplication, alias cycle guard, quarantine, Delta metrics
    test_smoke.py                 # Milestone 1 module imports, defaults, and scope disclaimer
    test_sources.py               # Official source register, fail-closed guards, permission evidence
    test_ui.py                    # Streamlit AppTest across all 6 views, exports, errors, and state
  integration/
    test_full_integration.py      # End-to-end DEMO workflows, mocked Databricks SQL, retry, & live opt-in
  e2e/                            # Reserved for future live end-to-end verification
```

## 2. Running All Safe Local Tests

All local unit and mocked integration tests run with zero external credentials:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Tests marked `live_databricks` are automatically skipped during ordinary runs unless explicitly enabled.

## 3. Running Individual Test Groups

```powershell
# Unit tests only
.\.venv\Scripts\python.exe -m pytest tests/unit -q

# Integration tests (mocked Databricks + DEMO end-to-end)
.\.venv\Scripts\python.exe -m pytest tests/integration -q

# Streamlit UI AppTest suite
.\.venv\Scripts\python.exe -m pytest tests/unit/test_ui.py -q

# Excluding live_databricks explicitly
.\.venv\Scripts\python.exe -m pytest -m "not live_databricks" -q
```

## 4. Live Databricks Tests (Explicit Opt-In Only)

Live workspace tests carry `@pytest.mark.live_databricks` (registered in `pyproject.toml`) and require:

- `BATCHTRACE_LIVE_DATABRICKS_TEST=1`
- `BATCHTRACE_MODE=DATABRICKS`
- `DATABRICKS_HOST` and `DATABRICKS_HTTP_PATH`
- Valid authentication environment variables (`DATABRICKS_AUTH_TYPE`, plus `DATABRICKS_TOKEN` or OAuth M2M/U2M setup)

To run live tests explicitly (read-only diagnostic `SELECT 1` only):

```powershell
$env:BATCHTRACE_LIVE_DATABRICKS_TEST = "1"
.\.venv\Scripts\python.exe -m pytest -m live_databricks -v
```

### Expected Skip Behavior

When `BATCHTRACE_LIVE_DATABRICKS_TEST` is unset or not `"1"`, `live_databricks` tests report `SKIPPED` with reason:
`Live Databricks workspace test skipped unless BATCHTRACE_LIVE_DATABRICKS_TEST=1 is explicitly set.`
Skipped tests are **never** counted or reported as passed, and never fall back to `DEMO` or mocks.

## 5. Known Test Limitations

- **Live Databricks workspace execution:** `NOT VERIFIED` — SQL queries against `document_search`, `batch_search`, `agency_summary`, `category_summary`, `source_summary`, `pipeline_health`, and `silver_pages` are verified using mocked connectors and schema-parity tests, not a live Databricks SQL Warehouse.
- **Interactive browser rendering:** Verified programmatically via Streamlit `AppTest`; interactive Chrome DevTools visual inspection requires an active Chrome remote-debugging session.
