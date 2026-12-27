"""Unit tests for Prompt 14 Evidence and Export services.

Uses synthetic DEMO fixtures and mocked Databricks connectors ONLY — never
connects to Databricks or claims live verification.
"""

from __future__ import annotations

import csv
import io

import pytest

from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import BatchSearchItem, DocumentSummary
from backend.repositories.databricks import DatabricksConnectionSettings, DatabricksRepository
from backend.repositories.demo import DEMO_DATA_NOTICE
from backend.repositories.exceptions import PermissionDeniedError, RepositoryConfigError
from backend.repositories.mock import MockBatchTraceRepository
from backend.services.evidence import (
    EXTRACTED_TEXT_DISCLAIMER,
    EvidenceService,
    SourceLinkStatus,
    create_evidence_service,
    validate_source_url,
)
from backend.services.export import (
    BATCH_EXPORT_COLUMNS,
    DOCUMENT_EXPORT_COLUMNS,
    ExportService,
    HARD_MAX_EXPORT_ROWS,
    create_export_service,
    sanitize_csv_cell,
)
from backend.services.search import BatchSearchFilters, DocumentSearchFilters, SearchService


def _demo_evidence() -> EvidenceService:
    return create_evidence_service(AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO))


def _demo_export() -> ExportService:
    return create_export_service(AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO))


def _db_settings() -> DatabricksConnectionSettings:
    return DatabricksConnectionSettings(
        host="ws.invalid",
        http_path="/sql/1.0/warehouses/wh",
        catalog="test_cat",
        schema_silver="test_sil",
        schema_gold="test_gld",
    )


def test_source_url_validation_rejects_unsafe_and_distinguishes_missing_vs_invalid() -> None:
    missing = validate_source_url(None)
    assert missing.status is SourceLinkStatus.MISSING and missing.url is None

    blank = validate_source_url("   ")
    assert blank.status is SourceLinkStatus.MISSING and blank.url is None

    for unsafe in (
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "ftp://example.org/a.pdf",
        "https://example.org/has space.pdf",
        "https://user:pass@example.org/doc.pdf",
    ):
        res = validate_source_url(unsafe, agency="Agency")
        assert res.status is SourceLinkStatus.INVALID, unsafe
        assert res.url is None
        assert res.is_official_source_confirmed is False

    for unconfirmed_valid in (
        "http://example.invalid/demo.pdf",
        "https://sub.example.invalid/demo.pdf",
        "https://example.invalid/demo/a.pdf",
        "https://unverified-blog.example/doc.pdf",
        "https://example.org/notice.pdf",
    ):
        res = validate_source_url(unconfirmed_valid, agency="CDSCO")
        assert res.status is SourceLinkStatus.VALID, unconfirmed_valid
        assert res.is_official_source_confirmed is False

    # Only an exact verified host match confirms official source (never example.invalid).
    exact_ok = validate_source_url(
        "https://example.org/notice.pdf",
        agency="Example Regulator",
        verified_official_hosts=frozenset({"example.org"}),
    )
    assert exact_ok.status is SourceLinkStatus.VALID
    assert exact_ok.is_official_source_confirmed is True
    blocked_demo = validate_source_url(
        "https://example.invalid/demo.pdf",
        verified_official_hosts=frozenset({"example.invalid"}),
    )
    assert blocked_demo.is_official_source_confirmed is False


def test_evidence_document_details_and_page_retrieval() -> None:
    svc = _demo_evidence()

    # Valid document with metadata.
    det = svc.get_document_details("demo_doc_001")
    assert det.found is True
    assert det.document is not None and det.document.original_filename == "demo_notice_2026_12.pdf"
    assert det.source_link is not None and det.source_link.status is SourceLinkStatus.VALID
    assert det.is_synthetic is True and det.demo_notice == DEMO_DATA_NOTICE

    # Missing optional metadata stays None.
    det_missing_meta = svc.get_document_details("demo_doc_003")
    assert det_missing_meta.found is True
    assert det_missing_meta.document is not None
    assert det_missing_meta.document.publication_date is None
    assert det_missing_meta.document.source_document_id is None

    # Unknown document.
    unknown = svc.get_document_details("does_not_exist")
    assert unknown.found is False and unknown.document is None

    # Existing exact page evidence.
    p2 = svc.get_page_evidence("demo_doc_001", 2)
    assert p2.available is True
    assert p2.page_number == 2
    assert p2.page is not None and "SYN-402" in p2.page.extracted_text
    assert p2.is_source_quotation is False
    assert p2.extracted_text_disclaimer == EXTRACTED_TEXT_DISCLAIMER
    assert p2.is_synthetic is True

    # Unavailable page returns explicit unavailable result (never substitutes another page).
    p99 = svc.get_page_evidence("demo_doc_001", 99)
    assert p99.available is False and p99.page is None and p99.reason is not None

    # Unknown document for page evidence.
    p_unk = svc.get_page_evidence("missing_doc", 1)
    assert p_unk.available is False and p_unk.page is None

    # Invalid page numbers rejected.
    for bad in (0, -1, True):
        with pytest.raises(RepositoryConfigError):
            svc.get_page_evidence("demo_doc_001", bad)  # type: ignore[arg-type]


def test_batch_evidence_uses_unique_id_and_preserves_exact_document_and_page() -> None:
    svc = _demo_evidence()

    # Same batch SYN-402 exists under different documents & manufacturers.
    ev1 = svc.get_batch_evidence("demo_batch_001")
    ev2 = svc.get_batch_evidence("demo_batch_002")
    ev4 = svc.get_batch_evidence("demo_batch_004")

    assert ev1.available is True and ev1.page_available is True
    assert ev1.batch.manufacturer == "Synthetic Alpha Pharma"
    assert ev1.document.document_id == "demo_doc_001"
    assert ev1.page.page_number == 2

    assert ev2.available is True and ev2.page_available is True
    assert ev2.batch.manufacturer == "Synthetic Beta Labs"
    assert ev2.batch.batch_number_original == "syn 402"
    assert ev2.page.page_number == 3

    assert ev4.available is True and ev4.page_available is True
    assert ev4.document.document_id == "demo_doc_002"
    assert ev4.page.page_number == 1

    # Unknown batch record ID.
    missing = svc.get_batch_evidence("no_such_batch")
    assert missing.available is False and missing.batch is None

    # Batch referencing unavailable page keeps batch metadata and sets page_available=False.
    bad_page_repo = MockBatchTraceRepository(
        batches=[
            BatchSearchItem(
                batch_record_id="b_nopage",
                product_name="Drug",
                batch_number_original="X-1",
                batch_number_normalized="X1",
                manufacturer="Mfg",
                manufacturing_date=None,
                expiry_date=None,
                failure_reason=None,
                reporting_lab=None,
                alert_month=None,
                list_type=None,
                document_id="doc_1",
                original_document_id="doc_1",
                source_id="src",
                source_url="javascript:alert(1)",
                original_filename="a.pdf",
                document_title="T",
                document_agency="A",
                page_number=7,
                continued_on_pages=None,
                extraction_status="ACCEPTED",
                original_extracted_row="Drug | X-1",
                content_origin="gold_batch_projection",
                is_synthetic=True,
                data_freshness_at=None,
            )
        ]
    )
    ev_np = EvidenceService(bad_page_repo, data_mode=AppMode.DEMO).get_batch_evidence("b_nopage")
    assert ev_np.available is True
    assert ev_np.page_available is False
    assert ev_np.page is None
    assert ev_np.source_link.status is SourceLinkStatus.INVALID


def test_csv_formula_sanitization_and_quoting() -> None:
    for dangerous in (
        "=CMD|' /C calc'!A0",
        "+SUM(A1:A2)",
        "-1+1",
        "@SUM(1,2)",
        "\t=1+1",
        "\r=1+1",
        "   =1+1",
        "  +2",
        "  -3",
        "  @foo",
        "\ufeff=1+1",
        "\x00=1+1",
        "\x01\x02\x03=1+1",
        "  \t\ufeff@SUM(1,2)",
    ):
        sanitized = sanitize_csv_cell(dangerous)
        assert sanitized.startswith("'"), f"Failed to sanitize: {dangerous!r} -> {sanitized!r}"

    assert sanitize_csv_cell(None) == ""
    assert sanitize_csv_cell(True) == "true"
    assert sanitize_csv_cell("Normal, \"quoted\"\ntext") == "Normal, \"quoted\"\ntext"


def test_export_documents_batches_limits_truncation_and_no_mutation() -> None:
    exp = _demo_export()

    # Empty export (no query/filter).
    empty = exp.export_documents(DocumentSearchFilters())
    assert empty.query_executed is False
    assert empty.exported_count == 0
    assert empty.truncated is False
    assert empty.data_mode == "DEMO"

    # Filtered document export with truncation (limit=2 of 3 matching docs).
    doc_exp = exp.export_documents(
        DocumentSearchFilters(document_status="ACCEPTED"),
        max_rows=2,
    )
    assert doc_exp.exported_count == 2
    assert doc_exp.total_matching_count == 3
    assert doc_exp.truncated is True
    assert "truncated" in doc_exp.status_message.lower()
    assert doc_exp.contains_synthetic is True
    assert doc_exp.demo_notice == DEMO_DATA_NOTICE

    reader = list(csv.reader(io.StringIO(doc_exp.csv_content)))
    assert tuple(reader[0]) == DOCUMENT_EXPORT_COLUMNS
    assert len(reader) == 3  # header + 2 rows

    # Filtered batch export preserving original batch number, manufacturer, page, mode.
    batch_exp = exp.export_batches(
        BatchSearchFilters(batch_query="SYN-402"),
        selected_batch_record_ids=["demo_batch_001", "demo_batch_002"],
    )
    assert batch_exp.exported_count == 2
    assert batch_exp.truncated is False
    b_rows = list(csv.DictReader(io.StringIO(batch_exp.csv_content)))
    assert tuple(b_rows[0].keys()) == BATCH_EXPORT_COLUMNS
    assert {r["batch_record_id"] for r in b_rows} == {"demo_batch_001", "demo_batch_002"}
    assert all(r["data_mode"] == "DEMO" and r["is_synthetic"] == "true" for r in b_rows)
    assert all("example.invalid" in r["source_url"] for r in b_rows)

    # Confirm no secret/token columns exist.
    for col in DOCUMENT_EXPORT_COLUMNS + BATCH_EXPORT_COLUMNS:
        assert "token" not in col and "secret" not in col and "password" not in col

    # Invalid max_rows rejected.
    for bad_max in (0, -1, HARD_MAX_EXPORT_ROWS + 1, True):
        with pytest.raises(RepositoryConfigError):
            exp.export_documents(DocumentSearchFilters(document_status="ACCEPTED"), max_rows=bad_max)  # type: ignore[arg-type]

    # Formula-triggering value sanitized in CSV WITHOUT mutating stored record.
    poison_doc = DocumentSummary(
        document_id="d_formula",
        source_document_id=None,
        source_id="src_f",
        title="  =HYPERLINK(\"https://evil.invalid\"), \"x\"\nline2",
        agency="=1+1",
        category="Alert",
        publication_date="2026-12-01",
        publication_period="2026-12",
        source_url="https://example.org/f.pdf",
        retrieved_at="2026-12-27T10:00:00Z",
        original_filename="f.pdf",
        file_hash="a" * 64,
        file_type="pdf",
        extraction_status="EXTRACTED",
        document_status="ACCEPTED",
        page_count=1,
        batch_record_count=0,
        text_snippet="safe",
        snippet_truncated=False,
        snippet_source_page=1,
        content_origin="gold_search_projection",
        is_synthetic=True,
        data_freshness_at="2026-12-27T10:00:00Z",
    )
    poison_repo = MockBatchTraceRepository(documents=[poison_doc])
    poison_exp = ExportService(SearchService(poison_repo, data_mode=AppMode.DEMO)).export_documents(
        DocumentSearchFilters(source_id="src_f")
    )
    parsed = list(csv.DictReader(io.StringIO(poison_exp.csv_content)))
    assert parsed[0]["title"].startswith("'  =HYPERLINK")
    assert parsed[0]["agency"] == "'=1+1"
    # Stored record remains untouched!
    assert poison_doc.agency == "=1+1"


def test_databricks_mode_errors_propagate_without_demo_fallback() -> None:
    def _fail_connect(**_):
        raise RuntimeError("403 Permission denied")

    repo = DatabricksRepository(_db_settings(), connect_fn=_fail_connect)
    ev_svc = EvidenceService(repo, data_mode=AppMode.DATABRICKS)
    with pytest.raises(PermissionDeniedError):
        ev_svc.get_batch_evidence("db_batch_1")

    exp_svc = ExportService(SearchService(repo, data_mode=AppMode.DATABRICKS))
    with pytest.raises(PermissionDeniedError):
        exp_svc.export_documents(DocumentSearchFilters(query="test"))

    with pytest.raises(RepositoryConfigError):
        create_evidence_service(
            AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS),
            env={"BATCHTRACE_MODE": "DATABRICKS"},
            load_dotenv=False,
        )


def test_selected_id_export_truncation_semantics_for_docs_and_batches() -> None:
    docs = [
        DocumentSummary(
            document_id=f"doc_{i:02d}",
            source_document_id=None,
            source_id="src_bulk",
            title=f"Doc {i}",
            agency="Synthetic Agency",
            category="Alert",
            publication_date="2026-12-01",
            publication_period="2026-12",
            source_url=f"https://example.invalid/doc_{i:02d}.pdf",
            retrieved_at="2026-12-27T10:00:00Z",
            original_filename=f"doc_{i:02d}.pdf",
            file_hash=f"{i:064x}",
            file_type="pdf",
            extraction_status="EXTRACTED",
            document_status="ACCEPTED",
            page_count=1,
            batch_record_count=1,
            text_snippet="s",
            snippet_truncated=False,
            snippet_source_page=1,
            content_origin="gold_search_projection",
            is_synthetic=True,
            data_freshness_at="2026-12-27T10:00:00Z",
        )
        for i in range(50)
    ]
    batches = [
        BatchSearchItem(
            batch_record_id=f"batch_{i:02d}",
            product_name=f"Drug {i}",
            batch_number_original="AB-12",
            batch_number_normalized="AB12",
            manufacturer="Mfg",
            manufacturing_date=None,
            expiry_date=None,
            failure_reason=None,
            reporting_lab=None,
            alert_month="2026-12",
            list_type="SYNTHETIC",
            document_id=f"doc_{i:02d}",
            original_document_id=f"doc_{i:02d}",
            source_id="src_bulk",
            source_url=f"https://example.invalid/doc_{i:02d}.pdf",
            original_filename=f"doc_{i:02d}.pdf",
            document_title=f"Doc {i}",
            document_agency="Synthetic Agency",
            page_number=1,
            continued_on_pages=None,
            extraction_status="ACCEPTED",
            original_extracted_row="Drug | AB-12",
            content_origin="gold_batch_projection",
            is_synthetic=True,
            data_freshness_at="2026-12-27T10:00:00Z",
        )
        for i in range(50)
    ]
    exp = ExportService(
        SearchService(
            MockBatchTraceRepository(documents=docs, batches=batches),
            data_mode=AppMode.DEMO,
        )
    )

    # Exactly 2 matching selected IDs with max_rows=2 out of 50 total -> truncated MUST be False!
    doc_exact = exp.export_documents(
        DocumentSearchFilters(source_id="src_bulk"),
        max_rows=2,
        selected_document_ids=["doc_00", "doc_01"],
    )
    assert doc_exact.total_matching_count == 50
    assert doc_exact.exported_count == 2
    assert doc_exact.truncated is False

    batch_exact = exp.export_batches(
        BatchSearchFilters(batch_query="AB-12"),
        max_rows=2,
        selected_batch_record_ids=["batch_00", "batch_01"],
    )
    assert batch_exact.total_matching_count == 50
    assert batch_exact.exported_count == 2
    assert batch_exact.truncated is False

    # 3 matching selected IDs with max_rows=2 -> truncated MUST be True!
    doc_over = exp.export_documents(
        DocumentSearchFilters(source_id="src_bulk"),
        max_rows=2,
        selected_document_ids=["doc_00", "doc_01", "doc_02"],
    )
    assert doc_over.exported_count == 2
    assert doc_over.truncated is True

    batch_over = exp.export_batches(
        BatchSearchFilters(batch_query="AB-12"),
        max_rows=2,
        selected_batch_record_ids=["batch_00", "batch_01", "batch_02"],
    )
    assert batch_over.exported_count == 2
    assert batch_over.truncated is True
