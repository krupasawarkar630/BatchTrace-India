# Databricks notebook source
# MAGIC %md
# MAGIC # BatchTrace India — Bronze Layer Ingestion (PySpark + Delta Lake)
# MAGIC
# MAGIC **Status:** `NOT YET VERIFIED` in a live Databricks Free Edition workspace.
# MAGIC Run manually after configuring widget values pointing to your real Unity Catalog
# MAGIC catalog, Bronze schema, and Volume containing validated ingestion manifests.
# MAGIC
# MAGIC **Compatibility:** Serverless / Spark Connect compatible (uses PySpark DataFrame
# MAGIC and Delta SQL APIs only — zero Spark RDD APIs).

# COMMAND ----------

from pathlib import Path
import sys

from pyspark.sql import types as T

# Widget defaults are intentionally blank so no workspace identifiers are invented.
dbutils.widgets.text("catalog", "", "Unity Catalog Name")  # type: ignore[name-defined]
dbutils.widgets.text("schema_bronze", "", "Bronze Schema Name")  # type: ignore[name-defined]
dbutils.widgets.text("volume_path", "", "Unity Catalog Volume Path")  # type: ignore[name-defined]
dbutils.widgets.text(
    "manifest_relative_path",
    "manifests/ingestion_manifest.jsonl",
    "Manifest Path Relative to Volume",
)  # type: ignore[name-defined]
dbutils.widgets.text(
    "batch_relative_path",
    "",
    "Optional Raw Batch JSONL Path Relative to Volume",
)  # type: ignore[name-defined]
dbutils.widgets.text("repo_root", "", "Optional Workspace Repo Root")  # type: ignore[name-defined]
dbutils.widgets.text("ingestion_run_id", "", "Optional Ingestion Run ID")  # type: ignore[name-defined]

catalog = dbutils.widgets.get("catalog").strip()  # type: ignore[name-defined]
schema_bronze = dbutils.widgets.get("schema_bronze").strip()  # type: ignore[name-defined]
volume_path = dbutils.widgets.get("volume_path").strip()  # type: ignore[name-defined]
manifest_relative_path = dbutils.widgets.get("manifest_relative_path").strip()  # type: ignore[name-defined]
batch_relative_path = dbutils.widgets.get("batch_relative_path").strip()  # type: ignore[name-defined]
repo_root = dbutils.widgets.get("repo_root").strip()  # type: ignore[name-defined]
ingestion_run_id = dbutils.widgets.get("ingestion_run_id").strip() or None  # type: ignore[name-defined]

if repo_root:
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
else:
    candidate_root = str(Path.cwd().parent)
    if candidate_root not in sys.path:
        sys.path.insert(0, candidate_root)

try:
    from ingestion.bronze import (
        BronzeConfig,
        prepare_bronze_batch,
        resolve_volume_file,
    )
except ImportError as exc:
    raise ImportError(
        "Could not import 'ingestion.bronze'. Sync the BatchTrace India repo into "
        "your Databricks Workspace and set the 'repo_root' widget to the repo root path."
    ) from exc

config = BronzeConfig(
    catalog=catalog,
    schema_bronze=schema_bronze,
    volume_path=volume_path,
)

# COMMAND ----------

MANIFEST_SCHEMA = T.StructType(
    [
        T.StructField("bronze_ingestion_run_id", T.StringType(), False),
        T.StructField("bronze_ingested_at", T.StringType(), False),
        T.StructField("manifest_line_number", T.IntegerType(), False),
        T.StructField("parse_status", T.StringType(), False),
        T.StructField("parse_error", T.StringType(), True),
        T.StructField("source_ingestion_run_id", T.StringType(), True),
        T.StructField("manifest_status", T.StringType(), False),
        T.StructField("document_id", T.StringType(), True),
        T.StructField("source_id", T.StringType(), True),
        T.StructField("regulator", T.StringType(), True),
        T.StructField("source_verification_status", T.StringType(), True),
        T.StructField("source_document_id", T.StringType(), True),
        T.StructField("source_filename", T.StringType(), True),
        T.StructField("source_url", T.StringType(), True),
        T.StructField("retrieved_at", T.StringType(), True),
        T.StructField("publication_date", T.StringType(), True),
        T.StructField("content_hash", T.StringType(), True),
        T.StructField("file_size_bytes", T.LongType(), True),
        T.StructField("detected_type", T.StringType(), True),
        T.StructField("mime_type", T.StringType(), True),
        T.StructField("stored_path", T.StringType(), True),
        T.StructField("metadata_path", T.StringType(), True),
        T.StructField("duplicate_of_document_id", T.StringType(), True),
        T.StructField("error_code", T.StringType(), True),
        T.StructField("error_detail", T.StringType(), True),
        T.StructField("permission_confirmed", T.BooleanType(), True),
        T.StructField("permission_reference", T.StringType(), True),
        T.StructField("permission_confirmed_date", T.StringType(), True),
        T.StructField("is_synthetic", T.BooleanType(), True),
        T.StructField("is_duplicate_in_bronze", T.BooleanType(), False),
        T.StructField("notes", T.StringType(), True),
        T.StructField("raw_record_json", T.StringType(), False),
    ]
)

DOCUMENTS_SCHEMA = T.StructType(
    [
        T.StructField("bronze_ingestion_run_id", T.StringType(), False),
        T.StructField("bronze_ingested_at", T.StringType(), False),
        T.StructField("document_id", T.StringType(), False),
        T.StructField("source_id", T.StringType(), False),
        T.StructField("regulator", T.StringType(), True),
        T.StructField("source_verification_status", T.StringType(), True),
        T.StructField("source_document_id", T.StringType(), True),
        T.StructField("source_filename", T.StringType(), True),
        T.StructField("source_url", T.StringType(), True),
        T.StructField("retrieved_at", T.StringType(), True),
        T.StructField("publication_date", T.StringType(), True),
        T.StructField("content_hash", T.StringType(), False),
        T.StructField("file_size_bytes", T.LongType(), True),
        T.StructField("detected_type", T.StringType(), True),
        T.StructField("mime_type", T.StringType(), True),
        T.StructField("stored_path", T.StringType(), True),
        T.StructField("metadata_path", T.StringType(), True),
        T.StructField("permission_confirmed", T.BooleanType(), True),
        T.StructField("permission_reference", T.StringType(), True),
        T.StructField("permission_confirmed_date", T.StringType(), True),
        T.StructField("is_synthetic", T.BooleanType(), True),
        T.StructField("notes", T.StringType(), True),
        T.StructField("raw_manifest_json", T.StringType(), False),
    ]
)

BATCH_RECORDS_SCHEMA = T.StructType(
    [
        T.StructField("bronze_ingestion_run_id", T.StringType(), False),
        T.StructField("bronze_ingested_at", T.StringType(), False),
        T.StructField("raw_batch_record_id", T.StringType(), False),
        T.StructField("batch_line_number", T.IntegerType(), False),
        T.StructField("parse_status", T.StringType(), False),
        T.StructField("parse_error", T.StringType(), True),
        T.StructField("document_id", T.StringType(), True),
        T.StructField("source_id", T.StringType(), True),
        T.StructField("source_filename", T.StringType(), True),
        T.StructField("content_hash", T.StringType(), True),
        T.StructField("page_number", T.IntegerType(), True),
        T.StructField("is_synthetic", T.BooleanType(), True),
        T.StructField("raw_record_json", T.StringType(), False),
    ]
)

RUNS_SCHEMA = T.StructType(
    [
        T.StructField("bronze_ingestion_run_id", T.StringType(), False),
        T.StructField("bronze_ingested_at", T.StringType(), False),
        T.StructField("target_catalog", T.StringType(), False),
        T.StructField("target_schema", T.StringType(), False),
        T.StructField("volume_path", T.StringType(), False),
        T.StructField("discovered", T.LongType(), False),
        T.StructField("accepted", T.LongType(), False),
        T.StructField("duplicates", T.LongType(), False),
        T.StructField("rejected", T.LongType(), False),
        T.StructField("written", T.LongType(), False),
        T.StructField("manifest_rows_written", T.LongType(), False),
        T.StructField("document_rows_written", T.LongType(), False),
        T.StructField("batch_rows_written", T.LongType(), False),
        T.StructField("malformed_manifest_lines", T.LongType(), False),
        T.StructField("malformed_batch_lines", T.LongType(), False),
        T.StructField("execution_status", T.StringType(), False),
    ]
)

# COMMAND ----------

spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{config.catalog}`.`{config.schema_bronze}`")  # type: ignore[name-defined]


def _read_lines_from_volume(full_path: str) -> list[str]:
    df = spark.read.text(full_path)  # type: ignore[name-defined]
    return [row["value"] for row in df.collect()]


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


manifest_full_path = resolve_volume_file(config.volume_path, manifest_relative_path)
manifest_lines = _read_lines_from_volume(manifest_full_path)

raw_batch_lines = None
if batch_relative_path:
    batch_full_path = resolve_volume_file(config.volume_path, batch_relative_path)
    raw_batch_lines = _read_lines_from_volume(batch_full_path)

existing_accepted_hashes = _load_existing_values(
    config.unquoted_documents_table,
    config.qualified_documents_table,
    "content_hash",
)
existing_batch_record_ids = _load_existing_values(
    config.unquoted_batch_records_table,
    config.qualified_batch_records_table,
    "raw_batch_record_id",
)

prepared = prepare_bronze_batch(
    manifest_lines,
    config=config,
    raw_batch_lines=raw_batch_lines,
    existing_accepted_hashes=existing_accepted_hashes,
    existing_batch_record_ids=existing_batch_record_ids,
    ingestion_run_id=ingestion_run_id,
)

# COMMAND ----------

# Append-only Delta writes (never OVERWRITE or DROP existing Bronze history).
run_row = dict(prepared.run_summary)
try:
    if prepared.manifest_rows:
        (
            spark.createDataFrame(list(prepared.manifest_rows), schema=MANIFEST_SCHEMA)  # type: ignore[name-defined]
            .write.format("delta")
            .mode("append")
            .saveAsTable(config.qualified_manifest_table)
        )

    if prepared.document_rows:
        (
            spark.createDataFrame(list(prepared.document_rows), schema=DOCUMENTS_SCHEMA)  # type: ignore[name-defined]
            .write.format("delta")
            .mode("append")
            .saveAsTable(config.qualified_documents_table)
        )

    if prepared.batch_rows:
        (
            spark.createDataFrame(list(prepared.batch_rows), schema=BATCH_RECORDS_SCHEMA)  # type: ignore[name-defined]
            .write.format("delta")
            .mode("append")
            .saveAsTable(config.qualified_batch_records_table)
        )

    run_row["execution_status"] = "COMPLETED"
    (
        spark.createDataFrame([run_row], schema=RUNS_SCHEMA)  # type: ignore[name-defined]
        .write.format("delta")
        .mode("append")
        .saveAsTable(config.qualified_runs_table)
    )
except Exception:
    run_row["execution_status"] = "FAILED"
    try:
        (
            spark.createDataFrame([run_row], schema=RUNS_SCHEMA)  # type: ignore[name-defined]
            .write.format("delta")
            .mode("append")
            .saveAsTable(config.qualified_runs_table)
        )
    except Exception:
        pass
    raise

m = prepared.metrics
print(f"Bronze run ID: {m.ingestion_run_id}")
print(
    f"Counts -> discovered={m.discovered}, accepted={m.accepted}, "
    f"duplicates={m.duplicates}, rejected={m.rejected}, written={m.written}"
)
print(
    f"Per-table -> manifest={m.manifest_rows_written}, "
    f"documents={m.document_rows_written}, batch_records={m.batch_rows_written}"
)
print(
    f"Malformed -> manifest={m.malformed_manifest_lines}, "
    f"batch_records={m.malformed_batch_lines}"
)
