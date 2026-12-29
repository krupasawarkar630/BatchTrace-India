"""Unit tests for BatchTrace India PipelineHealthService (Prompt 15)."""

from __future__ import annotations

import pytest

from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import (
    AnalyticsSnapshot,
    PipelineStatusRecord,
    SourceSummaryRow,
)
from backend.repositories.databricks import DatabricksConnectionSettings, DatabricksRepository
from backend.repositories.demo import DEMO_DATA_NOTICE
from backend.repositories.exceptions import (
    PermissionDeniedError,
    QueryTimeoutError,
    RepositoryConfigError,
    TableNotFoundError,
    WarehouseUnavailableError,
)
from backend.services.pipeline_health import (
    GOLD_VIEWS,
    UNAVAILABLE_TELEMETRY_FIELDS,
    PipelineHealthService,
    create_pipeline_health_service,
)


def _pipeline(**overrides) -> PipelineStatusRecord:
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


class _StubHealthRepo:
    def __init__(
        self,
        *,
        connectivity: bool | Exception = True,
        pipeline: PipelineStatusRecord | Exception | None = None,
        analytics: AnalyticsSnapshot | Exception | None = None,
        table_statuses: dict[str, str | Exception] | None = None,
    ) -> None:
        self._connectivity = connectivity
        self._pipeline = pipeline if pipeline is not None else _pipeline()
        self._analytics = analytics if analytics is not None else AnalyticsSnapshot((), (), ())
        self._table_statuses = table_statuses or {v: "POPULATED" for v in GOLD_VIEWS}

    def check_warehouse_connectivity(self) -> bool:
        if isinstance(self._connectivity, Exception):
            raise self._connectivity
        return self._connectivity

    def get_pipeline_status(self) -> PipelineStatusRecord:
        if isinstance(self._pipeline, Exception):
            raise self._pipeline
        return self._pipeline

    def get_analytics(self) -> AnalyticsSnapshot:
        if isinstance(self._analytics, Exception):
            raise self._analytics
        return self._analytics

    def check_gold_table_availability(self, view_name: str) -> str:
        val = self._table_statuses.get(view_name, "MISSING")
        if isinstance(val, Exception):
            raise val
        return val


def test_demo_health_separates_dimensions_and_marks_unavailable_fields() -> None:
    service = create_pipeline_health_service(
        AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO), load_dotenv=False
    )
    report = service.get_health_report()

    assert report.data_mode == "DEMO"
    assert report.is_synthetic is True
    assert report.demo_notice == DEMO_DATA_NOTICE
    assert report.application_health.status == "HEALTHY"
    assert report.warehouse_connectivity.status == "DEMO_ONLY"
    assert report.data_freshness.status == "AVAILABLE_SYNTHETIC"
    assert report.run_started_at is None
    assert report.unavailable_fields == UNAVAILABLE_TELEMETRY_FIELDS
    assert "run_started_at" in report.unavailable_fields
    assert "uptime_percentage" in report.unavailable_fields
    assert "success_rate_percentage" in report.unavailable_fields
    assert report.latest_successful_update == "2026-12-27T09:00:00Z"
    assert report.input_count == 14
    assert report.accepted_count == 14
    assert all(t.status == "POPULATED" for t in report.gold_tables)
    assert len(report.gold_tables) == len(GOLD_VIEWS)


def test_connected_warehouse_does_not_imply_fresh_data_or_healthy_empty_tables() -> None:
    repo = _StubHealthRepo(
        connectivity=True,
        pipeline=_pipeline(
            silver_latest_status="UNKNOWN",
            data_freshness_at=None,
        ),
        analytics=AnalyticsSnapshot((), (), ()),
        table_statuses={v: "EMPTY" for v in GOLD_VIEWS},
    )
    report = PipelineHealthService(repo, data_mode=AppMode.DATABRICKS).get_health_report()

    assert report.application_health.status == "HEALTHY"
    assert report.warehouse_connectivity.status == "CONNECTED"
    assert report.data_freshness.status == "UNKNOWN"
    assert report.latest_successful_update is None
    assert report.latest_run_id is None
    assert report.run_started_at is None
    assert all(t.status == "EMPTY" for t in report.gold_tables)
    assert all("not proof of healthy pipeline" in (t.detail or "") for t in report.gold_tables)


def test_missing_monitoring_tables_and_failed_latest_run_reported_honestly() -> None:
    repo = _StubHealthRepo(
        connectivity=True,
        pipeline=_pipeline(
            silver_latest_run_id="silver_run_009",
            silver_latest_processed_at="2026-12-26T12:00:00Z",
            silver_latest_status="FAILED",
            silver_total=10,
            silver_valid=4,
            silver_invalid=6,
            silver_duplicates=0,
            data_freshness_at="2026-12-26T12:00:00Z",
        ),
        analytics=AnalyticsSnapshot(
            (),
            (),
            (
                SourceSummaryRow(
                    "src_bad_ts",
                    False,
                    1,
                    1,
                    0,
                    0,
                    0,
                    "not-a-valid-ts",
                    None,
                    "VERIFIED",
                    "aggregated_analytics",
                    None,
                ),
            ),
        ),
        table_statuses={v: "MISSING" for v in GOLD_VIEWS},
    )
    report = PipelineHealthService(repo, data_mode=AppMode.DATABRICKS).get_health_report()

    assert report.run_status == "FAILED"
    assert report.latest_successful_update is None
    assert report.run_completed_at == "2026-12-26T12:00:00Z"
    assert report.source_freshness[0].status == "UNKNOWN"
    assert all(t.status == "MISSING" for t in report.gold_tables)
    checks_by_name = {c.check_name: c for c in report.checks}
    assert checks_by_name["gold_table:document_search"].succeeded is False
    assert checks_by_name["gold_table:document_search"].status == "MISSING"


def test_partial_query_failures_do_not_hide_results_or_mark_failed_checks_healthy() -> None:
    repo = _StubHealthRepo(
        connectivity=WarehouseUnavailableError("Warehouse stopped."),
        pipeline=QueryTimeoutError("pipeline_health timed out."),
        analytics=AnalyticsSnapshot(
            (),
            (),
            (
                SourceSummaryRow(
                    "src_ok",
                    False,
                    2,
                    4,
                    1,
                    0,
                    0,
                    "2026-12-25T08:00:00Z",
                    "2026-12-20",
                    "VERIFIED",
                    "aggregated_analytics",
                    "2026-12-25T08:00:00Z",
                ),
            ),
        ),
        table_statuses={
            "document_search": "POPULATED",
            "batch_search": PermissionDeniedError("Denied."),
            "agency_summary": "EMPTY",
            "category_summary": "MISSING",
            "pipeline_health": "ERROR",
            "source_summary": "POPULATED",
        },
    )
    report = PipelineHealthService(repo, data_mode=AppMode.DATABRICKS).get_health_report()

    # App health remains independent of warehouse failure.
    assert report.application_health.status == "HEALTHY"
    assert report.warehouse_connectivity.status == "UNAVAILABLE"
    assert report.data_freshness.status == "UNKNOWN"
    assert len(report.source_freshness) == 1
    assert report.source_freshness[0].status == "AVAILABLE"

    checks_by_name = {c.check_name: c for c in report.checks}
    assert checks_by_name["warehouse_connectivity"].succeeded is False
    assert checks_by_name["pipeline_status"].succeeded is False
    assert checks_by_name["pipeline_status"].status == "UNAVAILABLE"
    assert checks_by_name["source_freshness"].succeeded is True
    assert checks_by_name["gold_table:batch_search"].succeeded is False
    assert checks_by_name["gold_table:batch_search"].status == "ERROR"
    assert checks_by_name["gold_table:document_search"].succeeded is True


def test_invalid_freshness_timestamp_stays_unknown() -> None:
    repo = _StubHealthRepo(
        connectivity=True,
        pipeline=_pipeline(data_freshness_at="garbage-timestamp"),
    )
    report = PipelineHealthService(repo, data_mode=AppMode.DATABRICKS).get_health_report()
    assert report.warehouse_connectivity.status == "CONNECTED"
    assert report.data_freshness.status == "UNKNOWN"


def test_databricks_check_gold_table_availability_allowlist_and_missing_handling() -> None:
    settings = DatabricksConnectionSettings(
        host="example.cloud.databricks.com",
        http_path="/sql/1.0/warehouses/abc123",
        catalog="batchtrace_dev",
        schema_silver="silver",
        schema_gold="gold",
        auth_type="oauth-u2m",
    )
    repo = DatabricksRepository(settings, load_dotenv=False)

    with pytest.raises(RepositoryConfigError):
        repo.check_gold_table_availability("document_search; DROP TABLE x")

    # Stub _fetch_all to confirm MISSING vs EMPTY vs POPULATED.
    def _raise_missing(*_args, **_kwargs):
        raise TableNotFoundError("not found")

    repo._fetch_all = _raise_missing  # type: ignore[method-assign]
    assert repo.check_gold_table_availability("document_search") == "MISSING"

    repo._fetch_all = lambda *_args, **_kwargs: []  # type: ignore[method-assign]
    assert repo.check_gold_table_availability("document_search") == "EMPTY"

    repo._fetch_all = lambda *_args, **_kwargs: [{"present": 1}]  # type: ignore[method-assign]
    assert repo.check_gold_table_availability("document_search") == "POPULATED"

    repo._fetch_all = lambda *_args, **_kwargs: [{"ok": 1}]  # type: ignore[method-assign]
    assert repo.check_warehouse_connectivity() is True


def test_databricks_mode_never_falls_back_to_demo() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    with pytest.raises(RepositoryConfigError):
        create_pipeline_health_service(cfg, env={"BATCHTRACE_MODE": "DATABRICKS"}, load_dotenv=False)


def test_overview_health_summary_ttl_cache_reduces_probes_and_refreshes_on_expiry() -> None:
    class _CountingRepo(_StubHealthRepo):
        def __init__(self) -> None:
            super().__init__(connectivity=True, pipeline=_pipeline(data_freshness_at="2026-12-28T10:00:00Z"))
            self.connectivity_calls = 0
            self.table_calls = 0

        def check_warehouse_connectivity(self) -> bool:
            self.connectivity_calls += 1
            return super().check_warehouse_connectivity()

        def check_gold_table_availability(self, view_name: str) -> str:
            self.table_calls += 1
            return super().check_gold_table_availability(view_name)

    clock = [1000.0]
    repo = _CountingRepo()
    svc = PipelineHealthService(repo, data_mode=AppMode.DATABRICKS, now_fn=lambda: clock[0])

    # First Overview call probes live.
    first = svc.get_overview_health_summary(ttl_seconds=120.0)
    assert first.is_cached_summary is False
    assert first.last_checked_at is not None
    assert repo.connectivity_calls == 1
    assert repo.table_calls == len(GOLD_VIEWS)

    # Second Overview call within TTL uses cached summary with zero extra probes.
    clock[0] = 1060.0
    second = svc.get_overview_health_summary(ttl_seconds=120.0)
    assert second.is_cached_summary is True
    assert second.last_checked_at == first.last_checked_at
    assert repo.connectivity_calls == 1
    assert repo.table_calls == len(GOLD_VIEWS)

    # Pipeline Monitor still runs live uncached probes via get_health_report().
    live = svc.get_health_report()
    assert live.is_cached_summary is False
    assert repo.connectivity_calls == 2
    assert repo.table_calls == 2 * len(GOLD_VIEWS)

    # Advancing past TTL refreshes Overview health summary.
    clock[0] = 1200.0
    refreshed = svc.get_overview_health_summary(ttl_seconds=120.0)
    assert refreshed.is_cached_summary is False
    assert repo.connectivity_calls == 3
    assert repo.table_calls == 3 * len(GOLD_VIEWS)
