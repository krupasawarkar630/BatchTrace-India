"""Unit tests for Prompt 13 Search Service, Demo repository, and Databricks SQL filters.

Uses synthetic fixtures and mocks ONLY — never connects to Databricks or claims
live SQL search verification.
"""

from __future__ import annotations

import pytest

from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import PaginationParams
from backend.repositories.databricks import DatabricksConnectionSettings, DatabricksRepository
from backend.repositories.demo import DEMO_DATA_NOTICE, DemoBatchTraceRepository
from backend.repositories.exceptions import PermissionDeniedError, RepositoryConfigError
from backend.services.search import (
    BatchSearchFilters,
    DocumentSearchFilters,
    INDEXED_SOURCE_NOTICE,
    SearchService,
    create_search_service,
    escape_like_pattern,
)


def _demo_service() -> SearchService:
    return create_search_service(AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO))


def _db_settings() -> DatabricksConnectionSettings:
    return DatabricksConnectionSettings(
        host="ws.invalid",
        http_path="/sql/1.0/warehouses/wh",
        catalog="test_cat",
        schema_silver="test_sil",
        schema_gold="test_gld",
    )


class _FakeCursor:
    def __init__(self, rows: list[dict]):
        self._rows = rows
        self.executed: list[tuple[str, dict | None]] = []
        self.description = [(k,) for k in rows[0].keys()] if rows else []

    def execute(self, query: str, parameters=None):
        self.executed.append((query, parameters))

    def fetchmany(self, size: int):
        return self._rows[:size]

    def fetchall(self):
        return self._rows

    def close(self):
        pass


class _FakeConn:
    def __init__(self, cursor: _FakeCursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def close(self):
        pass


def test_empty_queries_do_not_execute_unbounded_scans() -> None:
    svc = _demo_service()

    doc_res = svc.search_documents(DocumentSearchFilters())
    assert doc_res.query_executed is False
    assert doc_res.total_count == 0
    assert doc_res.items == ()
    assert doc_res.indexed_scope_notice == INDEXED_SOURCE_NOTICE
    assert doc_res.demo_notice == DEMO_DATA_NOTICE
    assert doc_res.data_mode == "DEMO"

    ws_doc = svc.search_documents(DocumentSearchFilters(query="   "))
    assert ws_doc.query_executed is False

    batch_empty = svc.search_batches(BatchSearchFilters())
    assert batch_empty.query_executed is False
    assert batch_empty.items == ()

    # Non-blank placeholder batch queries must NOT match anything (even with other filters).
    for ph in ("N/A", "NIL", "---"):
        ph_res = svc.search_batches(BatchSearchFilters(batch_query=ph, manufacturer="Alpha"))
        assert ph_res.query_executed is False
        assert ph_res.total_count == 0
        assert ph_res.items == ()

    # Whitespace-only batch query with no other filters does not execute; with filter it runs safely.
    ws_batch = svc.search_batches(BatchSearchFilters(batch_query="   "))
    assert ws_batch.query_executed is False
    ws_batch_filtered = svc.search_batches(BatchSearchFilters(batch_query="   ", manufacturer="Alpha"))
    assert ws_batch_filtered.query_executed is True
    assert ws_batch_filtered.total_count == 2


def test_document_search_all_filters_dates_special_chars_and_sorting() -> None:
    svc = _demo_service()

    # Special characters %, _, ', \ treated literally.
    lit = svc.search_documents(DocumentSearchFilters(query="100%_Demo'Test\\A"))
    assert lit.query_executed is True
    assert [d.document_id for d in lit.items] == ["demo_doc_002"]
    assert lit.contains_synthetic is True
    assert lit.demo_notice == DEMO_DATA_NOTICE

    # Wildcard alone (%) must NOT act as wildcard matching all docs.
    only_pct = svc.search_documents(DocumentSearchFilters(query="%"))
    assert [d.document_id for d in only_pct.items] == ["demo_doc_002"]

    # Source ID, agency, category, extraction/document status filters.
    by_src = svc.search_documents(DocumentSearchFilters(source_id="demo_synthetic_circulars"))
    assert [d.document_id for d in by_src.items] == ["demo_doc_003"]

    by_ext = svc.search_documents(DocumentSearchFilters(extraction_status="ocr_pending"))
    assert [d.document_id for d in by_ext.items] == ["demo_doc_003"]

    by_agency_cat = svc.search_documents(
        DocumentSearchFilters(agency="Synthetic Demo Agency", category="Monthly Summary")
    )
    assert [d.document_id for d in by_agency_cat.items] == ["demo_doc_002"]

    by_doc_status = svc.search_documents(DocumentSearchFilters(document_status="ACCEPTED"))
    assert by_doc_status.total_count == 3

    # Publication date range excludes undated docs and respects bounds.
    dated = svc.search_documents(
        DocumentSearchFilters(published_from="2026-11-01", published_to="2026-11-30")
    )
    assert [d.document_id for d in dated.items] == ["demo_doc_002"]

    # Invalid date range rejected.
    with pytest.raises(RepositoryConfigError):
        svc.search_documents(
            DocumentSearchFilters(published_from="2026-12-31", published_to="2026-12-01")
        )
    with pytest.raises(RepositoryConfigError):
        svc.search_documents(DocumentSearchFilters(published_from="2026-02-30"))

    # Stable sorting across repeated calls & pagination.
    p1 = svc.search_documents(
        DocumentSearchFilters(document_status="ACCEPTED", sort_by="publication_date_asc"),
        pagination=PaginationParams(limit=2, offset=0),
    )
    p2 = svc.search_documents(
        DocumentSearchFilters(document_status="ACCEPTED", sort_by="publication_date_asc"),
        pagination=PaginationParams(limit=2, offset=2),
    )
    assert p1.total_count == 3 and p1.has_more is True
    assert p2.total_count == 3 and p2.has_more is False
    assert [d.document_id for d in p1.items + p2.items] == [
        "demo_doc_002",  # 2026-11-20
        "demo_doc_001",  # 2026-12-15
        "demo_doc_003",  # None -> last
    ]
    assert escape_like_pattern(r"100%_a\b") == r"100\%\_a\\b"


def test_batch_search_exact_before_partial_shared_and_distinct_source_records() -> None:
    svc = _demo_service()

    # Exact SYN-402 matches (3 rows: 2 same mfg distinct source rows + 1 different mfg)
    # appear BEFORE partial SYN-40299 (1 row).
    res = svc.search_batches(BatchSearchFilters(batch_query="syn-402"))
    assert res.query_executed is True
    assert res.normalized_batch_query == "SYN402"
    assert res.total_count == 4
    assert [b.match_rank for b in res.items] == [0, 0, 0, 1]
    assert [b.batch_record_id for b in res.items] == [
        "demo_batch_001",  # Alpha, demo_doc_001 page 2
        "demo_batch_004",  # Alpha, demo_doc_002 page 1 (different source document!)
        "demo_batch_002",  # Beta, demo_doc_001 page 3 (different manufacturer!)
        "demo_batch_003",  # Beta, SYN-40299 partial
    ]
    assert res.items[0].document_id == "demo_doc_001"
    assert res.items[1].document_id == "demo_doc_002"
    assert res.items[0].manufacturer == res.items[1].manufacturer == "Synthetic Alpha Pharma"
    # Provenance & exact page preserved.
    assert res.items[0].source_url == "https://example.invalid/demo/notice-2026-12.pdf"
    assert res.items[0].page_number == 2
    assert res.items[2].batch_number_original == "syn 402"
    assert all(b.is_synthetic for b in res.items)

    # All additional batch filters.
    by_mfg = svc.search_batches(BatchSearchFilters(manufacturer="Beta"))
    assert by_mfg.total_count == 2

    by_lab = svc.search_batches(BatchSearchFilters(reporting_lab="Central Lab A"))
    assert by_lab.total_count == 2

    by_month = svc.search_batches(BatchSearchFilters(alert_month="2026-11"))
    assert [b.batch_record_id for b in by_month.items] == ["demo_batch_005"]

    by_list = svc.search_batches(BatchSearchFilters(list_type="SYNTHETIC_FOLLOWUP_LIST"))
    assert [b.batch_record_id for b in by_list.items] == ["demo_batch_004"]

    by_doc = svc.search_batches(BatchSearchFilters(document_id="demo_doc_002"))
    assert [b.batch_record_id for b in by_doc.items] == ["demo_batch_004", "demo_batch_005"]

    by_special_prod = svc.search_batches(BatchSearchFilters(product_name="100%_Demo'Test\\A"))
    assert [b.batch_record_id for b in by_special_prod.items] == ["demo_batch_005"]

    # Invalid alert_month & sort_by rejected.
    with pytest.raises(RepositoryConfigError):
        svc.search_batches(BatchSearchFilters(alert_month="2026-13"))
    with pytest.raises(RepositoryConfigError):
        svc.search_batches(BatchSearchFilters(batch_query="SYN-402", sort_by="invalid"))

    # Repeated paginated calls remain deterministic.
    r1 = svc.search_batches(
        BatchSearchFilters(batch_query="SYN-402"),
        pagination=PaginationParams(limit=2, offset=0),
    )
    r2 = svc.search_batches(
        BatchSearchFilters(batch_query="SYN-402"),
        pagination=PaginationParams(limit=2, offset=2),
    )
    assert [b.batch_record_id for b in r1.items + r2.items] == [
        b.batch_record_id for b in res.items
    ]
    assert r1.has_more is True and r2.has_more is False


def test_databricks_search_parameterizes_sql_and_matches_count_filters() -> None:
    cursors: list[_FakeCursor] = []
    responses = [
        [{"total_count": 1}],
        [
            {
                "document_id": "d1",
                "source_document_id": "SRC-1",
                "source_id": "s1",
                "title": "Sample Doc",
                "agency": "Agency X",
                "category": "Alert",
                "publication_date": "2026-12-01",
                "publication_period": "2026-12",
                "source_url": "https://example.org/d1.pdf",
                "retrieved_at": "2026-12-27T10:00:00Z",
                "original_filename": "d1.pdf",
                "file_hash": "a" * 64,
                "file_type": "pdf",
                "extraction_status": "EXTRACTED",
                "document_status": "ACCEPTED",
                "page_count": 2,
                "batch_record_count": 1,
                "text_snippet": "snippet",
                "snippet_truncated": False,
                "snippet_source_page": 1,
                "content_origin": "gold_search_projection",
                "is_synthetic": False,
                "data_freshness_at": "2026-12-27T10:00:00Z",
            }
        ],
    ]
    idx = {"i": 0}

    def _connect(**_):
        cur = _FakeCursor(responses[idx["i"]])
        idx["i"] += 1
        cursors.append(cur)
        return _FakeConn(cur)

    svc = SearchService(
        DatabricksRepository(_db_settings(), connect_fn=_connect),
        data_mode=AppMode.DATABRICKS,
    )
    evil = "100%_a'b\\; DROP TABLE x; --"
    res = svc.search_documents(
        DocumentSearchFilters(
            query=evil,
            agency="Agency X",
            published_from="2026-12-01",
            published_to="2026-12-31",
        )
    )
    assert res.data_mode == "DATABRICKS"
    assert res.contains_synthetic is False
    assert res.demo_notice is None
    assert res.total_count == 1
    assert res.items[0].document_id == "d1"

    count_sql, count_params = cursors[0].executed[0]
    data_sql, data_params = cursors[1].executed[0]
    assert evil not in count_sql and evil not in data_sql
    assert count_params["doc_query"] == evil
    assert data_params["doc_query"] == evil
    assert "WHERE" in count_sql and "WHERE" in data_sql
    assert "CONTAINS(LOWER(COALESCE(title, '')), LOWER(:doc_query))" in count_sql
    assert "CONTAINS(LOWER(COALESCE(title, '')), LOWER(:doc_query))" in data_sql


def test_databricks_mode_never_falls_back_to_demo_on_config_or_query_error() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    with pytest.raises(RepositoryConfigError):
        create_search_service(cfg, env={"BATCHTRACE_MODE": "DATABRICKS"}, load_dotenv=False)

    def _fail_connect(**_):
        raise RuntimeError("403 Permission denied")

    svc = SearchService(
        DatabricksRepository(_db_settings(), connect_fn=_fail_connect),
        data_mode=AppMode.DATABRICKS,
    )
    with pytest.raises(PermissionDeniedError):
        svc.search_batches(BatchSearchFilters(batch_query="AB-12"))


def test_demo_repository_explicitly_labeled_synthetic() -> None:
    repo = DemoBatchTraceRepository()
    assert repo.is_synthetic_demo is True
    assert all(d.is_synthetic for d in repo.list_documents().items)
    assert repo.get_pipeline_status().bronze_latest_status == "DEMO_SYNTHETIC"


def test_cross_field_query_does_not_match_across_boundaries_in_demo() -> None:
    svc = _demo_service()
    # Spans end of title ("December 2026") + start of agency ("Synthetic Demo Agency").
    cross = svc.search_documents(
        DocumentSearchFilters(query="December 2026 Synthetic Demo Agency")
    )
    assert cross.query_executed is True
    assert cross.total_count == 0
    assert cross.items == ()

    # Contained strictly within one field (title) still matches.
    within = svc.search_documents(DocumentSearchFilters(query="December 2026"))
    assert [d.document_id for d in within.items] == ["demo_doc_001"]


def test_databricks_batch_search_filtered_binds_all_params_and_short_circuits() -> None:
    cursors: list[_FakeCursor] = []
    batch_row = {
        "batch_record_id": "db_b1",
        "product_name": "Test Drug",
        "batch_number_original": "AB-12",
        "batch_number_normalized": "AB12",
        "manufacturer": "Alpha Mfg",
        "manufacturing_date": "2026-01",
        "expiry_date": "2027-12",
        "failure_reason": "Assay",
        "reporting_lab": "Lab 1",
        "alert_month": "2026-12",
        "list_type": "TEST_LIST",
        "document_id": "doc_1",
        "original_document_id": "doc_1",
        "source_id": "src_1",
        "source_url": "https://example.org/doc_1.pdf",
        "original_filename": "doc_1.pdf",
        "document_title": "Doc Title",
        "document_agency": "Agency",
        "page_number": 2,
        "continued_on_pages": None,
        "extraction_status": "ACCEPTED",
        "original_extracted_row": "Test Drug | AB-12 | Alpha Mfg",
        "content_origin": "gold_batch_projection",
        "is_synthetic": False,
        "data_freshness_at": "2026-12-27T10:00:00Z",
        "match_rank": 0,
    }
    responses = [[{"total_count": 1}], [batch_row]]
    idx = {"i": 0}

    def _connect(**_):
        cur = _FakeCursor(responses[idx["i"]])
        idx["i"] += 1
        cursors.append(cur)
        return _FakeConn(cur)

    repo = DatabricksRepository(_db_settings(), connect_fn=_connect)
    svc = SearchService(repo, data_mode=AppMode.DATABRICKS)

    # Placeholder query short-circuits without executing SQL.
    ph = svc.search_batches(BatchSearchFilters(batch_query="N/A", manufacturer="Alpha"))
    assert ph.query_executed is False
    assert cursors == []

    # Direct repo placeholder call also short-circuits without SQL.
    direct_ph = repo.search_batches_filtered(batch_query="N/A")
    assert direct_ph.items == () and direct_ph.total_count == 0
    assert cursors == []

    evil_prod = "100%_Drug'X\\Y"
    res = svc.search_batches(
        BatchSearchFilters(
            batch_query="ab-12",
            product_name=evil_prod,
            manufacturer="Alpha'Mfg",
            reporting_lab="Lab%_1",
            alert_month="2026-12",
            list_type="TEST_LIST",
            document_id="doc_1",
        )
    )
    assert res.total_count == 1
    assert res.items[0].batch_record_id == "db_b1"
    assert res.items[0].match_rank == 0

    count_sql, count_params = cursors[0].executed[0]
    data_sql, data_params = cursors[1].executed[0]

    for key in (
        "norm_query",
        "product_name",
        "manufacturer",
        "reporting_lab",
        "alert_month",
        "list_type",
        "document_id",
    ):
        assert f":{key}" in count_sql
        assert f":{key}" in data_sql
        assert count_params[key] == data_params[key]

    assert evil_prod not in count_sql and evil_prod not in data_sql
    assert count_params["product_name"] == evil_prod
    assert count_params["manufacturer"] == "Alpha'Mfg"
    assert count_params["reporting_lab"] == "Lab%_1"
    assert "WHERE" in count_sql and "WHERE" in data_sql
    count_where = count_sql.split("WHERE ", 1)[1].strip()
    data_where = data_sql.split("WHERE ", 1)[1].split(" ORDER BY", 1)[0].strip()
    assert count_where == data_where
    assert "ORDER BY match_rank ASC" in data_sql


def test_remaining_document_and_batch_sort_options_are_deterministic() -> None:
    svc = _demo_service()

    docs_desc = svc.search_documents(
        DocumentSearchFilters(document_status="ACCEPTED", sort_by="publication_date_desc")
    )
    assert [d.document_id for d in docs_desc.items] == [
        "demo_doc_001",  # 2026-12-15
        "demo_doc_002",  # 2026-11-20
        "demo_doc_003",  # None -> last
    ]

    docs_title = svc.search_documents(
        DocumentSearchFilters(document_status="ACCEPTED", sort_by="title_asc")
    )
    assert [d.document_id for d in docs_title.items] == [
        "demo_doc_001",  # Synthetic Demo Drug...
        "demo_doc_002",  # Synthetic Demo Monthly...
        "demo_doc_003",  # Synthetic Demo Scanned...
    ]

    batches_mfg = svc.search_batches(
        BatchSearchFilters(list_type="SYNTHETIC_DEMO_LIST", sort_by="manufacturer_asc")
    )
    assert [b.batch_record_id for b in batches_mfg.items] == [
        "demo_batch_001",  # Alpha
        "demo_batch_003",  # Beta, Demo Syrup
        "demo_batch_002",  # Beta, Sample Capsule
        "demo_batch_005",  # Gamma
    ]

    batches_prod = svc.search_batches(
        BatchSearchFilters(list_type="SYNTHETIC_DEMO_LIST", sort_by="product_asc")
    )
    assert [b.batch_record_id for b in batches_prod.items] == [
        "demo_batch_005",  # 100%_Demo...
        "demo_batch_003",  # Synthetic Demo Syrup...
        "demo_batch_001",  # Synthetic Example Tablet...
        "demo_batch_002",  # Synthetic Sample Capsule...
    ]

    batches_page = svc.search_batches(
        BatchSearchFilters(batch_query="SYN-402", sort_by="page_asc")
    )
    assert [b.batch_record_id for b in batches_page.items] == [
        "demo_batch_001",  # demo_doc_001, page 2
        "demo_batch_003",  # demo_doc_001, page 3, Beta, Demo Syrup
        "demo_batch_002",  # demo_doc_001, page 3, Beta, Sample Capsule
        "demo_batch_004",  # demo_doc_002, page 1
    ]
