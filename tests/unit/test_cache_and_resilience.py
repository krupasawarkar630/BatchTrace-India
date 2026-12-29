"""Unit tests for Databricks retry/backoff, connection reuse, Gold cache fallback, and UI states."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from app.components.widgets import connection_status_html
from backend.repositories.cache import (
    CachedDatabricksRepository,
    CacheStatusSnapshot,
    STATE_CACHED,
    STATE_CONNECTING,
    STATE_LIVE,
    STATE_UNAVAILABLE,
)
from backend.repositories.contracts import (
    AnalyticsSnapshot,
    DocumentSummary,
    PaginatedResult,
    PaginationParams,
    PipelineStatusRecord,
    SourceSummaryRow,
)
from backend.repositories.databricks import (
    DatabricksConnectionSettings,
    DatabricksRepository,
)
from backend.repositories.exceptions import (
    MalformedQueryError,
    PermissionDeniedError,
    RepositoryConfigError,
    WarehouseUnavailableError,
)


def _settings() -> DatabricksConnectionSettings:
    return DatabricksConnectionSettings(
        host="adb-123456.7.azuredatabricks.net",
        http_path="/sql/1.0/warehouses/0128e6a222933bc5",
        catalog="batchtrace_dev",
        schema_silver="silver",
        schema_gold="gold",
        auth_type="oauth-m2m",
        connect_timeout_seconds=30.0,
        query_timeout_seconds=60.0,
    )


def _doc_row(doc_id: str = "doc-1") -> dict[str, Any]:
    return {
        "document_id": doc_id,
        "source_document_id": f"src-{doc_id}",
        "source_id": "SYNTH_REGULATOR",
        "title": "Synthetic Alert",
        "agency": "Synthetic Agency",
        "category": "NSQ Alert",
        "publication_date": "2026-12-01",
        "publication_period": "2026-12",
        "source_url": "https://example.invalid/alert.pdf",
        "retrieved_at": "2026-12-02T10:00:00Z",
        "original_filename": "alert.pdf",
        "file_hash": "a" * 64,
        "file_type": "pdf",
        "extraction_status": "EXTRACTED",
        "document_status": "ACTIVE",
        "page_count": 2,
        "batch_record_count": 1,
        "text_snippet": "Sample snippet",
        "snippet_truncated": False,
        "snippet_source_page": 1,
        "content_origin": "gold_document_projection",
        "is_synthetic": True,
        "data_freshness_at": "2026-12-02T10:05:00Z",
    }


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.description = [(k,) for k in rows[0].keys()] if rows else [("ok",)]
        self.closed = False

    def execute(self, query: str, params: Any = None) -> None:
        self._last = (query, params)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [tuple(r.values()) for r in self._rows]

    def fetchmany(self, n: int) -> list[tuple[Any, ...]]:
        return [tuple(r.values()) for r in self._rows[:n]]

    def close(self) -> None:
        self.closed = True


class _FakeConn:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.closed = False
        self.cursor_calls = 0

    def cursor(self) -> _FakeCursor:
        self.cursor_calls += 1
        return _FakeCursor(self._rows)

    def close(self) -> None:
        self.closed = True


def test_stopped_warehouse_retries_with_exponential_backoff_and_succeeds() -> None:
    attempts = 0
    sleep_delays: list[float] = []

    def _connect(**kwargs: Any) -> _FakeConn:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("503 Service Unavailable: SQL warehouse is currently starting")
        return _FakeConn([_doc_row("doc-live")])

    repo = DatabricksRepository(
        _settings(),
        env={"DATABRICKS_CLIENT_ID": "cid", "DATABRICKS_CLIENT_SECRET": "csecret_12345"},
        load_dotenv=False,
        connect_fn=_connect,
        max_read_attempts=4,
        retry_backoff_seconds=1.5,
        sleep_fn=sleep_delays.append,
    )
    res = repo.list_documents(pagination=PaginationParams(limit=10, offset=0))
    assert len(res.items) == 1
    assert res.items[0].document_id == "doc-live"
    assert attempts == 3
    assert sleep_delays == [1.5, 3.0]


def test_connection_failure_exhausts_retries_and_scrubs_secrets_in_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_val = "super_secret_client_value_999"
    sleep_delays: list[float] = []

    def _always_fail(**kwargs: Any) -> Any:
        raise RuntimeError(f"503 warehouse stopped secret={secret_val}")

    repo = DatabricksRepository(
        _settings(),
        env={"DATABRICKS_CLIENT_ID": "cid", "DATABRICKS_CLIENT_SECRET": secret_val},
        load_dotenv=False,
        connect_fn=_always_fail,
        max_read_attempts=3,
        retry_backoff_seconds=1.0,
        sleep_fn=sleep_delays.append,
    )
    with caplog.at_level(logging.WARNING, logger="batchtrace.databricks"):
        with pytest.raises(WarehouseUnavailableError):
            repo.list_documents()

    assert sleep_delays == [1.0, 2.0]
    assert secret_val not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_reuse_connection_avoids_repeated_connect_calls_and_resets_on_error() -> None:
    connect_count = 0
    conns: list[_FakeConn] = []

    def _connect(**kwargs: Any) -> _FakeConn:
        nonlocal connect_count
        connect_count += 1
        conn = _FakeConn([{"ok": 1}])
        conns.append(conn)
        return conn

    repo = DatabricksRepository(
        _settings(),
        env={"DATABRICKS_CLIENT_ID": "cid", "DATABRICKS_CLIENT_SECRET": "csecret"},
        load_dotenv=False,
        connect_fn=_connect,
        reuse_connection=True,
    )
    assert repo.check_warehouse_connectivity() is True
    assert repo.check_warehouse_connectivity() is True
    assert connect_count == 1
    assert conns[0].cursor_calls == 2
    assert conns[0].closed is False

    repo.close()
    assert conns[0].closed is True


class _ToggleRepo:
    """In-memory stub simulating a live Databricks repo that later goes offline."""

    def __init__(self) -> None:
        self.fail_with: Exception | None = None
        self.live_calls = 0

    def list_documents(self, **kwargs: Any) -> PaginatedResult[DocumentSummary]:
        if self.fail_with is not None:
            raise self.fail_with
        self.live_calls += 1
        row = _doc_row("doc-cached-1")
        return PaginatedResult(items=(DocumentSummary(**row),), limit=25, offset=0, has_more=False)

    def get_analytics(self) -> AnalyticsSnapshot:
        if self.fail_with is not None:
            raise self.fail_with
        self.live_calls += 1
        return AnalyticsSnapshot(
            agency_summary=(),
            category_summary=(),
            source_summary=(
                SourceSummaryRow(
                    source_id="SYNTH_REGULATOR",
                    is_synthetic=True,
                    document_count=1,
                    page_count=2,
                    batch_record_count=1,
                    missing_date_count=0,
                    extraction_failure_count=0,
                    latest_retrieved_at="2026-12-02T10:00:00Z",
                    latest_publication_date="2026-12-01",
                    source_verification_status="NOT_VERIFIED",
                    content_origin="aggregated_analytics",
                    data_freshness_at="2026-12-02T10:05:00Z",
                ),
            ),
        )

    def get_pipeline_status(self) -> PipelineStatusRecord:
        if self.fail_with is not None:
            raise self.fail_with
        self.live_calls += 1
        return PipelineStatusRecord(
            bronze_latest_run_id="run-1",
            bronze_latest_ingested_at="2026-12-02T10:00:00Z",
            bronze_latest_status="COMPLETED",
            bronze_discovered=1,
            bronze_accepted=1,
            bronze_duplicates=0,
            bronze_rejected=0,
            silver_latest_run_id="srun-1",
            silver_latest_processed_at="2026-12-02T10:05:00Z",
            silver_latest_status="COMPLETED",
            silver_total=1,
            silver_valid=1,
            silver_invalid=0,
            silver_duplicates=0,
            silver_missing_source_url=0,
            silver_missing_date=0,
            silver_missing_date_valid_docs=0,
            silver_extraction_failures=0,
            silver_document_extraction_failures=0,
            silver_page_extraction_failures=0,
            silver_batch_extraction_failures=0,
            silver_quarantine_count=0,
            silver_latest_run_quarantine_count=0,
            silver_submitted_documents=1,
            silver_inserted_documents=1,
            silver_submitted_batches=1,
            silver_inserted_batches=1,
            data_freshness_at="2026-12-02T10:05:00Z",
        )

    def check_warehouse_connectivity(self) -> bool:
        if self.fail_with is not None:
            raise self.fail_with
        return True


def test_cache_fallback_serves_disk_persisted_results_and_honest_connectivity(
    tmp_path: Path,
) -> None:
    now = [1_700_000_000.0]
    inner = _ToggleRepo()
    cached = CachedDatabricksRepository(
        inner,
        cache_dir=tmp_path,
        ttl_seconds=3600.0,
        now_fn=lambda: now[0],
    )

    cached.begin_render_cycle()
    docs = cached.list_documents(pagination=PaginationParams(limit=25, offset=0))
    analytics = cached.get_analytics()
    status = cached.get_pipeline_status()
    assert len(docs.items) == 1
    assert len(analytics.source_coverage if hasattr(analytics, "source_coverage") else analytics.source_summary) == 1
    assert status.bronze_latest_run_id == "run-1"
    snap_live = cached.get_status_snapshot()
    assert snap_live.state == STATE_LIVE
    assert snap_live.last_refresh_at is not None

    # Simulate new process / worker restart reading from disk cache while warehouse is down.
    inner_down = _ToggleRepo()
    inner_down.fail_with = WarehouseUnavailableError("Warehouse is stopped.")
    cached_restarted = CachedDatabricksRepository(
        inner_down,
        cache_dir=tmp_path,
        ttl_seconds=3600.0,
        now_fn=lambda: now[0] + 60.0,
    )
    cached_restarted.begin_render_cycle()
    fallback_docs = cached_restarted.list_documents(pagination=PaginationParams(limit=25, offset=0))
    assert fallback_docs.items[0].document_id == "doc-cached-1"
    snap_cached = cached_restarted.get_status_snapshot()
    assert snap_cached.state == STATE_CACHED
    assert snap_cached.last_refresh_at == snap_live.last_refresh_at

    # Live connectivity check must NEVER be faked from cache.
    with pytest.raises(WarehouseUnavailableError):
        cached_restarted.check_warehouse_connectivity()


def test_cache_expiration_refuses_stale_fallback_and_marks_unavailable(
    tmp_path: Path,
) -> None:
    now = [1_700_000_000.0]
    inner = _ToggleRepo()
    cached = CachedDatabricksRepository(
        inner,
        cache_dir=tmp_path,
        ttl_seconds=60.0,
        now_fn=lambda: now[0],
    )
    cached.begin_render_cycle()
    cached.list_documents(pagination=PaginationParams(limit=25, offset=0))

    # Advance past TTL and bring warehouse down.
    now[0] += 120.0
    inner.fail_with = WarehouseUnavailableError("Warehouse stopped.")
    cached.begin_render_cycle()
    with pytest.raises(WarehouseUnavailableError):
        cached.list_documents(pagination=PaginationParams(limit=25, offset=0))

    snap = cached.get_status_snapshot()
    assert snap.state == STATE_UNAVAILABLE

    # Non-availability errors (config/malformed SQL) never fall back to cache.
    inner.fail_with = MalformedQueryError("Bad SQL")
    with pytest.raises(MalformedQueryError):
        cached.list_documents(pagination=PaginationParams(limit=25, offset=0))


def test_ui_connection_status_banners_cover_all_four_states() -> None:
    live_html = connection_status_html(
        CacheStatusSnapshot(state=STATE_LIVE, last_refresh_at="2026-12-28T13:20:00Z")
    )
    conn_html = connection_status_html(CacheStatusSnapshot(state=STATE_CONNECTING))
    cached_html = connection_status_html(
        CacheStatusSnapshot(
            state=STATE_CACHED,
            last_refresh_at="2026-12-28T13:10:00Z",
            last_error_message="Warehouse is starting.",
        )
    )
    unavail_html = connection_status_html(
        CacheStatusSnapshot(
            state=STATE_UNAVAILABLE,
            last_error_message="Warehouse is stopped.",
        )
    )
    assert "Live" in live_html and "2026-12-28T13:20:00Z" in live_html
    assert "Connecting" in conn_html
    assert "Cached Data" in cached_html and "2026-12-28T13:10:00Z" in cached_html
    assert "Unavailable" in unavail_html and "Warehouse is stopped." in unavail_html


def test_concurrent_render_cycles_are_isolated_per_thread(tmp_path: Path) -> None:
    import threading

    class _PerThreadRepo(_ToggleRepo):
        def __init__(self) -> None:
            super().__init__()
            self.local = threading.local()

        def list_documents(self, **kwargs: Any) -> PaginatedResult[DocumentSummary]:
            if getattr(self.local, "fail", False):
                raise WarehouseUnavailableError("Session B warehouse unreachable.")
            return super().list_documents(**kwargs)

    inner = _PerThreadRepo()
    cached = CachedDatabricksRepository(inner, cache_dir=tmp_path, ttl_seconds=3600.0)
    barrier = threading.Barrier(2)
    results: dict[str, str] = {}

    def _worker(name: str, should_fail: bool) -> None:
        inner.local.fail = should_fail
        cached.begin_render_cycle()
        barrier.wait()
        try:
            cached.list_documents(pagination=PaginationParams(limit=25, offset=0))
        except WarehouseUnavailableError:
            pass
        barrier.wait()
        results[name] = cached.get_status_snapshot().state

    t_live = threading.Thread(target=_worker, args=("live_session", False))
    t_fail = threading.Thread(target=_worker, args=("fail_session", True))
    t_live.start()
    t_fail.start()
    t_live.join()
    t_fail.join()

    assert results["live_session"] == STATE_LIVE
    assert results["fail_session"] == STATE_UNAVAILABLE


def test_mixed_live_query_and_health_check_failure_never_shows_live(tmp_path: Path) -> None:
    class _MixedHealthRepo(_ToggleRepo):
        def __init__(self) -> None:
            super().__init__()
            self.conn_ok = True
            self.gold_status = "POPULATED"

        def check_warehouse_connectivity(self) -> bool:
            if not self.conn_ok:
                raise WarehouseUnavailableError("Warehouse probe failed.")
            return True

        def check_gold_table_availability(self, view_name: str) -> str:
            return self.gold_status

    inner = _MixedHealthRepo()
    cached = CachedDatabricksRepository(inner, cache_dir=tmp_path, ttl_seconds=3600.0)

    # Case 1: Live query succeeds, but warehouse connectivity probe fails -> Unavailable (never Live).
    inner.conn_ok = False
    cached.begin_render_cycle()
    cached.list_documents(pagination=PaginationParams(limit=25, offset=0))
    with pytest.raises(WarehouseUnavailableError):
        cached.check_warehouse_connectivity()
    snap = cached.get_status_snapshot()
    assert snap.state == STATE_UNAVAILABLE

    # Case 2: Live query & warehouse probe succeed, but Gold view is MISSING -> Unavailable (never Live).
    inner.conn_ok = True
    inner.gold_status = "MISSING"
    cached.begin_render_cycle()
    cached.list_documents(pagination=PaginationParams(limit=25, offset=0))
    assert cached.check_warehouse_connectivity() is True
    assert cached.check_gold_table_availability("document_search") == "MISSING"
    snap_gold = cached.get_status_snapshot()
    assert snap_gold.state == STATE_UNAVAILABLE


def test_no_query_page_does_not_remain_stuck_in_connecting(tmp_path: Path) -> None:
    from streamlit.testing.v1 import AppTest

    from app.state import KEY_NAV, NAV_EVIDENCE, ServiceBundle
    from backend.core.config import AppConfig, AppMode
    from backend.services.analytics import AnalyticsService
    from backend.services.evidence import EvidenceService
    from backend.services.export import ExportService
    from backend.services.pipeline_health import PipelineHealthService
    from backend.services.search import SearchService

    inner = _ToggleRepo()
    cached = CachedDatabricksRepository(inner, cache_dir=tmp_path, ttl_seconds=3600.0)
    cached.begin_render_cycle()
    assert cached.get_status_snapshot().queries_executed == 0

    search_svc = SearchService(cached, data_mode=AppMode.DATABRICKS)
    bundle = ServiceBundle(
        search=search_svc,
        evidence=EvidenceService(cached, data_mode=AppMode.DATABRICKS),
        export=ExportService(search_svc),
        analytics=AnalyticsService(cached, data_mode=AppMode.DATABRICKS),
        pipeline_health=PipelineHealthService(cached, data_mode=AppMode.DATABRICKS),
        cache_repo=cached,
    )
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)

    import app.main as _app_main
    _app_main._TEST_CFG_IDLE = cfg  # type: ignore[attr-defined]
    _app_main._TEST_BUNDLE_IDLE = bundle  # type: ignore[attr-defined]
    try:
        at = AppTest.from_string(
            "import app.main as m\n"
            "m.render_app(config_override=m._TEST_CFG_IDLE, services_override=m._TEST_BUNDLE_IDLE)\n"
        )
        at.session_state[KEY_NAV] = NAV_EVIDENCE
        at.run(timeout=20)
        assert not at.exception
        rendered_md = "\n".join(el.value for el in at.markdown)
        assert "Connecting to Databricks SQL Warehouse" not in rendered_md
        assert inner.live_calls == 0
    finally:
        delattr(_app_main, "_TEST_CFG_IDLE")
        delattr(_app_main, "_TEST_BUNDLE_IDLE")


def test_concurrent_slow_query_does_not_block_other_threads_and_isolates_connections() -> None:
    import threading

    slow_started = threading.Event()
    release_slow = threading.Event()
    fast_finished = threading.Event()
    opened_connections: list[Any] = []
    conn_lock = threading.Lock()

    class _ThreadIsolatedCursor:
        def __init__(self, is_slow: bool) -> None:
            self._is_slow = is_slow
            self.description = [("ok",)]
            self.closed = False

        def execute(self, query: str, params: Any = None) -> None:
            if self._is_slow:
                slow_started.set()
                release_slow.wait(timeout=5.0)

        def fetchall(self) -> list[tuple[Any, ...]]:
            return [(1,)]

        def fetchmany(self, n: int) -> list[tuple[Any, ...]]:
            return [(1,)]

        def close(self) -> None:
            self.closed = True

    class _ThreadIsolatedConn:
        def __init__(self, idx: int) -> None:
            self.idx = idx
            self.closed = False

        def cursor(self) -> _ThreadIsolatedCursor:
            return _ThreadIsolatedCursor(is_slow=(self.idx == 1))

        def close(self) -> None:
            self.closed = True

    def _connect_fn(**_kwargs: Any) -> _ThreadIsolatedConn:
        with conn_lock:
            c = _ThreadIsolatedConn(len(opened_connections) + 1)
            opened_connections.append(c)
            return c

    repo = DatabricksRepository(
        _settings(),
        env={"DATABRICKS_CLIENT_ID": "cid", "DATABRICKS_CLIENT_SECRET": "sec"},
        load_dotenv=False,
        connect_fn=_connect_fn,
        reuse_connection=True,
    )

    results: dict[str, bool] = {}

    def _slow_worker() -> None:
        results["slow"] = repo.check_warehouse_connectivity()

    def _fast_worker() -> None:
        assert slow_started.wait(timeout=2.0)
        results["fast"] = repo.check_warehouse_connectivity()
        fast_finished.set()

    t_slow = threading.Thread(target=_slow_worker)
    t_fast = threading.Thread(target=_fast_worker)
    t_slow.start()
    t_fast.start()

    assert fast_finished.wait(timeout=2.0), "Fast thread blocked behind slow thread!"
    release_slow.set()
    t_slow.join(timeout=2.0)
    t_fast.join(timeout=2.0)

    assert results == {"fast": True, "slow": True}
    assert len(opened_connections) == 2
    repo.close()
    assert all(c.closed for c in opened_connections)


def test_bounded_default_timeouts_and_retry_configuration() -> None:
    from backend.repositories.databricks import (
        DEFAULT_CONNECT_TIMEOUT_SECONDS,
        DEFAULT_QUERY_TIMEOUT_SECONDS,
        DEFAULT_READ_MAX_ATTEMPTS,
        DEFAULT_RETRY_BACKOFF_SECONDS,
    )

    assert DEFAULT_CONNECT_TIMEOUT_SECONDS <= 20.0
    assert DEFAULT_QUERY_TIMEOUT_SECONDS <= 30.0
    assert DEFAULT_READ_MAX_ATTEMPTS <= 3
    assert DEFAULT_RETRY_BACKOFF_SECONDS <= 1.0


def test_worker_thread_exit_deterministically_closes_and_untracks_connection() -> None:
    import gc
    import threading

    opened: list[_FakeConn] = []

    def _connect_fn(**_kwargs: Any) -> _FakeConn:
        c = _FakeConn(rows=[{"ok": 1}])
        opened.append(c)
        return c

    repo = DatabricksRepository(
        _settings(),
        env={"DATABRICKS_CLIENT_ID": "cid", "DATABRICKS_CLIENT_SECRET": "sec"},
        load_dotenv=False,
        connect_fn=_connect_fn,
        reuse_connection=True,
    )

    def _worker() -> None:
        assert repo.check_warehouse_connectivity() is True

    t = threading.Thread(target=_worker)
    t.start()
    t.join(timeout=2.0)
    del t
    gc.collect()

    assert len(opened) == 1
    assert opened[0].closed is True
    assert len(repo._tracked_slots) == 0


def test_close_defers_active_connection_until_query_completes() -> None:
    import threading

    query_started = threading.Event()
    allow_finish = threading.Event()
    opened: list[Any] = []

    class _BlockingCursor(_FakeCursor):
        def execute(self, query: str, params: Any = None) -> None:
            query_started.set()
            assert allow_finish.wait(timeout=5.0)
            super().execute(query, params)

    class _BlockingConn(_FakeConn):
        def cursor(self) -> _BlockingCursor:
            return _BlockingCursor([{"ok": 1}])

    def _connect_fn(**_kwargs: Any) -> _BlockingConn:
        c = _BlockingConn(rows=[{"ok": 1}])
        opened.append(c)
        return c

    repo = DatabricksRepository(
        _settings(),
        env={"DATABRICKS_CLIENT_ID": "cid", "DATABRICKS_CLIENT_SECRET": "sec"},
        load_dotenv=False,
        connect_fn=_connect_fn,
        reuse_connection=True,
    )

    result: dict[str, bool] = {}

    def _active_worker() -> None:
        result["ok"] = repo.check_warehouse_connectivity()

    t = threading.Thread(target=_active_worker)
    t.start()
    assert query_started.wait(timeout=2.0)

    # Calling close() while active must NOT close the in-flight connection yet.
    repo.close()
    assert len(opened) == 1
    assert opened[0].closed is False

    allow_finish.set()
    t.join(timeout=2.0)

    assert result["ok"] is True
    assert opened[0].closed is True
    assert len(repo._tracked_slots) == 0


def test_repeated_thread_creation_bounds_tracked_connections() -> None:
    import gc
    import threading
    from backend.repositories.databricks import MAX_TRACKED_IDLE_CONNECTIONS

    opened: list[_FakeConn] = []
    lock = threading.Lock()

    def _connect_fn(**_kwargs: Any) -> _FakeConn:
        with lock:
            c = _FakeConn(rows=[{"ok": 1}])
            opened.append(c)
            return c

    repo = DatabricksRepository(
        _settings(),
        env={"DATABRICKS_CLIENT_ID": "cid", "DATABRICKS_CLIENT_SECRET": "sec"},
        load_dotenv=False,
        connect_fn=_connect_fn,
        reuse_connection=True,
    )

    total_threads = MAX_TRACKED_IDLE_CONNECTIONS + 6
    for _ in range(total_threads):
        t = threading.Thread(target=lambda: repo.check_warehouse_connectivity())
        t.start()
        t.join(timeout=2.0)
        assert len(repo._tracked_slots) <= MAX_TRACKED_IDLE_CONNECTIONS

    gc.collect()
    assert len(opened) == total_threads
    assert all(c.closed for c in opened)
    assert len(repo._tracked_slots) == 0
