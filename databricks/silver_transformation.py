# Databricks notebook source
# MAGIC %md
# MAGIC # BatchTrace India — Silver Layer Data Quality & Quarantine (PySpark + Delta Lake)
# MAGIC
# MAGIC **Status:** `NOT YET VERIFIED` in a live Databricks Free Edition workspace.
# MAGIC Run manually **after** Prompt 7 (`bronze_ingestion.py`) succeeds in your
# MAGIC workspace and you configure widgets pointing to your real Unity Catalog
# MAGIC catalog, Bronze schema, and Silver schema.
# MAGIC
# MAGIC **Compatibility:** Serverless / Spark Connect compatible (uses PySpark DataFrame
# MAGIC and Delta SQL APIs only — zero Spark RDD APIs).
# MAGIC
# MAGIC **Operational Note:** Run sequentially (single writer). Writes across the
# MAGIC Silver Delta tables are not a single multi-table transaction. If a write
# MAGIC fails mid-run, the notebook attempts to append an `execution_status = 'FAILED'`
# MAGIC audit row to `silver_quality_metrics` recording per-table `submitted_*` counts
# MAGIC and actual Delta `inserted_*` counts (or `null` if operation metrics are
# MAGIC unavailable), then re-raises the original error.

# COMMAND ----------

import json
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any

from pyspark.sql import functions as F  # pyrefly: ignore[missing-import]
from pyspark.sql import types as T  # pyrefly: ignore[missing-import]

if TYPE_CHECKING:
    dbutils: Any
    spark: Any

# Widget defaults are intentionally blank so no workspace identifiers are invented.
dbutils.widgets.text("catalog", "", "Unity Catalog Name")  # type: ignore[name-defined]
dbutils.widgets.text("schema_bronze", "", "Bronze Schema Name")  # type: ignore[name-defined]
dbutils.widgets.text("schema_silver", "", "Silver Schema Name")  # type: ignore[name-defined]
dbutils.widgets.text("pages_volume_path", "", "Optional Pages Volume Path")  # type: ignore[name-defined]
dbutils.widgets.text(
    "pages_relative_path",
    "",
    "Optional Page Extraction JSONL Path Relative to Volume",
)  # type: ignore[name-defined]
dbutils.widgets.text(
    "pages_is_synthetic",
    "",
    "Optional Page JSONL Synthetic Flag (true/false/blank)",
)  # type: ignore[name-defined]
dbutils.widgets.text("repo_root", "", "Optional Workspace Repo Root")  # type: ignore[name-defined]
dbutils.widgets.text("silver_run_id", "", "Optional Silver Run ID")  # type: ignore[name-defined]

catalog = dbutils.widgets.get("catalog").strip()  # type: ignore[name-defined]
schema_bronze = dbutils.widgets.get("schema_bronze").strip()  # type: ignore[name-defined]
schema_silver = dbutils.widgets.get("schema_silver").strip()  # type: ignore[name-defined]
pages_volume_path = dbutils.widgets.get("pages_volume_path").strip() or None  # type: ignore[name-defined]
pages_relative_path = dbutils.widgets.get("pages_relative_path").strip() or None  # type: ignore[name-defined]
pages_is_synthetic_raw = dbutils.widgets.get("pages_is_synthetic").strip().lower()  # type: ignore[name-defined]
repo_root = dbutils.widgets.get("repo_root").strip()  # type: ignore[name-defined]
silver_run_id = dbutils.widgets.get("silver_run_id").strip() or None  # type: ignore[name-defined]

if bool(pages_volume_path) != bool(pages_relative_path):
    raise ValueError(
        "Both 'pages_volume_path' and 'pages_relative_path' must be set together "
        "when loading optional page extraction JSONL (or leave both blank)."
    )

if pages_is_synthetic_raw == "":
    pages_is_synthetic = None
elif pages_is_synthetic_raw == "true":
    pages_is_synthetic = True
elif pages_is_synthetic_raw == "false":
    pages_is_synthetic = False
else:
    raise ValueError(
        "Widget 'pages_is_synthetic' must be 'true', 'false', or blank."
    )

if repo_root:
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
else:
    candidate_root = str(Path.cwd().parent)
    if candidate_root not in sys.path:
        sys.path.insert(0, candidate_root)

try:
    from ingestion.bronze import resolve_volume_file
    from ingestion.silver import SilverConfig, transform_to_silver
except ImportError as exc:
    raise ImportError(
        "Could not import 'ingestion.silver'. Sync the BatchTrace India repo into "
        "your Databricks Workspace and set the 'repo_root' widget to the repo root path. "
        f"Original import error: {exc}"
    ) from exc

config = SilverConfig(
    catalog=catalog,
    schema_bronze=schema_bronze,
    schema_silver=schema_silver,
    pages_volume_path=pages_volume_path,
)

# COMMAND ----------

SILVER_DOCUMENTS_SCHEMA = T.StructType(
    [
        T.StructField("document_id", T.StringType(), False),
        T.StructField("source_document_id", T.StringType(), True),
        T.StructField("source_id", T.StringType(), False),
        T.StructField("title", T.StringType(), True),
        T.StructField("agency", T.StringType(), True),
        T.StructField("category", T.StringType(), True),
        T.StructField("publication_date", T.StringType(), True),
        T.StructField("publication_date_original", T.StringType(), True),
        T.StructField("publication_date_parse_error", T.StringType(), True),
        T.StructField("source_url", T.StringType(), False),
        T.StructField("retrieved_at", T.StringType(), False),
        T.StructField("original_filename", T.StringType(), False),
        T.StructField("file_hash", T.StringType(), False),
        T.StructField("file_type", T.StringType(), False),
        T.StructField("extraction_status", T.StringType(), False),
        T.StructField("document_status", T.StringType(), False),
        T.StructField("source_verification_status", T.StringType(), True),
        T.StructField("permission_confirmed", T.BooleanType(), True),
        T.StructField("permission_reference", T.StringType(), True),
        T.StructField("permission_confirmed_date", T.StringType(), True),
        T.StructField("bronze_ingestion_run_id", T.StringType(), True),
        T.StructField("silver_run_id", T.StringType(), False),
        T.StructField("content_origin", T.StringType(), False),
        T.StructField("is_synthetic", T.BooleanType(), False),
        T.StructField("created_at", T.StringType(), False),
        T.StructField("updated_at", T.StringType(), False),
    ]
)

SILVER_DOCUMENT_ALIASES_SCHEMA = T.StructType(
    [
        T.StructField("alias_id", T.StringType(), False),
        T.StructField("alias_document_id", T.StringType(), False),
        T.StructField("canonical_document_id", T.StringType(), False),
        T.StructField("file_hash", T.StringType(), False),
        T.StructField("alias_source_id", T.StringType(), False),
        T.StructField("alias_source_url", T.StringType(), False),
        T.StructField("alias_source_document_id", T.StringType(), True),
        T.StructField("alias_retrieved_at", T.StringType(), False),
        T.StructField("alias_original_filename", T.StringType(), False),
        T.StructField("bronze_ingestion_run_id", T.StringType(), True),
        T.StructField("silver_run_id", T.StringType(), False),
        T.StructField("is_synthetic", T.BooleanType(), False),
    ]
)

SILVER_PAGES_SCHEMA = T.StructType(
    [
        T.StructField("page_id", T.StringType(), False),
        T.StructField("document_id", T.StringType(), False),
        T.StructField("original_document_id", T.StringType(), False),
        T.StructField("page_number", T.IntegerType(), False),
        T.StructField("extracted_text", T.StringType(), False),
        T.StructField("char_count", T.IntegerType(), False),
        T.StructField("extraction_status", T.StringType(), False),
        T.StructField("parser_version", T.StringType(), False),
        T.StructField("extracted_at", T.StringType(), False),
        T.StructField("silver_run_id", T.StringType(), False),
        T.StructField("content_origin", T.StringType(), False),
        T.StructField("is_synthetic", T.BooleanType(), False),
    ]
)

SILVER_BATCHES_SCHEMA = T.StructType(
    [
        T.StructField("batch_record_id", T.StringType(), False),
        T.StructField("product_name", T.StringType(), False),
        T.StructField("batch_number_original", T.StringType(), False),
        T.StructField("batch_number_normalized", T.StringType(), False),
        T.StructField("manufacturer", T.StringType(), False),
        T.StructField("manufacturing_date", T.StringType(), True),
        T.StructField("manufacturing_date_original", T.StringType(), True),
        T.StructField("manufacturing_date_parse_error", T.StringType(), True),
        T.StructField("expiry_date", T.StringType(), True),
        T.StructField("expiry_date_original", T.StringType(), True),
        T.StructField("expiry_date_parse_error", T.StringType(), True),
        T.StructField("failure_reason", T.StringType(), True),
        T.StructField("reporting_lab", T.StringType(), True),
        T.StructField("alert_month", T.StringType(), True),
        T.StructField("alert_month_original", T.StringType(), True),
        T.StructField("alert_month_parse_error", T.StringType(), True),
        T.StructField("list_type", T.StringType(), True),
        T.StructField("document_id", T.StringType(), False),
        T.StructField("original_document_id", T.StringType(), False),
        T.StructField("page_number", T.IntegerType(), False),
        T.StructField("continued_on_pages", T.StringType(), True),
        T.StructField("extraction_status", T.StringType(), False),
        T.StructField("original_extracted_row", T.StringType(), False),
        T.StructField("bronze_ingestion_run_id", T.StringType(), True),
        T.StructField("silver_run_id", T.StringType(), False),
        T.StructField("content_origin", T.StringType(), False),
        T.StructField("is_synthetic", T.BooleanType(), False),
        T.StructField("created_at", T.StringType(), False),
        T.StructField("updated_at", T.StringType(), False),
    ]
)

SILVER_QUARANTINE_SCHEMA = T.StructType(
    [
        T.StructField("quarantine_id", T.StringType(), False),
        T.StructField("silver_run_id", T.StringType(), False),
        T.StructField("quarantined_at", T.StringType(), False),
        T.StructField("entity_type", T.StringType(), False),
        T.StructField("source_record_id", T.StringType(), True),
        T.StructField("document_id", T.StringType(), True),
        T.StructField("source_id", T.StringType(), True),
        T.StructField("page_number", T.IntegerType(), True),
        T.StructField("rejection_code", T.StringType(), False),
        T.StructField("rejection_reason", T.StringType(), False),
        T.StructField("raw_record_json", T.StringType(), False),
        T.StructField("is_synthetic", T.BooleanType(), True),
    ]
)

# Existing 38-column Delta schema preserved for backward compatibility with live
# `silver_quality_metrics` tables; `already_persisted` and `within_batch_duplicates`
# are reported via `SilverQualityMetrics` until an explicit Delta schema migration.
SILVER_QUALITY_METRICS_SCHEMA = T.StructType(
    [
        T.StructField("silver_run_id", T.StringType(), False),
        T.StructField("processed_at", T.StringType(), False),
        T.StructField("target_catalog", T.StringType(), False),
        T.StructField("target_schema", T.StringType(), False),
        T.StructField("total", T.LongType(), False),
        T.StructField("valid", T.LongType(), False),
        T.StructField("invalid", T.LongType(), False),
        T.StructField("duplicates", T.LongType(), False),
        T.StructField("missing_source_url", T.LongType(), False),
        T.StructField("missing_date", T.LongType(), False),
        T.StructField("missing_date_valid_docs", T.LongType(), False),
        T.StructField("extraction_failures", T.LongType(), False),
        T.StructField("document_extraction_failures", T.LongType(), False),
        T.StructField("page_extraction_failures", T.LongType(), False),
        T.StructField("batch_extraction_failures", T.LongType(), False),
        T.StructField("documents_total", T.LongType(), False),
        T.StructField("documents_valid", T.LongType(), False),
        T.StructField("documents_invalid", T.LongType(), False),
        T.StructField("documents_duplicates", T.LongType(), False),
        T.StructField("pages_total", T.LongType(), False),
        T.StructField("pages_valid", T.LongType(), False),
        T.StructField("pages_invalid", T.LongType(), False),
        T.StructField("pages_duplicates", T.LongType(), False),
        T.StructField("batches_total", T.LongType(), False),
        T.StructField("batches_valid", T.LongType(), False),
        T.StructField("batches_invalid", T.LongType(), False),
        T.StructField("batches_duplicates", T.LongType(), False),
        T.StructField("submitted_documents", T.LongType(), False),
        T.StructField("submitted_document_aliases", T.LongType(), False),
        T.StructField("submitted_pages", T.LongType(), False),
        T.StructField("submitted_batches", T.LongType(), False),
        T.StructField("submitted_quarantine", T.LongType(), False),
        T.StructField("inserted_documents", T.LongType(), True),
        T.StructField("inserted_document_aliases", T.LongType(), True),
        T.StructField("inserted_pages", T.LongType(), True),
        T.StructField("inserted_batches", T.LongType(), True),
        T.StructField("inserted_quarantine", T.LongType(), True),
        T.StructField("execution_status", T.StringType(), False),
    ]
)

# COMMAND ----------

spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{config.catalog}`.`{config.schema_silver}`")  # type: ignore[name-defined]


def _load_existing_values(
    unquoted_table: str,
    quoted_table: str,
    column_name: str,
) -> set[str]:
    """Check table existence with an unquoted 3-part name, query with quoted SQL."""
    if not spark.catalog.tableExists(unquoted_table):  # type: ignore[name-defined]
        return set()
    rows = spark.sql(  # type: ignore[name-defined]
        f"SELECT DISTINCT `{column_name}` FROM {quoted_table} "
        f"WHERE `{column_name}` IS NOT NULL"
    ).collect()
    return {row[column_name] for row in rows}


def _load_existing_pairs(
    unquoted_table: str,
    quoted_table: str,
    key_col: str,
    value_col: str,
) -> dict[str, str]:
    if not spark.catalog.tableExists(unquoted_table):  # type: ignore[name-defined]
        return {}
    rows = spark.sql(  # type: ignore[name-defined]
        f"SELECT DISTINCT `{key_col}`, `{value_col}` FROM {quoted_table} "
        f"WHERE `{key_col}` IS NOT NULL AND `{value_col}` IS NOT NULL"
    ).collect()
    return {row[key_col]: row[value_col] for row in rows}


def _load_existing_page_owners(
    unquoted_table: str,
    quoted_table: str,
) -> dict[str, tuple[str, int]]:
    if not spark.catalog.tableExists(unquoted_table):  # type: ignore[name-defined]
        return {}
    rows = spark.sql(  # type: ignore[name-defined]
        f"SELECT DISTINCT `page_id`, `document_id`, `page_number` FROM {quoted_table} "
        "WHERE `page_id` IS NOT NULL AND `document_id` IS NOT NULL AND `page_number` IS NOT NULL"
    ).collect()
    return {
        row["page_id"]: (row["document_id"], int(row["page_number"]))
        for row in rows
    }


def _load_existing_doc_pages(
    unquoted_table: str,
    quoted_table: str,
) -> set[tuple[str, int]]:
    if not spark.catalog.tableExists(unquoted_table):  # type: ignore[name-defined]
        return set()
    rows = spark.sql(  # type: ignore[name-defined]
        f"SELECT DISTINCT `document_id`, `page_number` FROM {quoted_table} "
        "WHERE `document_id` IS NOT NULL AND `page_number` IS NOT NULL"
    ).collect()
    return {(row["document_id"], int(row["page_number"])) for row in rows}


def _load_bronze_rows(unquoted_table: str, quoted_table: str) -> list[dict]:
    if not spark.catalog.tableExists(unquoted_table):  # type: ignore[name-defined]
        return []
    df = spark.table(quoted_table)  # type: ignore[name-defined]
    str_cols = [f.name for f in df.schema.fields if isinstance(f.dataType, T.StringType)]
    for col_name in str_cols:
        if col_name not in ("raw_manifest_json", "raw_record_json"):
            df = df.withColumn(col_name, F.trim(F.col(col_name)))
    return [row.asDict(recursive=True) for row in df.collect()]


def _load_page_rows() -> list[dict]:
    if not pages_volume_path or not pages_relative_path:
        return []
    full_path = resolve_volume_file(pages_volume_path, pages_relative_path)
    df = spark.read.text(full_path)  # type: ignore[name-defined]
    parsed: list[dict] = []
    for row in df.collect():
        line = (row["value"] or "").rstrip("\r\n")
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            parsed.append(
                {
                    "parse_status": "MALFORMED",
                    "parse_error": f"Invalid page JSON: {exc.msg} (pos {exc.pos}).",
                    "raw_record_json": line,
                    "is_synthetic": pages_is_synthetic,
                }
            )
            continue
        if isinstance(obj, dict):
            parsed.append(obj)
        else:
            parsed.append(
                {
                    "parse_status": "MALFORMED",
                    "parse_error": f"Expected JSON object for page record, got {type(obj).__name__}.",
                    "raw_record_json": line,
                    "is_synthetic": pages_is_synthetic,
                }
            )
    return parsed


def _read_delta_history_version(quoted_table: str) -> int | None:
    """Capture the latest Delta history version before a MERGE, or None if unavailable."""
    try:
        hist = spark.sql(f"DESCRIBE HISTORY {quoted_table} LIMIT 1").collect()  # type: ignore[name-defined]
        if not hist:
            return None
        version = hist[0]["version"]
        if isinstance(version, bool) or not isinstance(version, int) or version < 0:
            return None
        return version
    except Exception:
        return None


def _parse_non_negative_int(value: object) -> int | None:
    """Parse a non-negative integer strictly, rejecting booleans and malformed values."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            try:
                parsed = int(stripped)
            except ValueError:
                return None
            return parsed if parsed >= 0 else None
    return None


def _read_last_merge_inserted_count(
    quoted_table: str,
    pre_merge_version: int | None,
) -> int | None:
    """Read Delta operationMetrics.numTargetRowsInserted strictly for the executed MERGE.

    Verifies that:
    - `pre_merge_version` was captured before MERGE.
    - Latest history version is strictly greater than `pre_merge_version`.
    - Latest history operation is exactly `"MERGE"`.
    - `operationMetrics` is a `dict`.
    - `numTargetRowsInserted` is a non-negative integer (booleans rejected).

    Limitation: relies on single-writer sequential execution. Under concurrent
    writers, another writer's MERGE could land between our MERGE and DESCRIBE HISTORY.
    Returns None whenever any verification step fails or history inspection errors.
    """
    if pre_merge_version is None:
        return None
    try:
        hist = spark.sql(f"DESCRIBE HISTORY {quoted_table} LIMIT 1").collect()  # type: ignore[name-defined]
        if not hist:
            return None
        entry = hist[0]
        version = entry["version"]
        if isinstance(version, bool) or not isinstance(version, int):
            return None
        if version <= pre_merge_version:
            return None
        if entry["operation"] != "MERGE":
            return None
        op_metrics = entry["operationMetrics"]
        if not isinstance(op_metrics, dict):
            return None
        return _parse_non_negative_int(op_metrics.get("numTargetRowsInserted"))
    except Exception:
        return None


def _merge_delta_table(
    rows: list[dict],
    schema: T.StructType,
    unquoted_table: str,
    quoted_table: str,
    on_clause: str,
    temp_view_name: str,
) -> tuple[int, int | None]:
    """Idempotently insert new rows using Delta MERGE INTO.

    Returns `(submitted_count, inserted_count_or_none)`.
    Single-writer assumption: concurrent MERGE operations are not supported.
    """
    if not spark.catalog.tableExists(unquoted_table):  # type: ignore[name-defined]
        df = spark.createDataFrame(rows, schema=schema)  # type: ignore[name-defined]
        df.write.format("delta").mode("append").saveAsTable(quoted_table)
        return len(rows), len(rows)
    if not rows:
        return 0, 0
    df = spark.createDataFrame(rows, schema=schema)  # type: ignore[name-defined]
    pre_merge_version = _read_delta_history_version(quoted_table)
    df.createOrReplaceTempView(temp_view_name)
    spark.sql(  # type: ignore[name-defined]
        f"""
        MERGE INTO {quoted_table} AS target
        USING {temp_view_name} AS source
        ON {on_clause}
        WHEN NOT MATCHED THEN INSERT *
        """
    )
    return len(rows), _read_last_merge_inserted_count(quoted_table, pre_merge_version)


bronze_docs = _load_bronze_rows(
    config.unquoted_bronze_documents_table,
    config.qualified_bronze_documents_table,
)
bronze_batches = _load_bronze_rows(
    config.unquoted_bronze_batch_records_table,
    config.qualified_bronze_batch_records_table,
)
bronze_pages = _load_page_rows()

existing_doc_ids = _load_existing_values(
    config.unquoted_silver_documents_table,
    config.qualified_silver_documents_table,
    "document_id",
)
existing_hash_to_doc_id = _load_existing_pairs(
    config.unquoted_silver_documents_table,
    config.qualified_silver_documents_table,
    "file_hash",
    "document_id",
)
existing_alias_to_canonical = _load_existing_pairs(
    config.unquoted_silver_document_aliases_table,
    config.qualified_silver_document_aliases_table,
    "alias_document_id",
    "canonical_document_id",
)
existing_alias_ids = _load_existing_values(
    config.unquoted_silver_document_aliases_table,
    config.qualified_silver_document_aliases_table,
    "alias_id",
)
existing_page_ids = _load_existing_values(
    config.unquoted_silver_pages_table,
    config.qualified_silver_pages_table,
    "page_id",
)
existing_doc_pages = _load_existing_doc_pages(
    config.unquoted_silver_pages_table,
    config.qualified_silver_pages_table,
)
existing_page_id_to_doc_page = _load_existing_page_owners(
    config.unquoted_silver_pages_table,
    config.qualified_silver_pages_table,
)
existing_batch_ids = _load_existing_values(
    config.unquoted_silver_batches_table,
    config.qualified_silver_batches_table,
    "batch_record_id",
)

result = transform_to_silver(
    bronze_docs,
    config=config,
    bronze_pages=bronze_pages,
    bronze_batches=bronze_batches,
    existing_document_ids=existing_doc_ids,
    existing_hash_to_document_id=existing_hash_to_doc_id,
    existing_alias_to_canonical=existing_alias_to_canonical,
    existing_alias_ids=existing_alias_ids,
    existing_page_ids=existing_page_ids,
    existing_doc_pages=existing_doc_pages,
    existing_page_id_to_doc_page=existing_page_id_to_doc_page,
    existing_batch_record_ids=existing_batch_ids,
    pages_is_synthetic=pages_is_synthetic,
    silver_run_id=silver_run_id,
)

# COMMAND ----------

metrics_row = dict(result.metrics_row)
try:
    sub, ins = _merge_delta_table(
        list(result.document_rows),
        SILVER_DOCUMENTS_SCHEMA,
        config.unquoted_silver_documents_table,
        config.qualified_silver_documents_table,
        "target.`document_id` = source.`document_id`",
        "_silver_documents_stage",
    )
    metrics_row["submitted_documents"] = sub
    metrics_row["inserted_documents"] = ins

    sub, ins = _merge_delta_table(
        list(result.document_alias_rows),
        SILVER_DOCUMENT_ALIASES_SCHEMA,
        config.unquoted_silver_document_aliases_table,
        config.qualified_silver_document_aliases_table,
        "target.`alias_id` = source.`alias_id`",
        "_silver_document_aliases_stage",
    )
    metrics_row["submitted_document_aliases"] = sub
    metrics_row["inserted_document_aliases"] = ins

    sub, ins = _merge_delta_table(
        list(result.page_rows),
        SILVER_PAGES_SCHEMA,
        config.unquoted_silver_pages_table,
        config.qualified_silver_pages_table,
        (
            "target.`page_id` = source.`page_id` OR "
            "(target.`document_id` = source.`document_id` "
            "AND target.`page_number` = source.`page_number`)"
        ),
        "_silver_pages_stage",
    )
    metrics_row["submitted_pages"] = sub
    metrics_row["inserted_pages"] = ins

    sub, ins = _merge_delta_table(
        list(result.batch_rows),
        SILVER_BATCHES_SCHEMA,
        config.unquoted_silver_batches_table,
        config.qualified_silver_batches_table,
        "target.`batch_record_id` = source.`batch_record_id`",
        "_silver_batches_stage",
    )
    metrics_row["submitted_batches"] = sub
    metrics_row["inserted_batches"] = ins

    sub, ins = _merge_delta_table(
        list(result.quarantine_rows),
        SILVER_QUARANTINE_SCHEMA,
        config.unquoted_silver_quarantine_table,
        config.qualified_silver_quarantine_table,
        "target.`quarantine_id` = source.`quarantine_id`",
        "_silver_quarantine_stage",
    )
    metrics_row["submitted_quarantine"] = sub
    metrics_row["inserted_quarantine"] = ins

    metrics_row["execution_status"] = "COMPLETED"
    (
        spark.createDataFrame([metrics_row], schema=SILVER_QUALITY_METRICS_SCHEMA)  # type: ignore[name-defined]
        .write.format("delta")
        .mode("append")
        .saveAsTable(config.qualified_silver_quality_metrics_table)
    )
except Exception:
    metrics_row["execution_status"] = "FAILED"
    try:
        (
            spark.createDataFrame([metrics_row], schema=SILVER_QUALITY_METRICS_SCHEMA)  # type: ignore[name-defined]
            .write.format("delta")
            .mode("append")
            .saveAsTable(config.qualified_silver_quality_metrics_table)
        )
    except Exception:
        pass
    raise

m = result.metrics
print(f"Silver run ID: {m.silver_run_id}")
print(
    f"Overall -> total={m.total}, valid={m.valid}, "
    f"invalid={m.invalid}, duplicates={m.duplicates} "
    f"(already_persisted={m.already_persisted}, "
    f"within_batch_duplicates={m.within_batch_duplicates})"
)
print(
    f"Docs -> total={m.documents_total}, valid={m.documents_valid}, "
    f"invalid={m.documents_invalid}, duplicates={m.documents_duplicates}, "
    f"aliases={len(result.document_alias_rows)}"
)
print(
    f"Pages -> total={m.pages_total}, valid={m.pages_valid}, "
    f"invalid={m.pages_invalid}, duplicates={m.pages_duplicates}"
)
print(
    f"Batches -> total={m.batches_total}, valid={m.batches_valid}, "
    f"invalid={m.batches_invalid}, duplicates={m.batches_duplicates}"
)
print(
    f"Quality flags -> missing_source_url={m.missing_source_url}, "
    f"missing_date={m.missing_date}, missing_date_valid_docs={m.missing_date_valid_docs}, "
    f"extraction_failures={m.extraction_failures} "
    f"(docs={m.document_extraction_failures}, pages={m.page_extraction_failures}), "
    f"batch_extraction_failures={m.batch_extraction_failures}"
)
