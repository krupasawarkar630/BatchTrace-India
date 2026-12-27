"""End-to-end integration tests across UI, Services, and Repositories (Prompt 19)."""

from __future__ import annotations

import os
from typing import Any

import pytest

from app.state import ServiceBundle, build_service_bundle
from backend.core.config import AppConfig, AppMode, load_config
from backend.repositories.databricks import (
    DatabricksConnectionSettings,
    DatabricksRepository,
)
from backend.repositories.exceptions import (
    ConnectionTimeoutError,
    MalformedQueryError,
    PermissionDeniedError,
    QueryTimeoutError,
    RepositoryConfigError,
    TableNotFoundError,
    WarehouseUnavailableError,
)
from backend.services.analytics import create_analytics_service
from backend.services.evidence import SourceLinkStatus, create_evidence_service
from backend.services.export import create_export_service
from backend.services.pipeline_health import GOLD_VIEWS, create_pipeline_health_service
from backend.services.search import BatchSearchFilters, DocumentSearchFilters, create_search_service


class _FakeCursor:
    def __init__(self, handler) -> None:
        self._handler = handler
        self._rows = []
        self.description = []

    def execute(self, query: str, params=None) -> None:
        cols, rows = self._handler(query, params or {})
        self.description = [(c,) for c in cols]
        self._rows = rows

    def fetchmany(self, n: int):
        return self._rows[:n]

    def fetchall(self):
        return self._rows

    def close(self) -> None:
        pass


class _FakeConnection:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.closed = False

    def cursor(self):
        return _FakeCursor(self._handler)

    def close(self) -> None:
        self.closed = True


def test_demo_full_workflow_integration_without_credentials() -> None:
    cfg = load_config(env={"BATCHTRACE_MODE": "DEMO"}, load_dotenv=False)
    bundle = build_service_bundle(cfg)
    assert bundle.is_available
    assert bundle.search is not None
    assert bundle.evidence is not None
    assert bundle.export is not None
    assert bundle.analytics is not None
    assert bundle.pipeline_health is not None

    # 1. Document search -> Document detail -> Page evidence -> CSV export.
    doc_res = bundle.search.search_documents(DocumentSearchFilters(query="demo_doc_001"))
    assert doc_res.total_count == 1
    assert doc_res.items[0].is_synthetic is True

    detail = bundle.evidence.get_document_details(doc_res.items[0].document_id)
    assert detail.found is True
    assert detail.source_link is not None
    assert detail.source_link.status is SourceLinkStatus.VALID
    assert detail.source_link.is_official_source_confirmed is False

    page_ev = bundle.evidence.get_page_evidence("demo_doc_001", 2)
    assert page_ev.available is True
    assert page_ev.page is not None
    assert page_ev.page.page_number == 2
    assert "SYN-402" in page_ev.page.extracted_text

    doc_csv = bundle.export.export_documents(DocumentSearchFilters(query="demo_doc_001"))
    assert doc_csv.exported_count == 1
    assert "demo_doc_001" in doc_csv.csv_content

    # 2. Batch search -> Batch evidence -> CSV export.
    batch_res = bundle.search.search_batches(BatchSearchFilters(batch_query="SYN-402"))
    assert batch_res.total_count == 4
    assert len({b.batch_record_id for b in batch_res.items}) == 4

    batch_ev = bundle.evidence.get_batch_evidence("demo_batch_002")
    assert batch_ev.available is True
    assert batch_ev.batch is not None
    assert batch_ev.batch.manufacturer == "Synthetic Beta Labs"
    assert batch_ev.page_available is True
    assert batch_ev.page is not None
    assert batch_ev.page.page_number == 3

    batch_csv = bundle.export.export_batches(BatchSearchFilters(batch_query="SYN-402"))
    assert batch_csv.exported_count == 4
    assert "Synthetic Alpha Pharma" in batch_csv.csv_content
    assert "Synthetic Beta Labs" in batch_csv.csv_content

    # 3. Analytics & Pipeline health.
    analytics = bundle.analytics.get_analytics_report()
    assert analytics.total_documents == 3
    assert analytics.total_batches == 5
    assert analytics.contains_synthetic is True

    health = bundle.pipeline_health.get_health_report()
    assert health.application_health.status == "HEALTHY"
    assert health.warehouse_connectivity.status == "DEMO_ONLY"
    assert health.data_freshness.status == "AVAILABLE_SYNTHETIC"


def test_mode_selection_strict_no_fallback() -> None:
    dbx_cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    bundle = build_service_bundle(dbx_cfg)
    assert not bundle.is_available
    assert bundle.init_error is not None
    for fn in (
        create_search_service,
        create_evidence_service,
        create_export_service,
        create_analytics_service,
        create_pipeline_health_service,
    ):
        with pytest.raises(RepositoryConfigError):
            fn(dbx_cfg, env={"BATCHTRACE_MODE": "DATABRICKS"}, load_dotenv=False)


def test_databricks_repository_parameter_binding_and_end_to_end_mocked_services() -> None:
    recorded_queries: list[tuple[str, dict[str, Any]]] = []
    connections: list[_FakeConnection] = []

    def _handler(query: str, params: dict[str, Any]):
        recorded_queries.append((query, dict(params)))
        if "SELECT 1 AS ok" in query:
            return ["ok"], [(1,)]
        if "SELECT 1 AS present" in query:
            return ["present"], [(1,)]
        if "COUNT(*) AS total_count" in query:
            return ["total_count"], [(1,)]
        if "`gold`.`document_search`" in query and "GROUP BY" not in query:
            return [
                "document_id", "source_document_id", "source_id", "title", "agency", "category",
                "publication_date", "publication_period", "source_url", "retrieved_at",
                "original_filename", "file_hash", "file_type", "extraction_status",
                "document_status", "page_count", "batch_record_count", "text_snippet",
                "snippet_truncated", "snippet_source_page", "content_origin",
                "is_synthetic", "data_freshness_at",
            ], [(
                "cdsco_doc_1", "ALERT-1", "cdsco_drug_alerts", "Alert 1", "CDSCO", "Alert",
                "2026-12-20", "2026-12", "https://cdsco.gov.in/alert1.pdf", "2026-12-21T00:00:00Z",
                "alert1.pdf", "b" * 64, "pdf", "EXTRACTED", "ACCEPTED", 2, 1,
                "Sample snippet", False, 1, "gold_search_projection", False, "2026-12-21T00:00:00Z",
            )]
        if "`silver`.`silver_pages`" in query:
            return [
                "page_id", "document_id", "original_document_id", "page_number",
                "extracted_text", "char_count", "extraction_status", "parser_version",
                "extracted_at", "content_origin", "is_synthetic",
            ], [(
                "cdsco_doc_1_p0001", "cdsco_doc_1", "cdsco_doc_1", 1,
                "Extracted page 1 text.", 22, "EXTRACTED", "pypdf",
                "2026-12-21T00:00:00Z", "machine_extracted_text", False,
            )]
        if "`gold`.`pipeline_health`" in query:
            return ["silver_latest_run_id", "silver_latest_status", "silver_latest_processed_at", "data_freshness_at"], [
                ("run_1", "COMPLETED", "2026-12-21T00:00:00Z", "2026-12-21T00:00:00Z")
            ]
        return [], []

    def _connect(**_kwargs):
        conn = _FakeConnection(_handler)
        connections.append(conn)
        return conn

    env = {
        "BATCHTRACE_MODE": "DATABRICKS",
        "DATABRICKS_HOST": "example.cloud.databricks.com",
        "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/wh123",
        "DATABRICKS_CATALOG": "batchtrace_dev",
        "DATABRICKS_SCHEMA_SILVER": "silver",
        "DATABRICKS_SCHEMA_GOLD": "gold",
        "DATABRICKS_AUTH_TYPE": "pat",
        "DATABRICKS_TOKEN": "dapi_test_placeholder_not_real",
    }
    cfg = load_config(env=env, load_dotenv=False)
    search_svc = create_search_service(cfg, env=env, load_dotenv=False, connect_fn=_connect)
    evidence_svc = create_evidence_service(cfg, env=env, load_dotenv=False, connect_fn=_connect)
    health_svc = create_pipeline_health_service(cfg, env=env, load_dotenv=False, connect_fn=_connect)

    s_res = search_svc.search_documents(DocumentSearchFilters(query="Alert'; DROP TABLE x; --"))
    assert s_res.total_count == 1
    assert s_res.contains_synthetic is False
    # Verify query value stayed bound in parameters, never interpolated into SQL.
    assert any(":doc_query" in q and "DROP TABLE" not in q for q, _ in recorded_queries)
    assert any(p.get("doc_query") == "Alert'; DROP TABLE x; --" for _, p in recorded_queries)

    ev_res = evidence_svc.get_page_evidence("cdsco_doc_1", 1)
    assert ev_res.available is True
    assert ev_res.page is not None
    assert ev_res.page.extracted_text == "Extracted page 1 text."

    h_res = health_svc.get_health_report()
    assert h_res.warehouse_connectivity.status == "CONNECTED"
    assert h_res.data_freshness.status == "AVAILABLE"
    assert len(h_res.gold_tables) == len(GOLD_VIEWS)
    assert all(c.closed for c in connections)


def test_transient_retry_bounded_and_never_retries_auth_or_missing_table() -> None:
    settings = DatabricksConnectionSettings(
        host="example.cloud.databricks.com",
        http_path="/sql/1.0/warehouses/wh123",
        catalog="batchtrace_dev",
        schema_silver="silver",
        schema_gold="gold",
        auth_type="pat",
    )
    env = {"DATABRICKS_TOKEN": "dapi_test_placeholder_not_real"}

    # 1. Transient WarehouseUnavailableError succeeds on 2nd attempt.
    attempts = {"n": 0}
    sleeps: list[float] = []

    def _flaky_connect(**_kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("503 Service Unavailable: warehouse starting")
        return _FakeConnection(lambda _q, _p: (["ok"], [(1,)]))

    repo = DatabricksRepository(
        settings,
        env=env,
        load_dotenv=False,
        connect_fn=_flaky_connect,
        max_read_attempts=2,
        retry_backoff_seconds=0.1,
        sleep_fn=sleeps.append,
    )
    assert repo.check_warehouse_connectivity() is True
    assert attempts["n"] == 2
    assert sleeps == [0.1]

    # 2. Non-transient PermissionDeniedError / TableNotFoundError / MalformedQueryError never retry.
    for msg, expected_exc in (
        ("401 Unauthorized authentication failed", PermissionDeniedError),
        ("TABLE_OR_VIEW_NOT_FOUND: gold.document_search", TableNotFoundError),
        ("SYNTAX_ERROR in SQL statement", MalformedQueryError),
    ):
        calls = {"n": 0}

        def _non_transient(**_kwargs):
            calls["n"] += 1
            raise RuntimeError(msg)

        r = DatabricksRepository(
            settings,
            env=env,
            load_dotenv=False,
            connect_fn=_non_transient,
            max_read_attempts=3,
            retry_backoff_seconds=0.1,
            sleep_fn=sleeps.append,
        )
        with pytest.raises(expected_exc):
            r._fetch_all("SELECT 1 AS ok")
        assert calls["n"] == 1

    # 3. QueryTimeoutError during SQL execution (phase="query") must never retry.
    q_calls = {"n": 0}

    def _query_timeout_handler(_q: str, _p: dict[str, Any]):
        q_calls["n"] += 1
        raise RuntimeError("Query timed out after 60s")

    r_timeout = DatabricksRepository(
        settings,
        env=env,
        load_dotenv=False,
        connect_fn=lambda **_kw: _FakeConnection(_query_timeout_handler),
        max_read_attempts=3,
        retry_backoff_seconds=0.1,
        sleep_fn=sleeps.append,
    )
    with pytest.raises(QueryTimeoutError):
        r_timeout._fetch_all("SELECT 1 AS ok")
    assert q_calls["n"] == 1


@pytest.mark.live_databricks
@pytest.mark.skipif(
    os.environ.get("BATCHTRACE_LIVE_DATABRICKS_TEST") != "1",
    reason="Live Databricks workspace test skipped unless BATCHTRACE_LIVE_DATABRICKS_TEST=1 is explicitly set.",
)
def test_optional_live_databricks_connectivity_when_explicitly_enabled() -> None:
    from backend.repositories.databricks import run_connectivity_diagnostic

    res = run_connectivity_diagnostic(load_dotenv=True)
    assert res.connectivity_status == "VERIFIED"
