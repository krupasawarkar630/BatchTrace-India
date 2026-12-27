"""Unit tests for Prompt 11 Gold analytics model, snippets, lookup, and SQL views.

Uses synthetic fixtures only — does not connect to Databricks or claim live
workspace execution.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from ingestion.bronze import BronzeConfigError
from ingestion.gold import GoldConfig, build_gold_layer, lookup_batch_search


def _sample_config(max_snippet_chars: int = 40) -> GoldConfig:
    return GoldConfig(
        catalog="test_catalog",
        schema_bronze="test_bronze",
        schema_silver="test_silver",
        schema_gold="test_gold",
        max_snippet_chars=max_snippet_chars,
    )


def _doc(
    *,
    document_id: str,
    file_hash: str,
    source_id: str = "src_a",
    agency: str | None = "Test Agency",
    category: str | None = "Drug Alert",
    publication_date: str | None = "2026-12-15",
    retrieved_at: str = "2026-12-27T10:00:00+00:00",
    extraction_status: str = "EXTRACTED",
    source_verification_status: str = "VERIFIED",
    is_synthetic: bool = True,
) -> dict:
    return {
        "document_id": document_id,
        "source_document_id": None,
        "source_id": source_id,
        "title": f"Title {document_id}",
        "agency": agency,
        "category": category,
        "publication_date": publication_date,
        "source_url": f"https://example.org/{document_id}.pdf",
        "retrieved_at": retrieved_at,
        "original_filename": f"{document_id}.pdf",
        "file_hash": file_hash,
        "file_type": "pdf",
        "extraction_status": extraction_status,
        "document_status": "ACCEPTED",
        "source_verification_status": source_verification_status,
        "is_synthetic": is_synthetic,
        "updated_at": retrieved_at,
    }


def _batch(
    *,
    batch_record_id: str,
    document_id: str,
    batch_orig: str,
    batch_norm: str,
    manufacturer: str,
    product_name: str = "Synthetic Drug",
    page_number: int = 2,
    is_synthetic: bool = True,
) -> dict:
    return {
        "batch_record_id": batch_record_id,
        "product_name": product_name,
        "batch_number_original": batch_orig,
        "batch_number_normalized": batch_norm,
        "manufacturer": manufacturer,
        "manufacturing_date": "2026-01",
        "expiry_date": "2027-12",
        "failure_reason": "Assay",
        "reporting_lab": "Test Lab",
        "alert_month": "2026-12",
        "list_type": "SYNTHETIC_NSQ",
        "document_id": document_id,
        "original_document_id": document_id,
        "page_number": page_number,
        "continued_on_pages": None,
        "extraction_status": "ACCEPTED",
        "original_extracted_row": f"{product_name} | {batch_orig} | {manufacturer}",
        "is_synthetic": is_synthetic,
        "updated_at": "2026-12-27T11:00:00+00:00",
    }


def test_gold_config_validation() -> None:
    cfg = _sample_config()
    assert cfg.qualified_document_search_view == "`test_catalog`.`test_gold`.`document_search`"
    assert cfg.qualified_batch_search_view == "`test_catalog`.`test_gold`.`batch_search`"

    with pytest.raises(BronzeConfigError):
        GoldConfig(catalog="<placeholder>", schema_bronze="b", schema_silver="s", schema_gold="g")
    with pytest.raises(BronzeConfigError):
        GoldConfig(
            catalog="c",
            schema_bronze="b",
            schema_silver="s",
            schema_gold="g",
            max_snippet_chars=0,
        )
    with pytest.raises(BronzeConfigError):
        GoldConfig(
            catalog="c",
            schema_bronze="b",
            schema_silver="s",
            schema_gold="g",
            max_snippet_chars=True,  # type: ignore[arg-type]
        )


def test_gold_reconciles_deduplicates_separates_synthetic_and_bounds_snippets() -> None:
    cfg = _sample_config(max_snippet_chars=25)
    d_real = _doc(
        document_id="doc_real_1",
        file_hash="1" * 64,
        source_id="src_real",
        agency="Agency R",
        category="Alert",
        publication_date="2026-12-10",
        retrieved_at="2026-12-27T08:00:00+00:00",
        is_synthetic=False,
    )
    # Duplicate hash of d_real (later timestamp) must NOT be counted twice.
    d_real_dup = _doc(
        document_id="doc_real_dup",
        file_hash="1" * 64,
        source_id="src_real_2",
        retrieved_at="2026-12-27T09:00:00+00:00",
        is_synthetic=False,
    )
    d_syn_missing = _doc(
        document_id="doc_syn_2",
        file_hash="2" * 64,
        source_id="src_syn",
        agency=None,
        category=None,
        publication_date=None,
        retrieved_at="2026-12-27T10:00:00+05:30",  # 04:30 UTC
        extraction_status="FAILED",
        is_synthetic=True,
    )
    pages = [
        {"page_id": "p1", "document_id": "doc_real_1", "page_number": 1, "extracted_text": "   "},
        {
            "page_id": "p2",
            "document_id": "doc_real_1",
            "page_number": 2,
            "extracted_text": "This   extracted   page   text   exceeds   twenty-five characters easily.",
        },
    ]
    batches = [
        _batch(
            batch_record_id="b1",
            document_id="doc_real_1",
            batch_orig="AB-12",
            batch_norm="AB12",
            manufacturer="Alpha Mfg",
            page_number=2,
            is_synthetic=False,
        ),
        _batch(
            batch_record_id="b2",
            document_id="doc_syn_2",
            batch_orig="ab 12",
            batch_norm="AB12",
            manufacturer="Beta Mfg",
            page_number=4,
            is_synthetic=True,
        ),
    ]

    result = build_gold_layer(
        silver_documents=[d_real_dup, d_real, d_syn_missing],
        silver_pages=pages,
        silver_batches=batches,
        silver_quarantine=[{"quarantine_id": "q1"}],
        config=cfg,
        built_at="2026-12-27T12:00:00+00:00",
    )

    assert result.reconciliation.all_reconciled is True
    assert result.reconciliation.silver_unique_documents == 2
    assert result.reconciliation.gold_document_search_count == 2
    assert result.reconciliation.agency_summary_document_total == 2
    assert result.reconciliation.category_summary_document_total == 2
    assert result.reconciliation.source_summary_document_total == 2
    assert result.reconciliation.gold_batch_search_count == 2
    assert result.reconciliation.agency_summary_batch_total == 2

    ds = {r["document_id"]: r for r in result.document_search}
    assert ds["doc_real_1"]["page_count"] == 2
    assert ds["doc_real_1"]["batch_record_count"] == 1
    assert ds["doc_real_1"]["snippet_truncated"] is True
    assert ds["doc_real_1"]["snippet_source_page"] == 2
    assert len(ds["doc_real_1"]["text_snippet"]) <= 25
    assert ds["doc_real_1"]["content_origin"] == "gold_search_projection"

    assert ds["doc_syn_2"]["text_snippet"] is None
    assert ds["doc_syn_2"]["snippet_truncated"] is False
    assert ds["doc_syn_2"]["publication_period"] == "UNKNOWN"
    assert ds["doc_syn_2"]["is_synthetic"] is True

    # Real and synthetic remain separated in summaries; missing optional metadata explicit.
    agency_keys = {(r["agency"], r["time_period"], r["is_synthetic"]) for r in result.agency_summary}
    assert agency_keys == {
        ("Agency R", "2026-12", False),
        ("UNSPECIFIED", "UNKNOWN", True),
    }
    cat_keys = {(r["category"], r["time_period"], r["is_synthetic"]) for r in result.category_summary}
    assert cat_keys == {
        ("Alert", "2026-12", False),
        ("UNSPECIFIED", "UNKNOWN", True),
    }

    src_by_id = {r["source_id"]: r for r in result.source_summary}
    assert src_by_id["src_syn"]["extraction_failure_count"] == 1
    assert src_by_id["src_syn"]["missing_date_count"] == 1
    assert src_by_id["src_real"]["document_count"] == 1


def test_batch_search_lookup_exact_first_shared_across_manufacturers() -> None:
    cfg = _sample_config()
    d1 = _doc(document_id="doc_1", file_hash="a" * 64)
    batches = [
        _batch(
            batch_record_id="b_partial",
            document_id="doc_1",
            batch_orig="AB-1234",
            batch_norm="AB1234",
            manufacturer="Alpha Mfg",
            page_number=1,
        ),
        _batch(
            batch_record_id="b_exact_z",
            document_id="doc_1",
            batch_orig="AB-12",
            batch_norm="AB12",
            manufacturer="Zeta Mfg",
            page_number=3,
        ),
        _batch(
            batch_record_id="b_exact_a",
            document_id="doc_1",
            batch_orig="ab/12",
            batch_norm="AB12",
            manufacturer="Alpha Mfg",
            page_number=2,
        ),
    ]
    res = build_gold_layer(silver_documents=[d1], silver_batches=batches, config=cfg)

    hits = lookup_batch_search("ab 12", res.batch_search)
    assert [h["batch_record_id"] for h in hits] == ["b_exact_a", "b_exact_z", "b_partial"]
    assert hits[0]["source_url"] == "https://example.org/doc_1.pdf"
    assert hits[0]["page_number"] == 2
    assert hits[0]["batch_number_original"] == "ab/12"
    assert lookup_batch_search("N/A", res.batch_search) == []
    assert lookup_batch_search("   ", res.batch_search) == []


def test_pipeline_health_honest_when_empty_and_timezone_aware_when_populated() -> None:
    cfg = _sample_config()
    empty = build_gold_layer(silver_documents=[], config=cfg)
    assert empty.reconciliation.all_reconciled is True
    assert empty.pipeline_health["bronze_latest_status"] == "UNKNOWN"
    assert empty.pipeline_health["silver_latest_status"] == "UNKNOWN"
    assert empty.pipeline_health["silver_latest_run_id"] is None
    assert empty.pipeline_health["silver_valid"] is None
    assert empty.pipeline_health["silver_quarantine_count"] == 0
    assert empty.pipeline_health["silver_latest_run_quarantine_count"] is None
    assert empty.data_freshness_at is None
    assert empty.pipeline_health["data_freshness_at"] is None
    assert empty.built_at  # separate build metadata, never conflated with data freshness

    bronze_runs = [
        {
            "bronze_ingestion_run_id": "br_old",
            "bronze_ingested_at": "2026-12-27T10:00:00+05:30",  # 04:30 UTC
            "execution_status": "FAILED",
            "discovered": 5,
            "accepted": 0,
            "duplicates": 0,
            "rejected": 5,
        },
        {
            "bronze_ingestion_run_id": "br_new",
            "bronze_ingested_at": "2026-12-27T05:00:00Z",  # 05:00 UTC (later!)
            "execution_status": "COMPLETED",
            "discovered": 10,
            "accepted": 8,
            "duplicates": 1,
            "rejected": 1,
        },
    ]
    silver_runs = [
        {
            "silver_run_id": "sr_1",
            "processed_at": "2026-12-27T06:00:00Z",
            "execution_status": "COMPLETED",
            "total": 8,
            "valid": 7,
            "invalid": 1,
            "duplicates": 0,
            "missing_source_url": 0,
            "missing_date": 2,
            "missing_date_valid_docs": 1,
            "extraction_failures": 0,
            "document_extraction_failures": 0,
            "page_extraction_failures": 0,
            "batch_extraction_failures": 0,
            "submitted_documents": 7,
            "inserted_documents": 7,
            "submitted_batches": 0,
            "inserted_batches": 0,
        }
    ]
    pop = build_gold_layer(
        silver_documents=[],
        bronze_pipeline_runs=bronze_runs,
        silver_quality_metrics=silver_runs,
        silver_quarantine=[
            {"quarantine_id": "q_old", "silver_run_id": "sr_0"},
            {"quarantine_id": "q_cur", "silver_run_id": "sr_1"},
        ],
        config=cfg,
    )
    h = pop.pipeline_health
    assert h["bronze_latest_run_id"] == "br_new"
    assert h["bronze_latest_status"] == "COMPLETED"
    assert h["silver_latest_run_id"] == "sr_1"
    assert h["silver_inserted_documents"] == 7
    assert h["silver_quarantine_count"] == 2
    assert h["silver_latest_run_quarantine_count"] == 1
    assert h["data_freshness_at"] == "2026-12-27T06:00:00Z"

    # Newer Bronze run than Silver run must win data_freshness_at.
    newer_bronze = build_gold_layer(
        silver_documents=[],
        bronze_pipeline_runs=[
            {
                "bronze_ingestion_run_id": "br_latest",
                "bronze_ingested_at": "2026-12-27T08:00:00Z",
                "execution_status": "COMPLETED",
            }
        ],
        silver_quality_metrics=silver_runs,
        config=cfg,
    )
    assert newer_bronze.data_freshness_at == "2026-12-27T08:00:00Z"
    assert newer_bronze.pipeline_health["data_freshness_at"] == "2026-12-27T08:00:00Z"

    # Bronze-only run keeps Silver UNKNOWN.
    bronze_only = build_gold_layer(
        silver_documents=[],
        bronze_pipeline_runs=bronze_runs,
        config=cfg,
    )
    assert bronze_only.pipeline_health["silver_latest_status"] == "UNKNOWN"
    assert bronze_only.pipeline_health["silver_latest_run_quarantine_count"] is None
    assert bronze_only.data_freshness_at == "2026-12-27T05:00:00Z"

    # Silver-only run keeps Bronze UNKNOWN.
    silver_only = build_gold_layer(
        silver_documents=[],
        silver_quality_metrics=silver_runs,
        silver_quarantine=[{"quarantine_id": "q_cur", "silver_run_id": "sr_1"}],
        config=cfg,
    )
    assert silver_only.pipeline_health["bronze_latest_status"] == "UNKNOWN"
    assert silver_only.pipeline_health["bronze_latest_run_id"] is None
    assert silver_only.pipeline_health["silver_latest_run_quarantine_count"] == 1
    assert silver_only.data_freshness_at == "2026-12-27T06:00:00Z"


def test_source_summary_uses_utc_latest_retrieved_at() -> None:
    cfg = _sample_config()
    docs = [
        _doc(
            document_id="d1",
            file_hash="3" * 64,
            source_id="src_tz",
            retrieved_at="2026-12-27T10:00:00+05:30",  # 04:30 UTC
            source_verification_status="VERIFIED",
        ),
        _doc(
            document_id="d2",
            file_hash="4" * 64,
            source_id="src_tz",
            retrieved_at="2026-12-27T05:00:00Z",  # 05:00 UTC (later!)
            source_verification_status="PERMISSION_REQUIRED",
        ),
    ]
    res = build_gold_layer(silver_documents=docs, config=cfg)
    assert len(res.source_summary) == 1
    s = res.source_summary[0]
    assert s["latest_retrieved_at"] == "2026-12-27T05:00:00Z"
    assert s["source_verification_status"] == "MIXED"


def test_duplicate_file_hash_loser_verification_status_does_not_pollute_source_summary() -> None:
    cfg = _sample_config()
    winner = _doc(
        document_id="doc_win",
        file_hash="a" * 64,
        source_id="src_same",
        retrieved_at="2026-12-27T10:00:00+05:30",  # 04:30 UTC (earlier)
        source_verification_status="VERIFIED",
    )
    loser_dup = _doc(
        document_id="doc_lose",
        file_hash="a" * 64,
        source_id="src_same",
        retrieved_at="2026-12-27T05:00:00Z",  # 05:00 UTC (later -> dropped)
        source_verification_status="PERMISSION_REQUIRED",
    )
    res = build_gold_layer(silver_documents=[loser_dup, winner], config=cfg)
    assert len(res.document_search) == 1
    assert res.document_search[0]["document_id"] == "doc_win"
    assert len(res.source_summary) == 1
    assert res.source_summary[0]["source_verification_status"] == "VERIFIED"


def test_reconciliation_catches_orphan_pages_and_batches_and_deduplicates_batch_ids() -> None:
    cfg = _sample_config()
    doc = _doc(document_id="doc_ok", file_hash="6" * 64, source_verification_status=None)  # type: ignore[arg-type]
    orphan_page = {"page_id": "p_orphan", "document_id": "doc_missing", "page_number": 1, "extracted_text": "x"}
    dup_batch_a = _batch(
        batch_record_id="b_same",
        document_id="doc_ok",
        batch_orig="B-1",
        batch_norm="B1",
        manufacturer="Mfg",
    )
    dup_batch_b = dict(dup_batch_a)
    orphan_batch = _batch(
        batch_record_id="b_orphan",
        document_id="doc_missing",
        batch_orig="B-2",
        batch_norm="B2",
        manufacturer="Mfg",
    )
    res = build_gold_layer(
        silver_documents=[doc],
        silver_pages=[orphan_page],
        silver_batches=[dup_batch_a, dup_batch_b, orphan_batch],
        config=cfg,
    )
    rec = res.reconciliation
    assert rec.all_reconciled is False
    assert rec.silver_unique_pages == 1
    assert rec.gold_document_page_total == 0
    assert rec.silver_unique_batches == 2  # duplicate b_same collapsed
    assert rec.agency_summary_batch_total == 1
    assert rec.category_summary_batch_total == 1
    assert rec.source_summary_batch_total == 1
    assert res.source_summary[0]["source_verification_status"] is None


def test_lookup_batch_search_tie_breaks_across_documents_and_pages() -> None:
    cfg = _sample_config()
    d1 = _doc(document_id="doc_1", file_hash="a" * 64)
    d2 = _doc(document_id="doc_2", file_hash="b" * 64)
    batches = [
        _batch(batch_record_id="b3", document_id="doc_2", batch_orig="T-1", batch_norm="T1", manufacturer="Mfg", page_number=1),
        _batch(batch_record_id="b2", document_id="doc_1", batch_orig="T-1", batch_norm="T1", manufacturer="Mfg", page_number=3),
        _batch(batch_record_id="b1", document_id="doc_1", batch_orig="T-1", batch_norm="T1", manufacturer="Mfg", page_number=1),
    ]
    res = build_gold_layer(silver_documents=[d1, d2], silver_batches=batches, config=cfg)
    assert [h["batch_record_id"] for h in lookup_batch_search("t 1", res.batch_search)] == [
        "b1",
        "b2",
        "b3",
    ]


def _extract_view_blocks(sql_text: str) -> dict[str, str]:
    pattern = re.compile(
        r"CREATE OR REPLACE VIEW `\$\{catalog\}`\.`\$\{schema_gold\}`\.`([a-z_]+)` AS\s*(.*?);",
        re.DOTALL,
    )
    return {m.group(1): m.group(2) for m in pattern.finditer(sql_text)}


def _extract_outer_select_columns(view_body: str) -> list[str]:
    """Parse exact projected column names from a view's final top-level SELECT."""
    depth = 0
    last_top_select = -1
    i = 0
    upper = view_body.upper()
    while i < len(view_body):
        ch = view_body[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and upper.startswith("SELECT", i):
            before_ok = i == 0 or not (upper[i - 1].isalnum() or upper[i - 1] == "_")
            after_pos = i + 6
            after_ok = after_pos >= len(upper) or not (
                upper[after_pos].isalnum() or upper[after_pos] == "_"
            )
            if before_ok and after_ok:
                last_top_select = after_pos
        i += 1
    assert last_top_select != -1, "Could not locate outer SELECT"

    # Find matching top-level FROM after last_top_select.
    depth = 0
    from_pos = len(view_body)
    i = last_top_select
    while i < len(view_body):
        ch = view_body[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and upper.startswith("FROM", i):
            before_ok = i == 0 or not (upper[i - 1].isalnum() or upper[i - 1] == "_")
            after_pos = i + 4
            after_ok = after_pos >= len(upper) or not (
                upper[after_pos].isalnum() or upper[after_pos] == "_"
            )
            if before_ok and after_ok:
                from_pos = i
                break
        i += 1

    select_list = view_body[last_top_select:from_pos]
    # Split on top-level commas.
    parts: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(select_list):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(select_list[start:idx].strip())
            start = idx + 1
    parts.append(select_list[start:].strip())

    cols: list[str] = []
    for expr in parts:
        m = re.search(r"\bAS\s+`?([A-Za-z_][A-Za-z0-9_]*)`?\s*$", expr, re.IGNORECASE)
        if m:
            cols.append(m.group(1))
        else:
            m2 = re.search(r"(?:\.|^|\s)`?([A-Za-z_][A-Za-z0-9_]*)`?\s*$", expr)
            assert m2, f"Could not parse column name from SQL expression: {expr}"
            cols.append(m2.group(1))
    return cols


def test_gold_views_sql_defines_all_six_views_safely_with_per_view_column_parity() -> None:
    root = Path(__file__).resolve().parent.parent.parent
    sql_path = root / "databricks" / "gold_views.sql"
    sql_text = sql_path.read_text(encoding="utf-8")

    views = _extract_view_blocks(sql_text)
    expected_views = {
        "document_search",
        "batch_search",
        "agency_summary",
        "category_summary",
        "pipeline_health",
        "source_summary",
    }
    assert set(views.keys()) == expected_views

    assert "DROP TABLE" not in sql_text.upper()
    assert "'${batch_query}'" not in sql_text
    assert ":batch_query" in sql_text
    assert "${max_snippet_chars}" in sql_text
    assert "MAX_BY(ds.retrieved_at, TRY_TO_TIMESTAMP(ds.retrieved_at))" in views["source_summary"]
    assert "INNER JOIN `${catalog}`.`${schema_gold}`.`document_search`" in views["source_summary"]
    assert "LEFT JOIN canon_docs d" in views["batch_search"]
    assert "TRY_TO_TIMESTAMP(s.processed_at) >= TRY_TO_TIMESTAMP(b.bronze_ingested_at)" in views["pipeline_health"]

    # Confirm EXACT ordered column-list parity for every single SQL view.
    res = build_gold_layer(
        silver_documents=[_doc(document_id="d_check", file_hash="5" * 64)],
        silver_batches=[
            _batch(
                batch_record_id="b_check",
                document_id="d_check",
                batch_orig="X-1",
                batch_norm="X1",
                manufacturer="Mfg",
            )
        ],
        config=_sample_config(),
    )
    per_view_rows = {
        "document_search": res.document_search[0],
        "batch_search": res.batch_search[0],
        "agency_summary": res.agency_summary[0],
        "category_summary": res.category_summary[0],
        "pipeline_health": res.pipeline_health,
        "source_summary": res.source_summary[0],
    }
    for view_name, sample_row in per_view_rows.items():
        actual_cols = _extract_outer_select_columns(views[view_name])
        expected_cols = list(sample_row.keys())
        assert actual_cols == expected_cols, (
            f"View '{view_name}' column mismatch.\nSQL:    {actual_cols}\nPython: {expected_cols}"
        )
