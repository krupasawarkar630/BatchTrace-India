"""Unit tests for BatchTrace India AnalyticsService (Prompt 15)."""

from __future__ import annotations

import pytest

from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import (
    AgencySummaryRow,
    AnalyticsSnapshot,
    CategorySummaryRow,
    PipelineStatusRecord,
    SourceSummaryRow,
)
from backend.repositories.demo import DEMO_DATA_NOTICE
from backend.repositories.exceptions import RepositoryConfigError
from backend.services.analytics import AnalyticsService, create_analytics_service


class _StubAnalyticsRepo:
    def __init__(
        self,
        *,
        snapshot: AnalyticsSnapshot,
        doc_status_rows: list[dict],
        batch_status_rows: list[dict],
        pipeline: PipelineStatusRecord,
    ) -> None:
        self._snapshot = snapshot
        self._doc_status_rows = doc_status_rows
        self._batch_status_rows = batch_status_rows
        self._pipeline = pipeline

    def get_analytics(self) -> AnalyticsSnapshot:
        return self._snapshot

    def get_extraction_status_distributions(self) -> tuple[list[dict], list[dict]]:
        return self._doc_status_rows, self._batch_status_rows

    def get_pipeline_status(self) -> PipelineStatusRecord:
        return self._pipeline


def _empty_pipeline(**overrides) -> PipelineStatusRecord:
    base = dict(
        bronze_latest_run_id=None,
        bronze_latest_ingested_at=None,
        bronze_latest_status="UNKNOWN",
        bronze_discovered=None,
        bronze_accepted=None,
        bronze_duplicates=None,
        bronze_rejected=None,
        silver_latest_run_id=None,
        silver_latest_processed_at=None,
        silver_latest_status="UNKNOWN",
        silver_total=None,
        silver_valid=None,
        silver_invalid=None,
        silver_duplicates=None,
        silver_missing_source_url=None,
        silver_missing_date=None,
        silver_missing_date_valid_docs=None,
        silver_extraction_failures=None,
        silver_document_extraction_failures=None,
        silver_page_extraction_failures=None,
        silver_batch_extraction_failures=None,
        silver_quarantine_count=0,
        silver_latest_run_quarantine_count=None,
        silver_submitted_documents=None,
        silver_inserted_documents=None,
        silver_submitted_batches=None,
        silver_inserted_batches=None,
        data_freshness_at=None,
    )
    base.update(overrides)
    return PipelineStatusRecord(**base)


def test_demo_analytics_reconciles_all_distributions_and_labels_synthetic() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    service = create_analytics_service(cfg, load_dotenv=False)
    report = service.get_analytics_report()

    assert report.data_mode == "DEMO"
    assert report.contains_synthetic is True
    assert report.demo_notice == DEMO_DATA_NOTICE
    assert "indexed" in report.indexed_scope_notice.lower()
    assert report.total_documents == 3
    assert report.total_batches == 5

    # Agency aggregation sums across time periods and reconciles to total_documents.
    by_agency = {item.label: item for item in report.documents_by_agency}
    assert by_agency["Synthetic Demo Agency"].count == 2
    assert by_agency["Synthetic Demo Agency"].denominator == 3
    assert by_agency["Synthetic Demo Agency"].percentage == 66.67
    assert by_agency["Synthetic State Unit"].count == 1
    assert by_agency["Synthetic State Unit"].percentage == 33.33
    assert sum(item.count for item in report.documents_by_agency) == report.total_documents

    # Category aggregation reconciles to total_documents.
    by_category = {item.label: item for item in report.documents_by_category}
    assert set(by_category) == {"Drug Quality Alert", "Monthly Summary", "Circular"}
    assert sum(item.count for item in report.documents_by_category) == report.total_documents

    # Publication month/year excludes UNKNOWN dates explicitly.
    by_month = {item.time_period: item for item in report.documents_by_month}
    assert set(by_month) == {"2026-11", "2026-12"}
    assert "UNKNOWN" not in by_month
    assert report.dated_document_count == 2
    assert report.excluded_missing_date_count == 1
    assert report.dated_document_count + report.excluded_missing_date_count == report.total_documents
    assert by_month["2026-11"].denominator == 2
    assert by_month["2026-11"].percentage == 50.0
    assert by_month["2026-12"].percentage == 50.0

    # Source coverage preserves synthetic rows.
    source_ids = [s.source_id for s in report.source_coverage]
    assert source_ids == ["demo_synthetic_alerts", "demo_synthetic_circulars"]
    assert all(s.is_synthetic for s in report.source_coverage)

    # Extraction status distributions reconcile independently.
    doc_statuses = {item.label: item.count for item in report.document_extraction_status}
    assert doc_statuses == {"EXTRACTED": 1, "OCR_PENDING": 1, "PARTIAL": 1}
    assert sum(item.count for item in report.document_extraction_status) == 3

    batch_statuses = {item.label: item.count for item in report.batch_extraction_status}
    assert batch_statuses == {"ACCEPTED": 5}
    assert sum(item.count for item in report.batch_extraction_status) == 5

    # Data quality summary matches DemoBatchTraceRepository pipeline_status.
    dq = report.data_quality
    assert dq.availability == "AVAILABLE"
    assert dq.missing_publication_date_count == 1
    assert dq.missing_date_percentage == 33.33
    assert dq.extraction_failure_count == 0
    assert dq.extraction_failure_percentage == 0.0
    assert dq.latest_silver_total == 14
    assert dq.latest_silver_valid == 14
    assert dq.latest_silver_missing_source_url == 0
    assert dq.latest_silver_batch_extraction_failures == 0
    assert dq.silver_quarantine_count == 0
    assert dq.contains_synthetic is True


def test_real_and_synthetic_denominators_never_blend() -> None:
    repo = _StubAnalyticsRepo(
        snapshot=AnalyticsSnapshot(
            agency_summary=(
                AgencySummaryRow("CDSCO", "2026-12", False, 3, 6, 4, 0, "aggregated_analytics", "2026-12-20T10:00:00Z"),
                AgencySummaryRow("State Unit", "2026-12", False, 1, 2, 1, 0, "aggregated_analytics", "2026-12-20T11:00:00Z"),
                AgencySummaryRow("Synthetic Agency", "2026-12", True, 2, 2, 2, 0, "aggregated_analytics", "2026-12-21T09:00:00Z"),
            ),
            category_summary=(
                CategorySummaryRow("Alert", "2026-12", False, 4, 8, 5, 0, "aggregated_analytics", "2026-12-20T11:00:00Z"),
                CategorySummaryRow("Demo Alert", "2026-12", True, 2, 2, 2, 0, "aggregated_analytics", "2026-12-21T09:00:00Z"),
            ),
            source_summary=(
                SourceSummaryRow("real_src", False, 4, 8, 5, 0, 1, "2026-12-20T11:00:00Z", "2026-12-15", "VERIFIED", "aggregated_analytics", "2026-12-20T11:00:00Z"),
                SourceSummaryRow("demo_src", True, 2, 2, 2, 0, 0, "2026-12-21T09:00:00Z", "2026-12-18", "SYNTHETIC_DEMO", "aggregated_analytics", "2026-12-21T09:00:00Z"),
            ),
        ),
        doc_status_rows=[
            {"status": "EXTRACTED", "is_synthetic": False, "record_count": 3},
            {"status": "FAILED", "is_synthetic": False, "record_count": 1},
            {"status": "EXTRACTED", "is_synthetic": True, "record_count": 2},
        ],
        batch_status_rows=[
            {"status": "ACCEPTED", "is_synthetic": False, "record_count": 4},
            {"status": "QUARANTINED", "is_synthetic": False, "record_count": 1},
            {"status": "ACCEPTED", "is_synthetic": True, "record_count": 2},
        ],
        pipeline=_empty_pipeline(
            silver_total=10,
            silver_valid=8,
            silver_invalid=2,
            silver_duplicates=0,
            silver_missing_source_url=1,
            silver_batch_extraction_failures=1,
            silver_quarantine_count=2,
            silver_latest_run_quarantine_count=1,
            data_freshness_at="2026-12-21T09:00:00Z",
        ),
    )

    service = AnalyticsService(repo, data_mode=AppMode.DATABRICKS)
    report = service.get_analytics_report()

    # Real agency denominator is 4 (NOT 6); synthetic denominator is 2 (NOT 6).
    agency_map = {(m.label, m.is_synthetic): m for m in report.documents_by_agency}
    assert agency_map[("CDSCO", False)].denominator == 4
    assert agency_map[("CDSCO", False)].percentage == 75.0
    assert agency_map[("State Unit", False)].denominator == 4
    assert agency_map[("State Unit", False)].percentage == 25.0
    assert agency_map[("Synthetic Agency", True)].denominator == 2
    assert agency_map[("Synthetic Agency", True)].percentage == 100.0

    # Document & batch extraction statuses also keep denominators separate.
    doc_map = {(m.label, m.is_synthetic): m for m in report.document_extraction_status}
    assert doc_map[("EXTRACTED", False)].denominator == 4
    assert doc_map[("EXTRACTED", False)].percentage == 75.0
    assert doc_map[("FAILED", False)].percentage == 25.0
    assert doc_map[("EXTRACTED", True)].denominator == 2
    assert doc_map[("EXTRACTED", True)].percentage == 100.0

    batch_map = {(m.label, m.is_synthetic): m for m in report.batch_extraction_status}
    assert batch_map[("ACCEPTED", False)].denominator == 5
    assert batch_map[("ACCEPTED", False)].percentage == 80.0
    assert batch_map[("QUARANTINED", False)].percentage == 20.0
    assert batch_map[("ACCEPTED", True)].denominator == 2
    assert batch_map[("ACCEPTED", True)].percentage == 100.0

    assert report.contains_synthetic is True
    assert report.demo_notice == DEMO_DATA_NOTICE
    assert report.data_quality.latest_silver_missing_source_url == 1
    assert report.data_quality.latest_silver_batch_extraction_failures == 1


def test_empty_analytics_returns_none_percentages_and_empty_availability() -> None:
    repo = _StubAnalyticsRepo(
        snapshot=AnalyticsSnapshot((), (), ()),
        doc_status_rows=[],
        batch_status_rows=[],
        pipeline=_empty_pipeline(),
    )
    service = AnalyticsService(repo, data_mode=AppMode.DATABRICKS)
    report = service.get_analytics_report()

    assert report.total_documents == 0
    assert report.total_batches == 0
    assert report.dated_document_count == 0
    assert report.excluded_missing_date_count == 0
    assert report.contains_synthetic is False
    assert report.demo_notice is None
    assert report.data_freshness_at is None
    assert report.data_quality.availability == "EMPTY"
    assert report.data_quality.missing_date_percentage is None
    assert report.data_quality.extraction_failure_percentage is None


def test_freshness_uses_chronological_utc_ordering_not_lexicographical() -> None:
    repo = _StubAnalyticsRepo(
        snapshot=AnalyticsSnapshot(
            agency_summary=(
                AgencySummaryRow("CDSCO", "2026-12", False, 1, 1, 0, 0, "aggregated_analytics", "2026-12-27T08:00:00+05:30"),
                AgencySummaryRow("CDSCO", "2026-11", False, 1, 1, 0, 0, "aggregated_analytics", "2026-12-27T05:00:00Z"),
            ),
            category_summary=(),
            source_summary=(),
        ),
        doc_status_rows=[],
        batch_status_rows=[],
        pipeline=_empty_pipeline(data_freshness_at="not-a-timestamp"),
    )
    report = AnalyticsService(repo, data_mode=AppMode.DATABRICKS).get_analytics_report()
    # 08:00+05:30 == 02:30Z, so 05:00Z is chronologically later even though '08' > '05'.
    assert report.data_freshness_at == "2026-12-27T05:00:00Z"


def test_databricks_mode_never_falls_back_to_demo() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    with pytest.raises(RepositoryConfigError):
        create_analytics_service(cfg, env={"BATCHTRACE_MODE": "DATABRICKS"}, load_dotenv=False)


def test_demo_mode_never_contacts_databricks() -> None:
    def _forbidden_connect(**_kwargs):
        raise AssertionError("DEMO mode must never call connect_fn.")

    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    service = create_analytics_service(
        cfg,
        env={"BATCHTRACE_MODE": "DEMO"},
        load_dotenv=False,
        connect_fn=_forbidden_connect,
    )
    report = service.get_analytics_report()
    assert report.data_mode == "DEMO"
    assert report.contains_synthetic is True
