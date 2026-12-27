# Databricks Bronze Layer — Instructions & Expected Schemas

**Live workspace execution status:** **`NOT YET VERIFIED`**
Local transformation logic is implemented and unit-tested in [`ingestion/bronze.py`](../ingestion/bronze.py). Actual Delta Lake / PySpark execution lives in [`databricks/bronze_ingestion.py`](bronze_ingestion.py) and must be run in your own Databricks Free Edition workspace.

> **Important:** Do **not** commit real catalog names, workspace URLs, credentials, or downloaded regulatory PDFs to Git.

---

## 1. Prerequisites

1. Complete the owner readiness checks in [`docs/DATABRICKS_SETUP.md`](../docs/DATABRICKS_SETUP.md).
2. Confirm a Unity Catalog schema (`<catalog>.<schema_bronze>`) and Volume (`/Volumes/<catalog>/<schema_bronze>/<volume_name>`) exist and are writable in your workspace.
3. Upload permitted raw inputs and the validated Prompt 6 manifest (`manifests/ingestion_manifest.jsonl`) into the Volume. *(Use clearly labeled synthetic test data when validating the pipeline before real source permissions are confirmed.)*
4. Sync or upload the repository folder into your Databricks Workspace (so the notebook can import `ingestion.bronze`).

---

## 2. Running `bronze_ingestion.py`

1. Import or open `databricks/bronze_ingestion.py` as a Python notebook in Databricks.
2. Attach serverless compute (Free Edition is serverless-only; the notebook uses Spark Connect-compatible DataFrame and Delta SQL APIs only — zero RDD calls).
3. Populate the notebook widgets (**no default workspace identifiers are hardcoded**):
   - `catalog`: your real Unity Catalog name
   - `schema_bronze`: your real Bronze schema name
   - `volume_path`: e.g. `/Volumes/<your_catalog>/<your_schema>/<your_volume>`
   - `manifest_relative_path`: default `manifests/ingestion_manifest.jsonl`
   - `batch_relative_path`: *(optional)* relative path to raw batch-record JSONL inputs (used once Prompt 8B outputs batch rows)
   - `repo_root`: workspace path to the repository root (if auto-detection via `Path.cwd().parent` does not match)
   - `ingestion_run_id`: *(optional)* custom run identifier; auto-generated UTC ID if blank
4. Run all cells and record actual counts printed in the final cell (`discovered`, `accepted`, `duplicates`, `rejected`, `written`, per-table counts, and malformed counts).
5. Capture real Databricks table/run screenshots in `screenshots/` only after actual execution succeeds.

---

## 3. Append-Only & Safe Re-Run Behavior

- All four Bronze Delta tables are written with `.mode("append")` — **never** `overwrite` or `DROP TABLE`.
- **`bronze_ingestion_manifest`:** Appends every manifest line on each run (including `ACCEPTED`, `DUPLICATE`, `QUARANTINED`, `REJECTED`, and `MALFORMED`). Re-running against an already-ingested `content_hash` marks `is_duplicate_in_bronze = true`.
- **`bronze_documents`:** Reads distinct `content_hash` values already in `bronze_documents` and appends **only new accepted hashes** — safe to re-run without duplicating accepted document records.
- **`bronze_raw_batch_records`:** Reads distinct `raw_batch_record_id` values already in `bronze_raw_batch_records` and appends **only new raw batch rows**. Malformed JSON lines are preserved with `parse_status = 'MALFORMED'` rather than silently dropped.
- **`bronze_pipeline_runs`:** Appends one audit summary row per execution.

---

## 4. Expected Delta Table Schemas

All tables are created under `<catalog>.<schema_bronze>`.

### 4.1 `bronze_ingestion_manifest`
| Column | Type | Nullable | Notes |
| --- | --- | :---: | --- |
| `bronze_ingestion_run_id` | `STRING` | No | Bronze notebook run ID |
| `bronze_ingested_at` | `STRING` | No | UTC ISO-8601 timestamp |
| `manifest_line_number` | `INT` | No | 1-based source line number |
| `parse_status` | `STRING` | No | `OK` or `MALFORMED` |
| `parse_error` | `STRING` | Yes | Parse/validation error detail |
| `source_ingestion_run_id` | `STRING` | Yes | Original Prompt 6 run ID |
| `manifest_status` | `STRING` | No | `ACCEPTED`, `DUPLICATE`, `QUARANTINED`, `REJECTED`, `MALFORMED`, etc. |
| `document_id` | `STRING` | Yes | Internal deterministic ID |
| `source_id` | `STRING` | Yes | Registered source identifier |
| `regulator` | `STRING` | Yes | Regulator organization name |
| `source_verification_status` | `STRING` | Yes | `VERIFIED`, `PERMISSION_REQUIRED`, `NOT_VERIFIED` |
| `source_document_id` | `STRING` | Yes | Regulator-provided identifier (never overwritten) |
| `source_filename` | `STRING` | Yes | Original filename |
| `source_url` | `STRING` | Yes | Original official URL |
| `retrieved_at` | `STRING` | Yes | Retrieval timestamp |
| `publication_date` | `STRING` | Yes | Nullable; never invented |
| `content_hash` | `STRING` | Yes | SHA-256 hex digest |
| `file_size_bytes` | `BIGINT` | Yes | Original byte size |
| `detected_type` | `STRING` | Yes | `pdf`, `csv`, `xlsx` |
| `mime_type` | `STRING` | Yes | Detected MIME type |
| `stored_path` | `STRING` | Yes | Archived/quarantined path |
| `metadata_path` | `STRING` | Yes | Provenance sidecar path |
| `duplicate_of_document_id` | `STRING` | Yes | Existing doc ID for duplicates |
| `error_code` | `STRING` | Yes | Prompt 6 error code |
| `error_detail` | `STRING` | Yes | Error explanation |
| `permission_confirmed` | `BOOLEAN` | Yes | Auditable confirmation flag |
| `permission_reference` | `STRING` | Yes | Auditable permission reference |
| `permission_confirmed_date` | `STRING` | Yes | `YYYY-MM-DD` confirmation date |
| `is_synthetic` | `BOOLEAN` | Yes | Explicit synthetic-data label |
| `is_duplicate_in_bronze` | `BOOLEAN` | No | `true` on duplicate manifest events/re-runs |
| `notes` | `STRING` | Yes | Optional notes |
| `raw_record_json` | `STRING` | No | Exact raw manifest line preserved |

### 4.2 `bronze_documents`
Contains one append-only row per newly accepted document (`content_hash`), carrying `bronze_ingestion_run_id`, `bronze_ingested_at`, `document_id`, `source_id`, `regulator`, `source_verification_status`, `source_document_id`, `source_filename`, `source_url`, `retrieved_at`, `publication_date`, `content_hash`, `file_size_bytes`, `detected_type`, `mime_type`, `stored_path`, `metadata_path`, `permission_confirmed`, `permission_reference`, `permission_confirmed_date`, `is_synthetic`, `notes`, and `raw_manifest_json`.

### 4.3 `bronze_raw_batch_records`
Contains one append-only row per distinct raw batch-level JSONL line (populated once Prompt 8B supplies raw batch records), carrying `bronze_ingestion_run_id`, `bronze_ingested_at`, `raw_batch_record_id`, `batch_line_number`, `parse_status`, `parse_error`, `document_id`, `source_id`, `source_filename`, `content_hash`, `page_number`, `is_synthetic`, and `raw_record_json`.

### 4.4 `bronze_pipeline_runs`
Contains one append-only audit row per Bronze run with target coordinates (`target_catalog`, `target_schema`, `volume_path`), reconciled counts (`discovered`, `accepted`, `duplicates`, `rejected`, `written`), per-table row counts, malformed-line counts, and `execution_status`.

---

## 5. Known Limitations & Operational Requirements

- Not yet executed inside a live Databricks Free Edition workspace (`BLOCKED / NOT VERIFIED` pending owner workspace configuration and Volume upload).
- **Single-writer sequential execution required:** Run `bronze_ingestion.py` sequentially (one execution at a time). Concurrent runs race between `tableExists`/hash lookups and `.mode("append")` writes and could append duplicate `content_hash` rows to `bronze_documents`.
- **Partial-write behavior:** Writes across the four Delta tables are not a single multi-table transaction. If a later table write fails after `bronze_ingestion_manifest` succeeds, the manifest rows remain appended for auditability and the notebook attempts to record an `execution_status = 'FAILED'` row in `bronze_pipeline_runs` before re-raising.
- **Schema creation privilege:** `CREATE SCHEMA IF NOT EXISTS` assumes the executing identity has permission to create or access `<catalog>.<schema_bronze>`. On restricted accounts, pre-create the schema or confirm `CREATE SCHEMA` / `USE SCHEMA` privileges beforehand.
- Collects manifest/batch lines via `spark.read.text(...).collect()`, which is appropriate for Free Edition prototype scale (compact datasets). Large-scale production ingestion would require distributed Spark-native JSON parsing.
- `bronze_raw_batch_records` receives real inputs after PDF batch table extraction is implemented in Prompt 8B.
