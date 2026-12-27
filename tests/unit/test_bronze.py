"""Unit tests for the local Bronze transformation module and notebook syntax.

Uses synthetic test records only — does not connect to Databricks or claim
live workspace execution.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import py_compile

import pytest

from ingestion.bronze import (
    BronzeConfig,
    BronzeConfigError,
    prepare_bronze_batch,
    resolve_volume_file,
    validate_sql_identifier,
    validate_volume_path,
)


def _sample_config() -> BronzeConfig:
    return BronzeConfig(
        catalog="test_catalog",
        schema_bronze="test_bronze",
        volume_path="/Volumes/test_catalog/test_bronze/test_volume",
    )


def _accepted_manifest_line(
    *,
    doc_id: str = "doc_test_source_abc123",
    sha256_hash: str = "a" * 64,
    filename: str = "sample_alert.pdf",
    source_id: str = "test_source",
    source_document_id: str | None = "REG-01",
) -> str:
    return json.dumps(
        {
            "ingestion_run_id": "run_20261227T100000Z_11111111",
            "status": "ACCEPTED",
            "document_id": doc_id,
            "source_id": source_id,
            "regulator": "Synthetic Test Regulator",
            "source_verification_status": "VERIFIED",
            "source_document_id": source_document_id,
            "original_filename": filename,
            "source_url": "https://example.org/alerts/sample_alert.pdf",
            "retrieved_at": "2026-12-27T10:00:00+00:00",
            "publication_date": None,
            "ingested_at": "2026-12-27T10:01:00+00:00",
            "sha256_hash": sha256_hash,
            "file_size_bytes": 1234,
            "detected_type": "pdf",
            "mime_type": "application/pdf",
            "stored_path": "/tmp/accepted/sample_alert.pdf",
            "metadata_path": "/tmp/accepted/sample_alert.pdf.provenance.json",
            "duplicate_of_document_id": None,
            "error_code": None,
            "error_detail": None,
            "permission_confirmed": True,
            "permission_reference": "UNIT-TEST-SYNTHETIC-REF",
            "permission_confirmed_date": "2026-12-27",
            "is_synthetic": True,
            "notes": "Synthetic unit-test record",
        }
    )


@pytest.mark.parametrize(
    "bad_id",
    ["", "   ", "<catalog>", "my-catalog", "bad; DROP TABLE x", "1starts_digit", "has space"],
)
def test_validate_sql_identifier_rejects_unsafe_values(bad_id: str) -> None:
    with pytest.raises(BronzeConfigError):
        validate_sql_identifier(bad_id, field_name="catalog")


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "Volumes/no/leading/slash",
        "/Volumes/<cat>/sch/vol",
        "/Volumes/a/../b",
        "/Volumes/a\\b",
        "/Volumes/has space",
    ],
)
def test_validate_volume_path_rejects_unsafe_values(bad_path: str) -> None:
    with pytest.raises(BronzeConfigError):
        validate_volume_path(bad_path)


@pytest.mark.parametrize(
    "bad_rel",
    ["", "   ", "../escape.jsonl", "a/../b.jsonl", "a\\b.jsonl", "a\\..\\b.jsonl", "dir/has space.jsonl", "<file>.jsonl"],
)
def test_resolve_volume_file_rejects_unsafe_relative_paths(bad_rel: str) -> None:
    with pytest.raises(BronzeConfigError):
        resolve_volume_file("/Volumes/test_catalog/test_bronze/test_volume", bad_rel)


def test_resolve_volume_file_joins_valid_paths() -> None:
    assert (
        resolve_volume_file(
            "/Volumes/test_catalog/test_bronze/test_volume/",
            "/manifests/ingestion_manifest.jsonl",
        )
        == "/Volumes/test_catalog/test_bronze/test_volume/manifests/ingestion_manifest.jsonl"
    )


def test_prepare_bronze_batch_preserves_provenance_and_metrics() -> None:
    config = _sample_config()
    accepted_line = _accepted_manifest_line()
    quarantined_line = json.dumps(
        {
            "ingestion_run_id": "run_1",
            "status": "QUARANTINED",
            "document_id": None,
            "source_id": "test_source",
            "original_filename": "bad.pdf",
            "sha256_hash": "b" * 64,
            "error_code": "MALFORMED_PDF",
            "is_synthetic": True,
        }
    )
    malformed_line = "{not valid json"

    result = prepare_bronze_batch(
        [accepted_line, quarantined_line, malformed_line, ""],
        config=config,
        ingestion_run_id="bronze_run_01",
        bronze_ingested_at="2026-12-27T12:00:00+00:00",
    )

    assert result.metrics.discovered == (
        result.metrics.accepted + result.metrics.duplicates + result.metrics.rejected
    )
    assert result.metrics.discovered == 3
    assert result.metrics.accepted == 1
    assert result.metrics.duplicates == 0
    assert result.metrics.rejected == 2
    assert result.metrics.malformed_manifest_lines == 1
    assert result.metrics.manifest_rows_written == 3
    assert result.metrics.document_rows_written == 1
    assert result.metrics.batch_rows_written == 0
    assert result.metrics.written == 4

    doc = result.document_rows[0]
    assert doc["bronze_ingestion_run_id"] == "bronze_run_01"
    assert doc["bronze_ingested_at"] == "2026-12-27T12:00:00+00:00"
    assert doc["source_id"] == "test_source"
    assert doc["source_filename"] == "sample_alert.pdf"
    assert doc["content_hash"] == "a" * 64
    assert doc["source_document_id"] == "REG-01"
    assert doc["permission_reference"] == "UNIT-TEST-SYNTHETIC-REF"
    assert doc["permission_confirmed_date"] == "2026-12-27"
    assert doc["publication_date"] is None
    assert doc["is_synthetic"] is True
    assert doc["raw_manifest_json"] == accepted_line

    malformed = result.manifest_rows[2]
    assert malformed["parse_status"] == "MALFORMED"
    assert malformed["raw_record_json"] == malformed_line
    assert malformed["error_code"] == "MALFORMED_MANIFEST_LINE"


def test_manifest_edge_cases_accepted_missing_keys_unknown_status_non_object() -> None:
    config = _sample_config()
    missing_keys = json.dumps({"status": "ACCEPTED", "source_id": "test_source"})
    unknown_status = json.dumps({"status": "MYSTERY_STATE", "source_id": "test_source"})
    json_array = "[1, 2, 3]"
    json_string = '"just-a-string"'

    result = prepare_bronze_batch(
        [missing_keys, unknown_status, json_array, json_string],
        config=config,
        ingestion_run_id="edge_run",
    )

    m = result.metrics
    assert m.discovered == m.accepted + m.duplicates + m.rejected == 4
    assert m.accepted == 0
    assert m.duplicates == 0
    assert m.rejected == 4
    assert m.malformed_manifest_lines == 4
    assert m.document_rows_written == 0

    assert result.manifest_rows[0]["parse_status"] == "MALFORMED"
    assert result.manifest_rows[0]["error_code"] == "MALFORMED_MANIFEST_RECORD"
    assert result.manifest_rows[0]["raw_record_json"] == missing_keys

    assert result.manifest_rows[1]["parse_status"] == "MALFORMED"
    assert result.manifest_rows[1]["error_code"] == "MALFORMED_MANIFEST_RECORD"
    assert result.manifest_rows[1]["raw_record_json"] == unknown_status

    assert result.manifest_rows[2]["parse_status"] == "MALFORMED"
    assert result.manifest_rows[2]["error_code"] == "MALFORMED_MANIFEST_LINE"
    assert result.manifest_rows[2]["raw_record_json"] == json_array

    assert result.manifest_rows[3]["parse_status"] == "MALFORMED"
    assert result.manifest_rows[3]["error_code"] == "MALFORMED_MANIFEST_LINE"
    assert result.manifest_rows[3]["raw_record_json"] == json_string


def test_rerun_and_within_batch_duplicates_are_idempotent_at_document_grain() -> None:
    config = _sample_config()
    line_1 = _accepted_manifest_line(sha256_hash="c" * 64)

    # First run writes 1 manifest row + 1 document row.
    run1 = prepare_bronze_batch([line_1, line_1], config=config, ingestion_run_id="r1")
    assert run1.metrics.discovered == (
        run1.metrics.accepted + run1.metrics.duplicates + run1.metrics.rejected
    )
    assert run1.metrics.discovered == 2
    assert run1.metrics.accepted == 1
    assert run1.metrics.duplicates == 1
    assert run1.metrics.document_rows_written == 1
    assert run1.metrics.manifest_rows_written == 2
    assert run1.manifest_rows[0]["is_duplicate_in_bronze"] is False
    assert run1.manifest_rows[1]["is_duplicate_in_bronze"] is True

    # Second run passing existing accepted hashes appends manifest audit event only.
    run2 = prepare_bronze_batch(
        [line_1],
        config=config,
        existing_accepted_hashes=["c" * 64],
        ingestion_run_id="r2",
    )
    assert run2.metrics.discovered == (
        run2.metrics.accepted + run2.metrics.duplicates + run2.metrics.rejected
    )
    assert run2.metrics.discovered == 1
    assert run2.metrics.accepted == 0
    assert run2.metrics.duplicates == 1
    assert run2.metrics.document_rows_written == 0
    assert run2.metrics.manifest_rows_written == 1
    assert run2.manifest_rows[0]["is_duplicate_in_bronze"] is True


def test_raw_batch_records_preserve_malformed_and_deduplicate_on_rerun() -> None:
    config = _sample_config()
    valid_batch = json.dumps(
        {
            "document_id": "doc_test_source_1",
            "source_id": "test_source",
            "source_filename": "drug_alert.pdf",
            "content_hash": "d" * 64,
            "page_number": 2,
            "raw_row_text": "SYNTHETIC-BATCH-001 | Example Product",
            "is_synthetic": True,
        }
    )
    bad_batch = "not-json-batch-row"

    run1 = prepare_bronze_batch(
        [],
        config=config,
        raw_batch_lines=[valid_batch, bad_batch],
        ingestion_run_id="br1",
    )
    assert run1.metrics.discovered == (
        run1.metrics.accepted + run1.metrics.duplicates + run1.metrics.rejected
    )
    assert run1.metrics.discovered == 2
    assert run1.metrics.accepted == 1
    assert run1.metrics.rejected == 1
    assert run1.metrics.malformed_batch_lines == 1
    assert run1.metrics.batch_rows_written == 2
    assert run1.batch_rows[0]["page_number"] == 2
    assert run1.batch_rows[1]["parse_status"] == "MALFORMED"
    assert run1.batch_rows[1]["raw_record_json"] == bad_batch

    existing_ids = [row["raw_batch_record_id"] for row in run1.batch_rows]
    run2 = prepare_bronze_batch(
        [],
        config=config,
        raw_batch_lines=[valid_batch, bad_batch],
        existing_batch_record_ids=existing_ids,
        ingestion_run_id="br2",
    )
    assert run2.metrics.discovered == (
        run2.metrics.accepted + run2.metrics.duplicates + run2.metrics.rejected
    )
    assert run2.metrics.accepted == 0
    assert run2.metrics.rejected == 0
    assert run2.metrics.duplicates == 2
    assert run2.metrics.batch_rows_written == 0


def test_unquoted_and_quoted_table_identifiers() -> None:
    config = _sample_config()
    assert config.unquoted_documents_table == "test_catalog.test_bronze.bronze_documents"
    assert "`" not in config.unquoted_documents_table
    assert config.unquoted_batch_records_table == "test_catalog.test_bronze.bronze_raw_batch_records"
    assert "`" not in config.unquoted_batch_records_table
    assert config.qualified_documents_table == "`test_catalog`.`test_bronze`.`bronze_documents`"


def _extract_struct_field_names(source: str, schema_var: str) -> list[str]:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == schema_var for t in node.targets):
                if isinstance(node.value, ast.Call) and node.value.args:
                    seq = node.value.args[0]
                    if isinstance(seq, ast.List):
                        names: list[str] = []
                        for elt in seq.elts:
                            if (
                                isinstance(elt, ast.Call)
                                and elt.args
                                and isinstance(elt.args[0], ast.Constant)
                                and isinstance(elt.args[0].value, str)
                            ):
                                names.append(elt.args[0].value)
                        return names
    raise AssertionError(f"Could not find schema variable {schema_var}")


def test_notebook_struct_schemas_match_bronze_module_outputs() -> None:
    notebook_path = (
        Path(__file__).resolve().parent.parent.parent
        / "databricks"
        / "bronze_ingestion.py"
    )
    source = notebook_path.read_text(encoding="utf-8")

    config = _sample_config()
    valid_batch = json.dumps(
        {
            "document_id": "doc_test_source_1",
            "source_id": "test_source",
            "source_filename": "drug_alert.pdf",
            "content_hash": "e" * 64,
            "page_number": 1,
            "is_synthetic": True,
        }
    )
    prepared = prepare_bronze_batch(
        [_accepted_manifest_line()],
        config=config,
        raw_batch_lines=[valid_batch],
        ingestion_run_id="schema_parity",
    )

    assert list(prepared.manifest_rows[0].keys()) == _extract_struct_field_names(
        source, "MANIFEST_SCHEMA"
    )
    assert list(prepared.document_rows[0].keys()) == _extract_struct_field_names(
        source, "DOCUMENTS_SCHEMA"
    )
    assert list(prepared.batch_rows[0].keys()) == _extract_struct_field_names(
        source, "BATCH_RECORDS_SCHEMA"
    )
    assert list(prepared.run_summary.keys()) == _extract_struct_field_names(
        source, "RUNS_SCHEMA"
    )


def test_notebook_passes_unquoted_names_to_table_exists() -> None:
    notebook_path = (
        Path(__file__).resolve().parent.parent.parent
        / "databricks"
        / "bronze_ingestion.py"
    )
    source = notebook_path.read_text(encoding="utf-8")
    assert "spark.catalog.tableExists(unquoted_table)" in source
    assert "config.unquoted_documents_table" in source
    assert "config.unquoted_batch_records_table" in source


def test_empty_input_produces_zero_rows() -> None:
    result = prepare_bronze_batch([], config=_sample_config(), ingestion_run_id="empty_run")
    assert result.metrics.discovered == 0
    assert result.metrics.written == 0
    assert result.manifest_rows == ()
    assert result.document_rows == ()
    assert result.batch_rows == ()


def test_databricks_bronze_notebook_syntax_and_no_rdd_or_hardcoded_ids() -> None:
    notebook_path = (
        Path(__file__).resolve().parent.parent.parent
        / "databricks"
        / "bronze_ingestion.py"
    )
    source = notebook_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(notebook_path))
    assert tree is not None
    py_compile.compile(str(notebook_path), doraise=True)

    # Serverless / Spark Connect rule: no legacy RDD APIs.
    assert ".rdd" not in source
    assert "SparkContext" not in source
    assert "sc.parallelize" not in source
    assert "mode(\"overwrite\")" not in source
    assert "DROP TABLE" not in source.upper()
