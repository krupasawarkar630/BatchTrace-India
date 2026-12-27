"""Unit tests for Prompt 10 Silver data-quality, quarantine, and Databricks parity.

Uses synthetic fixtures only — does not connect to Databricks or claim live
workspace execution.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import py_compile

import pytest

from ingestion.bronze import BronzeConfigError
from ingestion.silver import SilverConfig, _opt_int, transform_to_silver


def _sample_config() -> SilverConfig:
    return SilverConfig(
        catalog="test_catalog",
        schema_bronze="test_bronze",
        schema_silver="test_silver",
    )


def _valid_doc(
    *,
    document_id: str = "doc_test_1",
    source_id: str = "test_source",
    file_hash: str = "a" * 64,
    retrieved_at: str = "2026-12-27T10:00:00+00:00",
    source_url: str | None = "https://example.org/alerts/doc1.pdf",
    publication_date: str | None = None,
    title: str | None = None,
    agency: str | None = None,
    file_type: str = "pdf",
    extraction_status: str = "EXTRACTED",
) -> dict:
    return {
        "bronze_ingestion_run_id": "bronze_r1",
        "document_id": document_id,
        "source_id": source_id,
        "title": title,
        "regulator": agency,
        "category": None,
        "source_document_id": None,
        "publication_date": publication_date,
        "source_url": source_url,
        "retrieved_at": retrieved_at,
        "source_filename": f"{document_id}.{file_type}",
        "content_hash": file_hash,
        "detected_type": file_type,
        "extraction_status": extraction_status,
        "source_verification_status": "VERIFIED",
        "permission_confirmed": True,
        "permission_reference": "UNIT-TEST-REF",
        "permission_confirmed_date": "2026-12-27",
        "is_synthetic": True,
        "raw_manifest_json": json.dumps({"document_id": document_id, "source_id": source_id}),
    }


def _bronze_batch_wrapper(payload: dict, *, raw_id: str = "raw_1", parse_status: str = "OK") -> dict:
    return {
        "bronze_ingestion_run_id": "bronze_r1",
        "raw_batch_record_id": raw_id,
        "parse_status": parse_status,
        "parse_error": None,
        "document_id": payload.get("document_id"),
        "source_id": payload.get("source_id", "test_source"),
        "source_filename": payload.get("source_filename", "doc1.pdf"),
        "content_hash": payload.get("content_hash", "a" * 64),
        "page_number": payload.get("page_number"),
        "is_synthetic": True,
        "raw_record_json": json.dumps(payload),
    }


def _assert_reconciled(result) -> None:
    m = result.metrics
    assert m.total == m.valid + m.invalid + m.duplicates
    assert m.documents_total == m.documents_valid + m.documents_invalid + m.documents_duplicates
    assert m.pages_total == m.pages_valid + m.pages_invalid + m.pages_duplicates
    assert m.batches_total == m.batches_valid + m.batches_invalid + m.batches_duplicates
    assert m.total == m.documents_total + m.pages_total + m.batches_total
    assert m.extraction_failures == m.document_extraction_failures + m.page_extraction_failures
    assert m.invalid == len(result.quarantine_rows)


def test_silver_config_validation_and_table_names() -> None:
    cfg = _sample_config()
    assert cfg.unquoted_silver_documents_table == "test_catalog.test_silver.silver_documents"
    assert "`" not in cfg.unquoted_silver_documents_table
    assert cfg.qualified_silver_batches_table == "`test_catalog`.`test_silver`.`silver_batches`"
    assert (
        cfg.unquoted_silver_document_aliases_table
        == "test_catalog.test_silver.silver_document_aliases"
    )

    with pytest.raises(BronzeConfigError):
        SilverConfig(catalog="<placeholder>", schema_bronze="b", schema_silver="s")
    with pytest.raises(BronzeConfigError):
        SilverConfig(
            catalog="c",
            schema_bronze="b",
            schema_silver="s",
            pages_volume_path="/Volumes/bad path",
        )


def test_unicode_and_malformed_integers_do_not_crash() -> None:
    assert _opt_int("42") == 42
    assert _opt_int(0) == 0
    assert _opt_int(True) is None
    for bad in ("²", "٣", "-1", "1.5", "", "abc", None):
        assert _opt_int(bad) is None

    cfg = _sample_config()
    doc = _valid_doc(document_id="doc_uni")
    page_unicode = {
        "document_id": "doc_uni",
        "page_number": "²",
        "extracted_text": "text",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    batch_float_page = {
        "batch_record_id": "b_float",
        "product_name": "Drug F",
        "batch_number_original": "BF-1",
        "manufacturer": "Mfg F",
        "document_id": "doc_uni",
        "page_number": "1.5",
        "extraction_status": "ACCEPTED",
        "raw_row_text": "Drug F | BF-1 | Mfg F",
        "is_synthetic": True,
    }
    res = transform_to_silver([doc], config=cfg, bronze_pages=[page_unicode], bronze_batches=[batch_float_page])
    _assert_reconciled(res)
    assert res.metrics.pages_invalid == 1
    assert res.metrics.batches_invalid == 1
    assert {q["rejection_code"] for q in res.quarantine_rows} == {"INVALID_PAGE_NUMBER"}


def test_empty_and_duplicate_only_inputs_reconcile() -> None:
    cfg = _sample_config()
    empty = transform_to_silver([], config=cfg)
    _assert_reconciled(empty)
    assert empty.metrics.total == 0
    assert empty.quarantine_rows == ()

    doc = _valid_doc(document_id="doc_dup_only", file_hash="7" * 64)
    dup_only = transform_to_silver(
        [doc],
        config=cfg,
        existing_document_ids=["doc_dup_only"],
        existing_content_hashes=["7" * 64],
    )
    _assert_reconciled(dup_only)
    assert dup_only.metrics.documents_total == 1
    assert dup_only.metrics.documents_valid == 0
    assert dup_only.metrics.documents_invalid == 0
    assert dup_only.metrics.documents_duplicates == 1


def test_documents_keep_missing_optionals_validate_requireds_and_dates() -> None:
    cfg = _sample_config()
    doc_optional_missing = _valid_doc(
        document_id="doc_opt",
        file_hash="a" * 64,
        title=None,
        agency=None,
        publication_date=None,
    )
    doc_ambiguous_date = _valid_doc(
        document_id="doc_amb",
        file_hash="b" * 64,
        publication_date="03/04/2026",
        title="  Alert   Title\n2026  ",
    )
    doc_good_date = _valid_doc(
        document_id="doc_good",
        file_hash="c" * 64,
        publication_date="25/12/2026",
        extraction_status="FAILED",
    )
    doc_missing_url = _valid_doc(document_id="doc_nourl", file_hash="d" * 64, source_url=None)
    doc_bad_scheme = _valid_doc(
        document_id="doc_badurl",
        file_hash="e" * 64,
        source_url="ftp://example.org/file.pdf",
    )
    doc_bad_source_id = _valid_doc(
        document_id="doc_badsrc",
        source_id="BAD SOURCE!",
        file_hash="f" * 64,
    )
    doc_bad_type = _valid_doc(
        document_id="doc_badtype",
        file_hash="1" * 64,
        file_type="exe",
    )
    doc_bad_hash = _valid_doc(document_id="doc_badhash", file_hash="not-sha256")

    result = transform_to_silver(
        [
            doc_optional_missing,
            doc_ambiguous_date,
            doc_good_date,
            doc_missing_url,
            doc_bad_scheme,
            doc_bad_source_id,
            doc_bad_type,
            doc_bad_hash,
        ],
        config=cfg,
        silver_run_id="silver_test_1",
        processed_at="2026-12-27T12:00:00+00:00",
    )
    _assert_reconciled(result)

    m = result.metrics
    assert m.documents_total == 8
    assert m.documents_valid == 3
    assert m.documents_invalid == 5
    assert m.missing_source_url == 1
    assert m.missing_date == 7
    assert m.missing_date_valid_docs == 2  # opt + amb only
    assert m.document_extraction_failures == 1
    assert m.page_extraction_failures == 0
    assert m.extraction_failures == 1

    by_id = {r["document_id"]: r for r in result.document_rows}
    assert by_id["doc_opt"]["title"] is None
    assert by_id["doc_amb"]["title"] == "Alert Title 2026"
    assert by_id["doc_amb"]["publication_date"] is None
    assert by_id["doc_amb"]["publication_date_original"] == "03/04/2026"
    assert by_id["doc_amb"]["publication_date_parse_error"] is not None
    assert by_id["doc_good"]["publication_date"] == "2026-12-25"

    quar_codes = {q["source_record_id"]: q["rejection_code"] for q in result.quarantine_rows}
    assert quar_codes["doc_nourl"] == "MISSING_SOURCE_URL"
    assert quar_codes["doc_badurl"] == "INVALID_SOURCE_URL"
    assert quar_codes["doc_badsrc"] == "INVALID_SOURCE_ID"
    assert quar_codes["doc_badtype"] == "INVALID_FILE_TYPE"
    assert quar_codes["doc_badhash"] == "INVALID_FILE_HASH"


def test_mixed_timezone_ordering_and_cross_source_alias_preserves_children() -> None:
    cfg = _sample_config()
    # 10:00+05:30 == 04:30 UTC (EARLIER than 05:00Z!)
    doc_early_ist = _valid_doc(
        document_id="doc_ist_winner",
        source_id="source_a",
        file_hash="8" * 64,
        retrieved_at="2026-12-27T10:00:00+05:30",
        source_url="https://example.org/a.pdf",
    )
    doc_later_utc = _valid_doc(
        document_id="doc_utc_loser",
        source_id="source_b",
        file_hash="8" * 64,
        retrieved_at="2026-12-27T05:00:00Z",
        source_url="https://example.org/b.pdf",
    )
    doc_invalid_ts = _valid_doc(
        document_id="doc_bad_ts",
        source_id="source_c",
        file_hash="8" * 64,
        retrieved_at="0000-not-a-timestamp",
        source_url="https://example.org/c.pdf",
    )
    page_on_loser = {
        "document_id": "doc_utc_loser",
        "page_number": 2,
        "extracted_text": "Child page from alternate source",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    batch_on_loser = {
        "batch_record_id": "batch_loser_child",
        "product_name": "Child Drug",
        "batch_number_original": "CH-01",
        "manufacturer": "Mfg Child",
        "document_id": "doc_utc_loser",
        "page_number": 2,
        "extraction_status": "ACCEPTED",
        "raw_row_text": "Child Drug | CH-01 | Mfg Child",
        "is_synthetic": True,
    }

    res = transform_to_silver(
        [doc_invalid_ts, doc_later_utc, doc_early_ist],
        config=cfg,
        bronze_pages=[page_on_loser],
        bronze_batches=[batch_on_loser],
        silver_run_id="silver_tz_alias",
    )
    _assert_reconciled(res)

    assert res.metrics.documents_valid == 1
    assert res.metrics.documents_duplicates == 2
    assert res.document_rows[0]["document_id"] == "doc_ist_winner"

    # Both alternate sources preserved in alias table with full provenance.
    assert len(res.document_alias_rows) == 2
    alias_sources = {a["alias_document_id"]: a["alias_source_id"] for a in res.document_alias_rows}
    assert alias_sources == {"doc_utc_loser": "source_b", "doc_bad_ts": "source_c"}
    assert all(a["canonical_document_id"] == "doc_ist_winner" for a in res.document_alias_rows)

    # Child page & batch resolved cleanly to canonical winner instead of orphaned!
    assert res.metrics.pages_valid == 1
    assert res.page_rows[0]["document_id"] == "doc_ist_winner"
    assert res.page_rows[0]["original_document_id"] == "doc_utc_loser"

    assert res.metrics.batches_valid == 1
    assert res.batch_rows[0]["document_id"] == "doc_ist_winner"
    assert res.batch_rows[0]["original_document_id"] == "doc_utc_loser"


def test_cross_run_custom_page_id_conflict_and_malformed_page_jsonl() -> None:
    cfg = _sample_config()
    malformed_page = {
        "parse_status": "MALFORMED",
        "parse_error": "Invalid page JSON",
        "raw_record_json": "{broken-page",
        "is_synthetic": True,
    }
    conflicting_page = {
        "page_id": "custom_alt_page_id_99",
        "document_id": "doc_existing",
        "page_number": 1,
        "extracted_text": "Different text for same doc/page",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T11:00:00+00:00",
        "is_synthetic": True,
    }
    exact_dup_page = {
        "page_id": "doc_existing_p0001",
        "document_id": "doc_existing",
        "page_number": 1,
        "extracted_text": "Same page",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    res = transform_to_silver(
        [],
        config=cfg,
        bronze_pages=[malformed_page, conflicting_page, exact_dup_page],
        existing_document_ids=["doc_existing"],
        existing_page_ids=["doc_existing_p0001"],
        existing_doc_pages=[("doc_existing", 1)],
    )
    _assert_reconciled(res)

    assert res.metrics.pages_valid == 0
    assert res.metrics.pages_duplicates == 1
    assert res.metrics.pages_invalid == 2
    assert res.metrics.page_extraction_failures == 1
    codes = {q["rejection_code"] for q in res.quarantine_rows}
    assert codes == {"MALFORMED_PAGE_JSON", "PAGE_KEY_CONFLICT"}
    raw_texts = {q["raw_record_json"] for q in res.quarantine_rows}
    assert "{broken-page" in raw_texts


def test_batches_direct_dict_shared_numbers_and_invalid_continued_pages() -> None:
    cfg = _sample_config()
    doc = _valid_doc(document_id="doc_b1", file_hash="e" * 64)

    batch_mfg_a = _bronze_batch_wrapper(
        {
            "batch_record_id": "batch_a",
            "product_name": "  Synthetic   Tablet ",
            "batch_number_original": "SH-99/01",
            "manufacturer": "Alpha Mfg Pvt Ltd",
            "manufacturing_date": "01/2026",
            "expiry_date": "03/04/2026",
            "alert_month": "Dec 2026",
            "document_id": "doc_b1",
            "page_number": 3,
            "continued_on_pages": [4],
            "extraction_status": "ACCEPTED",
            "raw_row_text": "Synthetic Tablet | SH-99/01 | Alpha Mfg Pvt Ltd",
            "is_synthetic": True,
        },
        raw_id="raw_a",
    )
    # Direct Prompt 8B dict (no Bronze wrapper) sharing batch number with DIFFERENT manufacturer.
    batch_direct_mfg_b = {
        "batch_record_id": "batch_b",
        "product_name": "Other Synthetic Capsule",
        "batch_number_original": "sh 99-01",
        "manufacturer": "Beta Mfg LLP",
        "document_id": "doc_b1",
        "page_number": 5,
        "extraction_status": "ACCEPTED",
        "raw_row_text": "Other Synthetic Capsule | sh 99-01 | Beta Mfg LLP",
        "is_synthetic": True,
    }
    batch_bad_cont = {
        "batch_record_id": "batch_bad_cont",
        "product_name": "Drug Cont",
        "batch_number_original": "BC-1",
        "manufacturer": "Gamma Mfg",
        "document_id": "doc_b1",
        "page_number": 2,
        "continued_on_pages": [3, "bad", 0],
        "extraction_status": "ACCEPTED",
        "raw_row_text": "Drug Cont | BC-1",
        "is_synthetic": True,
    }
    batch_orphan = _bronze_batch_wrapper(
        {
            "batch_record_id": "batch_orphan",
            "product_name": "Orphan Drug",
            "batch_number_original": "ORP-1",
            "manufacturer": "Gamma Mfg",
            "document_id": "doc_nonexistent",
            "page_number": 1,
            "extraction_status": "ACCEPTED",
            "raw_row_text": "Orphan",
            "is_synthetic": True,
        },
        raw_id="raw_o",
    )
    batch_upstream_quar = _bronze_batch_wrapper(
        {
            "batch_record_id": "batch_q",
            "product_name": "Unclear Drug",
            "batch_number_original": "N/A",
            "manufacturer": "Delta Mfg",
            "document_id": "doc_b1",
            "page_number": 2,
            "extraction_status": "QUARANTINED",
            "quarantine_reason": "Placeholder batch number",
            "raw_row_text": "Unclear Drug | N/A",
            "is_synthetic": True,
        },
        raw_id="raw_q",
    )
    batch_malformed_bronze = {
        "raw_batch_record_id": "raw_bad",
        "parse_status": "MALFORMED",
        "parse_error": "Invalid JSON",
        "document_id": "doc_b1",
        "source_id": "test_source",
        "page_number": 1,
        "is_synthetic": True,
        "raw_record_json": "{broken",
    }

    result = transform_to_silver(
        [doc],
        config=cfg,
        bronze_batches=[
            batch_mfg_a,
            batch_direct_mfg_b,
            batch_bad_cont,
            batch_orphan,
            batch_upstream_quar,
            batch_malformed_bronze,
        ],
        silver_run_id="silver_batches_1",
    )
    _assert_reconciled(result)

    assert result.metrics.batches_total == 6
    assert result.metrics.batches_valid == 2
    assert result.metrics.batches_invalid == 4
    assert result.metrics.batch_extraction_failures == 4

    assert [r["batch_number_normalized"] for r in result.batch_rows] == ["SH9901", "SH9901"]
    assert {r["manufacturer"] for r in result.batch_rows} == {
        "Alpha Mfg Pvt Ltd",
        "Beta Mfg LLP",
    }

    codes = {q["source_record_id"]: q["rejection_code"] for q in result.quarantine_rows}
    assert codes["batch_bad_cont"] == "INVALID_CONTINUED_ON_PAGES"
    assert codes["batch_orphan"] == "ORPHAN_BATCH_DOCUMENT"
    assert codes["batch_q"] == "UPSTREAM_QUARANTINED"
    assert codes["raw_bad"] == "MALFORMED_BATCH_JSON"


def test_silver_rerun_is_idempotent_with_existing_keys() -> None:
    cfg = _sample_config()
    doc = _valid_doc(document_id="doc_rr", file_hash="f" * 64)
    page = {
        "document_id": "doc_rr",
        "page_number": 1,
        "extracted_text": "Page 1",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    batch = _bronze_batch_wrapper(
        {
            "batch_record_id": "batch_rr",
            "product_name": "Drug R",
            "batch_number_original": "RR-01",
            "manufacturer": "Mfg R",
            "document_id": "doc_rr",
            "page_number": 1,
            "extraction_status": "ACCEPTED",
            "raw_row_text": "Drug R | RR-01 | Mfg R",
            "is_synthetic": True,
        }
    )

    run1 = transform_to_silver([doc], config=cfg, bronze_pages=[page], bronze_batches=[batch])
    _assert_reconciled(run1)
    assert run1.metrics.valid == 3

    run2 = transform_to_silver(
        [doc],
        config=cfg,
        bronze_pages=[page],
        bronze_batches=[batch],
        existing_document_ids=[r["document_id"] for r in run1.document_rows],
        existing_hash_to_document_id={
            r["file_hash"]: r["document_id"] for r in run1.document_rows
        },
        existing_page_ids=[r["page_id"] for r in run1.page_rows],
        existing_doc_pages=[(r["document_id"], r["page_number"]) for r in run1.page_rows],
        existing_batch_record_ids=[r["batch_record_id"] for r in run1.batch_rows],
    )
    _assert_reconciled(run2)
    assert run2.metrics.valid == 0
    assert run2.metrics.invalid == 0
    assert run2.metrics.duplicates == 3
    assert run2.document_rows == ()
    assert run2.page_rows == ()
    assert run2.batch_rows == ()


def _extract_struct_field_names(source: str, schema_var: str) -> list[str]:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == schema_var for t in node.targets):
                if isinstance(node.value, ast.Call) and node.value.args:
                    seq = node.value.args[0]
                    if isinstance(seq, ast.List):
                        return [
                            elt.args[0].value
                            for elt in seq.elts
                            if isinstance(elt, ast.Call)
                            and elt.args
                            and isinstance(elt.args[0], ast.Constant)
                            and isinstance(elt.args[0].value, str)
                        ]
    raise AssertionError(f"Could not find schema variable {schema_var}")


def test_databricks_silver_notebook_parity_safety_and_sql_checks() -> None:
    root = Path(__file__).resolve().parent.parent.parent
    notebook_path = root / "databricks" / "silver_transformation.py"
    sql_path = root / "databricks" / "silver_quality_checks.sql"

    source = notebook_path.read_text(encoding="utf-8")
    ast.parse(source, filename=str(notebook_path))
    py_compile.compile(str(notebook_path), doraise=True)

    # Serverless / Spark Connect & safety rules.
    assert ".rdd" not in source
    assert "SparkContext" not in source
    assert "sc.parallelize" not in source
    assert 'mode("overwrite")' not in source
    assert "DROP TABLE" not in source.upper()
    assert "spark.catalog.tableExists(unquoted_table)" in source
    assert "MERGE INTO" in source
    assert "bool(pages_volume_path) != bool(pages_relative_path)" in source
    assert "MALFORMED" in source
    assert "submitted_documents" in source
    assert "inserted_documents" in source
    assert "DESCRIBE HISTORY" in source
    assert "pages_is_synthetic" in source

    # Exact StructType parity against local transformation outputs.
    cfg = _sample_config()
    doc = _valid_doc(document_id="doc_p", source_id="src_a", file_hash="9" * 64)
    doc_alias = _valid_doc(document_id="doc_p_dup", source_id="src_b", file_hash="9" * 64)
    bad_doc = _valid_doc(document_id="doc_bad", file_hash="bad")
    page = {
        "document_id": "doc_p",
        "page_number": 1,
        "extracted_text": "text",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    batch = _bronze_batch_wrapper(
        {
            "batch_record_id": "batch_p",
            "product_name": "Drug P",
            "batch_number_original": "BP-1",
            "manufacturer": "Mfg P",
            "document_id": "doc_p",
            "page_number": 1,
            "extraction_status": "ACCEPTED",
            "raw_row_text": "Drug P | BP-1 | Mfg P",
            "is_synthetic": True,
        }
    )
    res = transform_to_silver(
        [doc, doc_alias, bad_doc],
        config=cfg,
        bronze_pages=[page],
        bronze_batches=[batch],
    )

    assert list(res.document_rows[0].keys()) == _extract_struct_field_names(
        source, "SILVER_DOCUMENTS_SCHEMA"
    )
    assert list(res.document_alias_rows[0].keys()) == _extract_struct_field_names(
        source, "SILVER_DOCUMENT_ALIASES_SCHEMA"
    )
    assert list(res.page_rows[0].keys()) == _extract_struct_field_names(
        source, "SILVER_PAGES_SCHEMA"
    )
    assert list(res.batch_rows[0].keys()) == _extract_struct_field_names(
        source, "SILVER_BATCHES_SCHEMA"
    )
    assert list(res.quarantine_rows[0].keys()) == _extract_struct_field_names(
        source, "SILVER_QUARANTINE_SCHEMA"
    )
    assert list(res.metrics_row.keys()) == _extract_struct_field_names(
        source, "SILVER_QUALITY_METRICS_SCHEMA"
    )

    sql_text = sql_path.read_text(encoding="utf-8")
    assert "${catalog}" in sql_text
    assert "${schema_silver}" in sql_text
    assert "'${batch_query}'" not in sql_text
    assert ":batch_query" in sql_text
    assert "'n/a'" in sql_text and "'nil'" in sql_text and "'tba'" in sql_text
    assert "DROP TABLE" not in sql_text.upper()
    assert "silver_document_aliases" in sql_text
    assert "submitted_documents" in sql_text
    assert "inserted_documents" in sql_text
    assert "silver_quarantine" in sql_text
    assert "silver_quality_metrics" in sql_text
    assert "silver_batches" in sql_text


def test_transitive_alias_chains_cycles_and_missing_terminal() -> None:
    cfg = _sample_config()
    aliases = {
        "doc_c": "doc_b",
        "doc_b": "doc_a",  # valid multi-hop chain -> doc_a
        "doc_x": "doc_y",
        "doc_y": "doc_x",  # cycle!
        "doc_orphan_alias": "doc_gone",  # missing terminal canonical doc!
    }
    pages = [
        {
            "document_id": "doc_c",
            "page_number": 1,
            "extracted_text": "Chain page",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
            "is_synthetic": True,
        },
        {
            "document_id": "doc_x",
            "page_number": 1,
            "extracted_text": "Cycle page",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
            "is_synthetic": True,
        },
        {
            "document_id": "doc_orphan_alias",
            "page_number": 1,
            "extracted_text": "Missing terminal page",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
            "is_synthetic": True,
        },
    ]
    batches = [
        {
            "batch_record_id": "b_chain",
            "product_name": "Drug Chain",
            "batch_number_original": "CH-1",
            "manufacturer": "Mfg C",
            "document_id": "doc_c",
            "page_number": 1,
            "extraction_status": "ACCEPTED",
            "raw_row_text": "Drug Chain | CH-1",
            "is_synthetic": True,
        },
        {
            "batch_record_id": "b_cycle",
            "product_name": "Drug Cycle",
            "batch_number_original": "CY-1",
            "manufacturer": "Mfg Y",
            "document_id": "doc_y",
            "page_number": 1,
            "extraction_status": "ACCEPTED",
            "raw_row_text": "Drug Cycle | CY-1",
            "is_synthetic": True,
        },
    ]
    res = transform_to_silver(
        [],
        config=cfg,
        bronze_pages=pages,
        bronze_batches=batches,
        existing_document_ids=["doc_a"],
        existing_alias_to_canonical=aliases,
    )
    _assert_reconciled(res)
    assert res.metrics.pages_valid == 1
    assert res.page_rows[0]["document_id"] == "doc_a"
    assert res.page_rows[0]["original_document_id"] == "doc_c"

    assert res.metrics.batches_valid == 1
    assert res.batch_rows[0]["document_id"] == "doc_a"
    assert res.batch_rows[0]["original_document_id"] == "doc_c"

    codes_by_doc = {
        (q["entity_type"], q["document_id"]): q["rejection_code"]
        for q in res.quarantine_rows
    }
    assert codes_by_doc[("PAGE", "doc_x")] == "ALIAS_CYCLE"
    assert codes_by_doc[("PAGE", "doc_orphan_alias")] == "ORPHAN_PAGE_DOCUMENT"
    assert codes_by_doc[("BATCH", "doc_y")] == "ALIAS_CYCLE"


def test_reused_page_id_conflict_and_exact_rerun_duplicate() -> None:
    cfg = _sample_config()
    # Same page_id, same (doc, page) -> exact duplicate.
    exact_dup = {
        "page_id": "p_shared_id",
        "document_id": "doc_1",
        "page_number": 1,
        "extracted_text": "Same",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    # Same page_id, DIFFERENT (doc, page) -> PAGE_KEY_CONFLICT!
    conflict_cross_run = {
        "page_id": "p_shared_id",
        "document_id": "doc_2",
        "page_number": 3,
        "extracted_text": "Different owner",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    # Within-run reused page_id with conflicting (doc, page).
    first_new = {
        "page_id": "p_new_id",
        "document_id": "doc_2",
        "page_number": 1,
        "extracted_text": "First",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    conflict_in_run = {
        "page_id": "p_new_id",
        "document_id": "doc_2",
        "page_number": 2,
        "extracted_text": "Conflicting second",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    res = transform_to_silver(
        [],
        config=cfg,
        bronze_pages=[exact_dup, conflict_cross_run, first_new, conflict_in_run],
        existing_document_ids=["doc_1", "doc_2"],
        existing_page_id_to_doc_page={"p_shared_id": ("doc_1", 1)},
    )
    _assert_reconciled(res)
    assert res.metrics.pages_valid == 1
    assert res.metrics.pages_duplicates == 1
    assert res.metrics.pages_invalid == 2
    assert {q["rejection_code"] for q in res.quarantine_rows} == {"PAGE_KEY_CONFLICT"}


def test_alias_rerun_idempotency_equivalent_utc_and_synthetic_malformed_page() -> None:
    cfg = _sample_config()
    # Exact same UTC instant: 04:30Z == 10:00+05:30 -> tie-break on document_id ("doc_alpha" < "doc_zeta").
    doc_zeta = _valid_doc(
        document_id="doc_zeta",
        source_id="src_z",
        file_hash="2" * 64,
        retrieved_at="2026-12-27T04:30:00Z",
    )
    doc_alpha = _valid_doc(
        document_id="doc_alpha",
        source_id="src_a",
        file_hash="2" * 64,
        retrieved_at="2026-12-27T10:00:00+05:30",
    )
    malformed_no_flag = {
        "parse_status": "MALFORMED",
        "parse_error": "Invalid JSON",
        "raw_record_json": "{synthetic-broken",
    }

    run1 = transform_to_silver(
        [doc_zeta, doc_alpha],
        config=cfg,
        bronze_pages=[malformed_no_flag],
        pages_is_synthetic=True,
    )
    _assert_reconciled(run1)
    assert run1.document_rows[0]["document_id"] == "doc_alpha"
    assert len(run1.document_alias_rows) == 1
    assert run1.quarantine_rows[0]["is_synthetic"] is True
    assert run1.metrics_row["submitted_documents"] == 0
    assert run1.metrics_row["inserted_documents"] is None

    # Rerun passing existing_alias_ids emits 0 duplicate alias rows.
    run2 = transform_to_silver(
        [doc_zeta, doc_alpha],
        config=cfg,
        existing_document_ids=[r["document_id"] for r in run1.document_rows],
        existing_hash_to_document_id={
            r["file_hash"]: r["document_id"] for r in run1.document_rows
        },
        existing_alias_ids=[a["alias_id"] for a in run1.document_alias_rows],
    )
    _assert_reconciled(run2)
    assert run2.document_rows == ()
    assert run2.document_alias_rows == ()
    assert run2.metrics.documents_duplicates == 2


def _load_notebook_merge_helpers(fake_spark):
    """Extract and bind only the Delta history/merge helper functions from the notebook."""
    notebook_path = (
        Path(__file__).resolve().parent.parent.parent
        / "databricks"
        / "silver_transformation.py"
    )
    source = notebook_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(notebook_path))
    wanted = {
        "_read_delta_history_version",
        "_parse_non_negative_int",
        "_read_last_merge_inserted_count",
        "_merge_delta_table",
    }
    selected = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted
    ]
    assert {n.name for n in selected} == wanted
    mod = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(mod)
    ns: dict = {
        "spark": fake_spark,
        "T": type("_FakeT", (), {"StructType": object}),
    }
    exec(compile(mod, str(notebook_path), "exec"), ns)
    return ns


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def collect(self):
        return self._rows


class _FakeWriter:
    def __init__(self, fail_exc=None):
        self._fail_exc = fail_exc

    def format(self, _fmt):
        return self

    def mode(self, _mode):
        return self

    def saveAsTable(self, _table):
        if self._fail_exc is not None:
            raise self._fail_exc


class _FakeDF:
    def __init__(self, fail_exc=None):
        self.write = _FakeWriter(fail_exc=fail_exc)

    def createOrReplaceTempView(self, _name):
        return None


class _FakeCatalog:
    def __init__(self, exists: bool):
        self._exists = exists

    def tableExists(self, _name: str) -> bool:
        return self._exists


class _FakeSpark:
    def __init__(self, *, table_exists: bool, history_seq: list, merge_exc=None):
        self.catalog = _FakeCatalog(table_exists)
        self._history_seq = list(history_seq)
        self._merge_exc = merge_exc
        self.queries: list[str] = []

    def createDataFrame(self, _rows, schema=None):
        return _FakeDF()

    def sql(self, query: str):
        self.queries.append(query)
        if "DESCRIBE HISTORY" in query:
            nxt = self._history_seq.pop(0)
            if isinstance(nxt, BaseException):
                raise nxt
            return _FakeResult(nxt)
        if "MERGE INTO" in query and self._merge_exc is not None:
            raise self._merge_exc
        return _FakeResult([])


def test_delta_merge_inserted_metrics_strict_verification() -> None:
    # 1. Valid newer MERGE after previous non-MERGE operation -> exact count returned.
    spark_ok = _FakeSpark(
        table_exists=True,
        history_seq=[
            [{"version": 4, "operation": "WRITE", "operationMetrics": {"numTargetRowsInserted": "99"}}],
            [{"version": 5, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": "2"}}],
        ],
    )
    ns = _load_notebook_merge_helpers(spark_ok)
    assert ns["_merge_delta_table"]([{"a": 1}, {"a": 2}, {"a": 3}], object(), "c.s.t", "`c`.`s`.`t`", "1=1", "v") == (3, 2)

    # 2. Version did not advance -> None (never return stale prior metric).
    spark_stale = _FakeSpark(
        table_exists=True,
        history_seq=[
            [{"version": 5, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": "7"}}],
            [{"version": 5, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": "7"}}],
        ],
    )
    assert _load_notebook_merge_helpers(spark_stale)["_merge_delta_table"](
        [{"a": 1}], object(), "c.s.t", "`c`.`s`.`t`", "1=1", "v"
    ) == (1, None)

    # 3. Latest operation after MERGE is not MERGE -> None.
    spark_wrong_op = _FakeSpark(
        table_exists=True,
        history_seq=[
            [{"version": 5, "operation": "WRITE", "operationMetrics": {}}],
            [{"version": 6, "operation": "OPTIMIZE", "operationMetrics": {"numTargetRowsInserted": "4"}}],
        ],
    )
    assert _load_notebook_merge_helpers(spark_wrong_op)["_merge_delta_table"](
        [{"a": 1}], object(), "c.s.t", "`c`.`s`.`t`", "1=1", "v"
    ) == (1, None)

    # 4. Missing, malformed, negative, boolean, or non-numeric metrics -> None.
    bad_metrics_entries = [
        {"version": 6, "operation": "MERGE"},  # missing operationMetrics
        {"version": 6, "operation": "MERGE", "operationMetrics": "not-a-dict"},
        {"version": 6, "operation": "MERGE", "operationMetrics": {}},
        {"version": 6, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": -1}},
        {"version": 6, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": "-3"}},
        {"version": 6, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": True}},
        {"version": 6, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": False}},
        {"version": 6, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": "1.5"}},
        {"version": 6, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": "²"}},
        {"version": 6, "operation": "MERGE", "operationMetrics": {"numTargetRowsInserted": "abc"}},
    ]
    for entry in bad_metrics_entries:
        sp = _FakeSpark(
            table_exists=True,
            history_seq=[[{"version": 5, "operation": "WRITE"}], [entry]],
        )
        # Missing key raises KeyError in fake Row, caught cleanly as None.
        assert _load_notebook_merge_helpers(sp)["_merge_delta_table"](
            [{"a": 1}], object(), "c.s.t", "`c`.`s`.`t`", "1=1", "v"
        ) == (1, None), f"Expected None for entry={entry}"

    # 5. History inspection failure returns None without raising.
    sp_hist_fail = _FakeSpark(
        table_exists=True,
        history_seq=[[{"version": 5, "operation": "WRITE"}], RuntimeError("history denied")],
    )
    assert _load_notebook_merge_helpers(sp_hist_fail)["_merge_delta_table"](
        [{"a": 1}], object(), "c.s.t", "`c`.`s`.`t`", "1=1", "v"
    ) == (1, None)

    # 6. Original MERGE exception is NOT masked by history inspection failure.
    sp_merge_fail = _FakeSpark(
        table_exists=True,
        history_seq=[RuntimeError("pre-history denied")],
        merge_exc=ValueError("real merge error"),
    )
    with pytest.raises(ValueError, match="real merge error"):
        _load_notebook_merge_helpers(sp_merge_fail)["_merge_delta_table"](
            [{"a": 1}], object(), "c.s.t", "`c`.`s`.`t`", "1=1", "v"
        )

    # 7. Initial table creation reports exact submitted and inserted counts.
    sp_init = _FakeSpark(table_exists=False, history_seq=[])
    assert _load_notebook_merge_helpers(sp_init)["_merge_delta_table"](
        [{"a": 1}, {"a": 2}], object(), "c.s.t", "`c`.`s`.`t`", "1=1", "v"
    ) == (2, 2)


def test_page_quarantine_preserves_none_true_false_synthetic_provenance() -> None:
    cfg = _sample_config()
    pages = [
        # Unknown None -> ORPHAN_PAGE_DOCUMENT
        {
            "page_id": "p_orphan_none",
            "document_id": "doc_missing",
            "page_number": 1,
            "extracted_text": "orphan",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
        },
        # Unknown None -> INVALID_PAGE_NUMBER
        {
            "page_id": "p_badnum_none",
            "document_id": "doc_1",
            "page_number": 0,
            "extracted_text": "bad num",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
        },
        # Unknown None -> PAGE_KEY_CONFLICT (reused page_id)
        {
            "page_id": "p_existing",
            "document_id": "doc_1",
            "page_number": 9,
            "extracted_text": "conflict reused id",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
        },
        # Unknown None -> PAGE_KEY_CONFLICT (distinct page_id, existing doc/page)
        {
            "page_id": "p_alt_conflict",
            "document_id": "doc_1",
            "page_number": 1,
            "extracted_text": "conflict doc/page",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
        },
        # Explicit True -> ORPHAN_PAGE_DOCUMENT
        {
            "page_id": "p_orphan_true",
            "document_id": "doc_missing",
            "page_number": 2,
            "extracted_text": "orphan true",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
            "is_synthetic": True,
        },
        # Explicit False -> ORPHAN_PAGE_DOCUMENT
        {
            "page_id": "p_orphan_false",
            "document_id": "doc_missing",
            "page_number": 3,
            "extracted_text": "orphan false",
            "extraction_status": "EXTRACTED",
            "parser_version": "6.21.4",
            "extracted_at": "2026-12-27T10:00:00+00:00",
            "is_synthetic": False,
        },
        # MALFORMED_PAGE_JSON with unknown None stays None
        {
            "page_id": "p_malformed_none",
            "parse_status": "MALFORMED",
            "parse_error": "Invalid JSON",
            "raw_record_json": "{unknown-bad",
        },
    ]

    res = transform_to_silver(
        [],
        config=cfg,
        bronze_pages=pages,
        existing_document_ids=["doc_1"],
        existing_page_id_to_doc_page={"p_existing": ("doc_1", 1)},
        pages_is_synthetic=None,
    )
    _assert_reconciled(res)
    by_src = {q["source_record_id"]: (q["rejection_code"], q["is_synthetic"]) for q in res.quarantine_rows}
    assert by_src["p_orphan_none"] == ("ORPHAN_PAGE_DOCUMENT", None)
    assert by_src["p_badnum_none"] == ("INVALID_PAGE_NUMBER", None)
    assert by_src["p_existing"] == ("PAGE_KEY_CONFLICT", None)
    assert by_src["p_alt_conflict"] == ("PAGE_KEY_CONFLICT", None)
    assert by_src["p_orphan_true"] == ("ORPHAN_PAGE_DOCUMENT", True)
    assert by_src["p_orphan_false"] == ("ORPHAN_PAGE_DOCUMENT", False)
    assert by_src["p_malformed_none"] == ("MALFORMED_PAGE_JSON", None)


def test_silver_imports_without_pdfplumber_or_pypdf() -> None:
    import subprocess
    import sys

    root = str(Path(__file__).resolve().parent.parent.parent)
    code = (
        "import sys; "
        "sys.modules['pdfplumber'] = None; "
        "sys.modules['pypdf'] = None; "
        "import ingestion.silver as s; "
        "assert 'pdfplumber' not in sys.modules or sys.modules['pdfplumber'] is None; "
        "assert 'pypdf' not in sys.modules or sys.modules['pypdf'] is None; "
        "cfg = s.SilverConfig(catalog='c', schema_bronze='b', schema_silver='s'); "
        "res = s.transform_to_silver([], config=cfg); "
        "assert res.metrics.total == 0"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_normalize_batch_number_backward_compatibility_and_notebook_error_detail() -> None:
    from backend.core.normalization import normalize_batch_number as core_norm
    from ingestion.batch_extractor import normalize_batch_number as ext_norm

    assert core_norm is ext_norm
    assert ext_norm(" ab-12/3 ") == "AB123"
    assert ext_norm("N/A") is None

    nb_src = (
        Path(__file__).resolve().parent.parent.parent
        / "databricks"
        / "silver_transformation.py"
    ).read_text(encoding="utf-8")
    assert "Original import error: {exc}" in nb_src


def _load_notebook_merge_fn():
    nb_path = (
        Path(__file__).resolve().parent.parent.parent
        / "databricks"
        / "silver_transformation.py"
    )
    src = nb_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(nb_path))
    wanted = {
        "_read_delta_history_version",
        "_parse_non_negative_int",
        "_read_last_merge_inserted_count",
        "_merge_delta_table",
    }
    fn_nodes = [
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted
    ]
    mod = ast.Module(body=fn_nodes, type_ignores=[])
    ast.fix_missing_locations(mod)

    class _FakeWriter:
        def __init__(self, calls: list[tuple[str, object]]) -> None:
            self._calls = calls

        def format(self, fmt: str):
            self._calls.append(("format", fmt))
            return self

        def mode(self, m: str):
            self._calls.append(("mode", m))
            return self

        def saveAsTable(self, tbl: str):
            self._calls.append(("saveAsTable", tbl))

    class _FakeDF:
        def __init__(self, rows: list[dict], schema: object, calls: list[tuple[str, object]]) -> None:
            self.rows = rows
            self.schema = schema
            self.write = _FakeWriter(calls)
            self._calls = calls

        def createOrReplaceTempView(self, name: str) -> None:
            self._calls.append(("createOrReplaceTempView", name))

    class _FakeCatalog:
        def __init__(self, exists: bool) -> None:
            self._exists = exists

        def tableExists(self, name: str) -> bool:
            return self._exists

    class _FakeSpark:
        def __init__(self, exists: bool) -> None:
            self.calls: list[tuple[str, object]] = []
            self.catalog = _FakeCatalog(exists)
            self._hist_calls = 0

        def createDataFrame(self, rows: list[dict], schema: object = None):
            self.calls.append(("createDataFrame", (list(rows), schema)))
            return _FakeDF(rows, schema, self.calls)

        def sql(self, query: str):
            self.calls.append(("sql", query))
            if query.startswith("DESCRIBE HISTORY"):
                self._hist_calls += 1
                ver = 0 if self._hist_calls == 1 else 1
                row = {
                    "version": ver,
                    "operation": "MERGE",
                    "operationMetrics": {"numTargetRowsInserted": "2"},
                }

                class _Res:
                    def collect(self):
                        return [row]

                return _Res()
            return None

    class _T:
        StructType = object

    def _run(exists: bool, rows: list[dict]):
        spark = _FakeSpark(exists)
        ns = {"spark": spark, "T": _T}
        exec(compile(mod, str(nb_path), "exec"), ns)
        res = ns["_merge_delta_table"](
            rows,
            "FAKE_SCHEMA",
            "cat.silver.tbl",
            "`cat`.`silver`.`tbl`",
            "target.id = source.id",
            "_stage",
        )
        return res, spark.calls

    return _run


def test_merge_delta_table_empty_and_non_empty_table_creation() -> None:
    run_merge = _load_notebook_merge_fn()

    # 1. Missing table + empty rows -> creates empty Delta table with exact schema.
    res1, calls1 = run_merge(False, [])
    assert res1 == (0, 0)
    assert ("createDataFrame", ([], "FAKE_SCHEMA")) in calls1
    assert ("mode", "append") in calls1
    assert ("saveAsTable", "`cat`.`silver`.`tbl`") in calls1

    # 2. Existing table + empty rows -> returns (0, 0) without MERGE or writes.
    res2, calls2 = run_merge(True, [])
    assert res2 == (0, 0)
    assert calls2 == []

    # 3. Existing table + non-empty rows -> executes MERGE INTO and reads history.
    res3, calls3 = run_merge(True, [{"id": "1"}, {"id": "2"}])
    assert res3 == (2, 2)
    assert any(k == "sql" and "MERGE INTO" in str(v) for k, v in calls3)


def test_silver_distinguishes_already_persisted_from_within_batch_duplicates() -> None:
    cfg = _sample_config()
    doc1 = _valid_doc(document_id="doc_1", source_id="src_a", file_hash="1" * 64)
    doc2 = _valid_doc(document_id="doc_2", source_id="src_a", file_hash="2" * 64)
    page1 = {
        "page_id": "doc_1_p0001",
        "document_id": "doc_1",
        "page_number": 1,
        "extracted_text": "Page 1 text",
        "extraction_status": "EXTRACTED",
        "parser_version": "6.21.4",
        "extracted_at": "2026-12-27T10:00:00+00:00",
        "is_synthetic": True,
    }
    batch1 = _bronze_batch_wrapper(
        {
            "batch_record_id": "batch_1",
            "product_name": "Drug A",
            "batch_number_original": "B-1",
            "manufacturer": "Mfg A",
            "document_id": "doc_1",
            "page_number": 1,
            "extraction_status": "ACCEPTED",
            "raw_row_text": "Drug A | B-1 | Mfg A",
            "is_synthetic": True,
        }
    )

    # 1. Initial ingestion: all new, zero duplicates.
    r_init = transform_to_silver([doc1], config=cfg, bronze_pages=[page1], bronze_batches=[batch1])
    _assert_reconciled(r_init)
    assert r_init.metrics.valid == 3
    assert r_init.metrics.duplicates == 0
    assert r_init.metrics.already_persisted == 0
    assert r_init.metrics.within_batch_duplicates == 0

    # 2. Rerun with existing Silver records: all 3 counted as already_persisted, 0 within_batch.
    r_rerun = transform_to_silver(
        [doc1],
        config=cfg,
        bronze_pages=[page1],
        bronze_batches=[batch1],
        existing_document_ids=["doc_1"],
        existing_hash_to_document_id={"1" * 64: "doc_1"},
        existing_page_ids=["doc_1_p0001"],
        existing_doc_pages=[("doc_1", 1)],
        existing_page_id_to_doc_page={"doc_1_p0001": ("doc_1", 1)},
        existing_batch_record_ids=["batch_1"],
    )
    _assert_reconciled(r_rerun)
    assert r_rerun.metrics.valid == 0
    assert r_rerun.metrics.duplicates == 3
    assert r_rerun.metrics.already_persisted == 3
    assert r_rerun.metrics.within_batch_duplicates == 0
    assert r_rerun.metrics.already_persisted + r_rerun.metrics.within_batch_duplicates == r_rerun.metrics.duplicates

    # 3. Genuine duplicates within current input: 0 already_persisted, 3 within_batch_duplicates.
    r_inbatch = transform_to_silver(
        [doc1, doc1],
        config=cfg,
        bronze_pages=[page1, page1],
        bronze_batches=[batch1, batch1],
    )
    _assert_reconciled(r_inbatch)
    assert r_inbatch.metrics.valid == 3
    assert r_inbatch.metrics.duplicates == 3
    assert r_inbatch.metrics.already_persisted == 0
    assert r_inbatch.metrics.within_batch_duplicates == 3
    assert r_inbatch.metrics.already_persisted + r_inbatch.metrics.within_batch_duplicates == r_inbatch.metrics.duplicates

    # 4. Mixed existing + new + repeated existing in same input.
    r_mixed = transform_to_silver(
        [doc1, doc1, doc2],
        config=cfg,
        existing_document_ids=["doc_1"],
        existing_hash_to_document_id={"1" * 64: "doc_1"},
    )
    _assert_reconciled(r_mixed)
    assert r_mixed.metrics.total == 3
    assert r_mixed.metrics.valid == 1
    assert r_mixed.metrics.duplicates == 2
    assert r_mixed.metrics.already_persisted == 1
    assert r_mixed.metrics.within_batch_duplicates == 1
