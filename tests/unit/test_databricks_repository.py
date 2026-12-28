"""Unit tests for Prompt 12 Databricks SQL repository, mock adapter, and diagnostics.

Uses mocks/fakes ONLY — never connects to a real Databricks workspace or claims
live connectivity verification.
"""

from __future__ import annotations

import pytest

from backend.repositories.contracts import (
    BatchSearchItem,
    DocumentSummary,
    MAX_PAGE_SIZE,
    PageEvidence,
    PaginationParams,
)
from backend.repositories.databricks import (
    DatabricksConnectionSettings,
    DatabricksRepository,
    main as diagnostic_main,
    run_connectivity_diagnostic,
    settings_from_env,
)
from backend.repositories.exceptions import (
    ConnectionTimeoutError,
    MalformedQueryError,
    PermissionDeniedError,
    QueryTimeoutError,
    RepositoryConfigError,
    TableNotFoundError,
    WarehouseUnavailableError,
    classify_connector_error,
)
from backend.repositories.mock import MockBatchTraceRepository


def _settings(auth_type: str = "oauth-u2m") -> DatabricksConnectionSettings:
    return DatabricksConnectionSettings(
        host="example-workspace.invalid",
        http_path="/sql/1.0/warehouses/test_wh",
        catalog="test_catalog",
        schema_silver="test_silver",
        schema_gold="test_gold",
        auth_type=auth_type,
        connect_timeout_seconds=10.0,
        query_timeout_seconds=20.0,
    )


class _RecordingCursor:
    def __init__(self, rows: list[dict], *, cols: list[str] | None = None, fail_exc=None):
        self._rows = rows
        self._fail_exc = fail_exc
        self.executed: list[tuple[str, dict | None]] = []
        self.closed = False
        if cols is not None:
            self.description = [(c,) for c in cols]
        elif rows:
            self.description = [(k,) for k in rows[0].keys()]
        else:
            self.description = []

    def execute(self, query: str, parameters=None):
        self.executed.append((query, parameters))
        if self._fail_exc is not None:
            raise self._fail_exc

    def fetchmany(self, size: int):
        return self._rows[:size]

    def fetchall(self):
        return self._rows

    def close(self):
        self.closed = True


class _RecordingConnection:
    def __init__(self, cursor: _RecordingCursor):
        self._cursor = cursor
        self.closed = False

    def cursor(self):
        return self._cursor

    def close(self):
        self.closed = True


def _sample_doc_row(doc_id: str = "doc_1") -> dict:
    return {
        "document_id": doc_id,
        "source_document_id": "REG-1",
        "source_id": "test_source",
        "title": "Synthetic Title",
        "agency": "Test Agency",
        "category": "Alert",
        "publication_date": "2026-12-15",
        "publication_period": "2026-12",
        "source_url": f"https://example.org/{doc_id}.pdf",
        "retrieved_at": "2026-12-27T10:00:00Z",
        "original_filename": f"{doc_id}.pdf",
        "file_hash": "a" * 64,
        "file_type": "pdf",
        "extraction_status": "EXTRACTED",
        "document_status": "ACCEPTED",
        "page_count": 2,
        "batch_record_count": 1,
        "text_snippet": "Synthetic snippet",
        "snippet_truncated": False,
        "snippet_source_page": 1,
        "content_origin": "gold_search_projection",
        "is_synthetic": True,
        "data_freshness_at": "2026-12-27T10:00:00Z",
    }


def _sample_batch_row(
    batch_id: str = "b1",
    *,
    batch_orig: str = "AB-12",
    batch_norm: str = "AB12",
    manufacturer: str = "Alpha Mfg",
    page_number: int = 2,
    match_rank: int = 0,
) -> dict:
    return {
        "batch_record_id": batch_id,
        "product_name": "Synthetic Tablet",
        "batch_number_original": batch_orig,
        "batch_number_normalized": batch_norm,
        "manufacturer": manufacturer,
        "manufacturing_date": "2026-01",
        "expiry_date": "2027-12",
        "failure_reason": "Assay",
        "reporting_lab": "Test Lab",
        "alert_month": "2026-12",
        "list_type": "SYNTHETIC_NSQ",
        "document_id": "doc_1",
        "original_document_id": "doc_1",
        "source_id": "test_source",
        "source_url": "https://example.org/doc_1.pdf",
        "original_filename": "doc_1.pdf",
        "document_title": "Synthetic Title",
        "document_agency": "Test Agency",
        "page_number": page_number,
        "continued_on_pages": None,
        "extraction_status": "ACCEPTED",
        "original_extracted_row": "Synthetic Tablet | AB-12 | Alpha Mfg",
        "content_origin": "gold_batch_projection",
        "is_synthetic": True,
        "data_freshness_at": "2026-12-27T10:00:00Z",
        "match_rank": match_rank,
    }


def test_settings_validation_and_repr_hides_host_and_secrets() -> None:
    cfg = _settings()
    rep = repr(cfg)
    assert "example-workspace.invalid" not in rep
    assert "test_wh" not in rep

    with pytest.raises(RepositoryConfigError):
        DatabricksConnectionSettings(
            host="http://bad-host.invalid",
            http_path="/sql/1.0/warehouses/x",
            catalog="c",
            schema_silver="s",
            schema_gold="g",
        )
    with pytest.raises(RepositoryConfigError):
        DatabricksConnectionSettings(
            host="ok.invalid",
            http_path="missing-slash",
            catalog="c",
            schema_silver="s",
            schema_gold="g",
        )
    with pytest.raises(RepositoryConfigError):
        DatabricksConnectionSettings(
            host="ok.invalid",
            http_path="/sql/1.0/warehouses/x",
            catalog="bad; DROP TABLE x",
            schema_silver="s",
            schema_gold="g",
        )
    with pytest.raises(RepositoryConfigError):
        DatabricksConnectionSettings(
            host="ok.invalid",
            http_path="/sql/1.0/warehouses/x",
            catalog="c",
            schema_silver="s",
            schema_gold="g",
            auth_type="password",
        )
    with pytest.raises(RepositoryConfigError):
        DatabricksConnectionSettings(
            host="ok.invalid",
            http_path="/sql/1.0/warehouses/x",
            catalog="c",
            schema_silver="s",
            schema_gold="g",
            connect_timeout_seconds=9999.0,
        )


def test_pagination_limits_and_boundaries() -> None:
    assert PaginationParams(limit=1, offset=0).limit == 1
    assert PaginationParams(limit=MAX_PAGE_SIZE, offset=10).limit == MAX_PAGE_SIZE

    for bad_limit in (0, -1, MAX_PAGE_SIZE + 1, True):
        with pytest.raises(RepositoryConfigError):
            PaginationParams(limit=bad_limit)  # type: ignore[arg-type]
    for bad_offset in (-1, True):
        with pytest.raises(RepositoryConfigError):
            PaginationParams(offset=bad_offset)  # type: ignore[arg-type]


def test_error_classification_and_secret_scrubbing() -> None:
    secret = "dapi_FAKE_UNIT_TEST_SECRET_123456"
    assert isinstance(
        classify_connector_error(TimeoutError(f"timed out {secret}"), phase="connect", secret_values=[secret]),
        ConnectionTimeoutError,
    )
    assert isinstance(
        classify_connector_error(RuntimeError("query timed out"), phase="query"),
        QueryTimeoutError,
    )
    perm = classify_connector_error(
        RuntimeError(f"403 Permission denied token={secret}"),
        secret_values=[secret],
    )
    assert isinstance(perm, PermissionDeniedError)
    assert secret not in str(perm)

    assert isinstance(
        classify_connector_error(RuntimeError("TABLE_OR_VIEW_NOT_FOUND")),
        TableNotFoundError,
    )
    assert isinstance(
        classify_connector_error(RuntimeError("PARSE_SYNTAX_ERROR near SELECT")),
        MalformedQueryError,
    )
    assert isinstance(
        classify_connector_error(RuntimeError("503 warehouse unavailable")),
        WarehouseUnavailableError,
    )


def test_repository_methods_bind_parameters_and_close_resources() -> None:
    cursors: list[_RecordingCursor] = []
    conns: list[_RecordingConnection] = []
    connect_calls: list[dict] = []

    def _make_conn(rows_fn):
        def _connect(**kwargs):
            connect_calls.append(kwargs)
            cur = _RecordingCursor(rows_fn())
            conn = _RecordingConnection(cur)
            cursors.append(cur)
            conns.append(conn)
            return conn

        return _connect

    # 1. list_documents with SQL injection attempt safely parameterized
    injection = "'; DROP TABLE users; --"
    repo_docs = DatabricksRepository(
        _settings(),
        connect_fn=_make_conn(lambda: [_sample_doc_row("d1"), _sample_doc_row("d2")]),
    )
    res_docs = repo_docs.list_documents(
        pagination=PaginationParams(limit=1, offset=0),
        source_id=injection,
        agency="Test Agency",
    )
    assert len(res_docs.items) == 1
    assert res_docs.has_more is True
    sql_q, params = cursors[-1].executed[0]
    assert injection not in sql_q
    assert params is not None and params["source_id"] == injection
    assert params["limit_plus_one"] == 2
    assert cursors[-1].closed is True and conns[-1].closed is True
    assert connect_calls[-1]["auth_type"] == "databricks-oauth"
    assert connect_calls[-1]["_socket_timeout"] == 10.0

    # 2. get_document_detail
    assert repo_docs.get_document_detail("d1") is not None

    # 3. get_page_evidence
    repo_pages = DatabricksRepository(
        _settings(),
        connect_fn=_make_conn(
            lambda: [
                {
                    "page_id": "d1_p0002",
                    "document_id": "d1",
                    "original_document_id": "d1",
                    "page_number": 2,
                    "extracted_text": "Exact page text",
                    "char_count": 15,
                    "extraction_status": "EXTRACTED",
                    "parser_version": "6.21.4",
                    "extracted_at": "2026-12-27T10:00:00Z",
                    "content_origin": "machine_extracted_text",
                    "is_synthetic": True,
                }
            ]
        ),
    )
    pages_res = repo_pages.get_page_evidence("d1", page_number=2)
    assert len(pages_res.items) == 1
    assert pages_res.items[0].page_number == 2

    # 4. search_batches (exact before partial; placeholder skips query!)
    repo_batches = DatabricksRepository(
        _settings(),
        connect_fn=_make_conn(
            lambda: [
                _sample_batch_row("b_exact", batch_orig="AB-12", batch_norm="AB12", match_rank=0),
                _sample_batch_row("b_part", batch_orig="AB-123", batch_norm="AB123", match_rank=1),
            ]
        ),
    )
    empty_b = repo_batches.search_batches("N/A")
    assert empty_b.items == ()
    assert empty_b.total_count == 0

    found_b = repo_batches.search_batches("ab 12", manufacturer="Alpha")
    assert [b.batch_record_id for b in found_b.items] == ["b_exact", "b_part"]
    b_sql, b_params = cursors[-1].executed[0]
    assert "CONTAINS(batch_number_normalized, :norm_query)" in b_sql
    assert b_params is not None and b_params["norm_query"] == "AB12"
    assert b_params["manufacturer"] == "Alpha"

    # 5. get_analytics
    repo_analytics = DatabricksRepository(
        _settings(),
        connect_fn=_make_conn(lambda: []),
    )
    snap = repo_analytics.get_analytics()
    assert snap.agency_summary == ()
    assert snap.category_summary == ()
    assert snap.source_summary == ()

    # 6. get_pipeline_status (empty -> UNKNOWN, never fakes healthy)
    status = repo_analytics.get_pipeline_status()
    assert status.bronze_latest_status == "UNKNOWN"
    assert status.silver_latest_status == "UNKNOWN"


def test_cleanup_runs_even_when_query_fails_and_pat_secret_never_leaks() -> None:
    secret_tok = "dapi_SYNTHETIC_FAKE_TOKEN_987654321"
    cur = _RecordingCursor([], fail_exc=RuntimeError(f"401 unauthorized {secret_tok}"))
    conn = _RecordingConnection(cur)

    repo = DatabricksRepository(
        _settings(auth_type="pat"),
        env={"DATABRICKS_TOKEN": secret_tok},
        load_dotenv=False,
        connect_fn=lambda **_: conn,
    )
    with pytest.raises(PermissionDeniedError) as exc_info:
        repo.list_documents()

    assert secret_tok not in str(exc_info.value)
    assert cur.closed is True
    assert conn.closed is True


def test_diagnostic_command_never_fakes_connection_or_leaks_secrets(capsys) -> None:
    # DEMO mode refuses to claim VERIFIED.
    demo_res = run_connectivity_diagnostic(env={"BATCHTRACE_MODE": "DEMO"}, load_dotenv=False)
    assert demo_res.connectivity_status == "NOT VERIFIED"

    # Missing DATABRICKS settings stays NOT VERIFIED (no silent fallback to DEMO).
    missing_res = run_connectivity_diagnostic(
        env={"BATCHTRACE_MODE": "DATABRICKS"},
        load_dotenv=False,
    )
    assert missing_res.connectivity_status == "NOT VERIFIED"

    # Failed query stays NOT VERIFIED and scrubs token.
    fake_tok = "dapi_DIAGNOSTIC_FAKE_TOKEN_555555"
    fail_res = run_connectivity_diagnostic(
        env={
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_HOST": "ws.invalid",
            "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/wh",
            "DATABRICKS_CATALOG": "cat",
            "DATABRICKS_SCHEMA_SILVER": "sil",
            "DATABRICKS_SCHEMA_GOLD": "gld",
            "DATABRICKS_AUTH_TYPE": "pat",
            "DATABRICKS_TOKEN": fake_tok,
        },
        load_dotenv=False,
        connect_fn=lambda **_: _RecordingConnection(
            _RecordingCursor([], fail_exc=RuntimeError(f"503 unavailable {fake_tok}"))
        ),
    )
    assert fail_res.connectivity_status == "NOT VERIFIED"
    assert fake_tok not in fail_res.detail
    assert "ws.invalid" not in fail_res.detail

    # Successful mocked SELECT 1 reports VERIFIED without printing host/token.
    ok_res = run_connectivity_diagnostic(
        env={
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_HOST": "ws.invalid",
            "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/wh",
            "DATABRICKS_CATALOG": "cat",
            "DATABRICKS_SCHEMA_SILVER": "sil",
            "DATABRICKS_SCHEMA_GOLD": "gld",
            "DATABRICKS_AUTH_TYPE": "oauth-u2m",
        },
        load_dotenv=False,
        connect_fn=lambda **_: _RecordingConnection(_RecordingCursor([{"ok": 1}])),
    )
    assert ok_res.connectivity_status == "VERIFIED"

    # CLI returns non-zero in unconfigured environment without leaking secrets.
    rc = diagnostic_main(["--no-dotenv"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "NOT VERIFIED" in out


def test_mock_repository_exact_first_and_shared_batches() -> None:
    doc = DocumentSummary(**_sample_doc_row("doc_1"))
    page = PageEvidence(
        page_id="doc_1_p0002",
        document_id="doc_1",
        original_document_id="doc_1",
        page_number=2,
        extracted_text="Synthetic evidence",
        char_count=18,
        extraction_status="EXTRACTED",
        parser_version="6.21.4",
        extracted_at="2026-12-27T10:00:00Z",
        content_origin="machine_extracted_text",
        is_synthetic=True,
    )
    b1 = BatchSearchItem(**_sample_batch_row("b1", batch_orig="AB-12", batch_norm="AB12", manufacturer="Zeta"))
    b2 = BatchSearchItem(**_sample_batch_row("b2", batch_orig="ab/12", batch_norm="AB12", manufacturer="Alpha"))
    b3 = BatchSearchItem(**_sample_batch_row("b3", batch_orig="AB-123", batch_norm="AB123", manufacturer="Alpha"))

    mock_repo = MockBatchTraceRepository(documents=[doc], pages=[page], batches=[b3, b1, b2])
    assert mock_repo.list_documents().items[0].document_id == "doc_1"
    assert mock_repo.get_document_detail("doc_1") is not None
    assert mock_repo.get_page_evidence("doc_1", page_number=2).items[0].page_number == 2

    hits = mock_repo.search_batches("ab 12")
    assert [h.batch_record_id for h in hits.items] == ["b2", "b1", "b3"]
    assert [h.match_rank for h in hits.items] == [0, 0, 1]
    assert mock_repo.search_batches("N/A").items == ()
    assert mock_repo.get_pipeline_status().bronze_latest_status == "UNKNOWN"


def test_settings_from_env_fails_closed_without_demo_fallback() -> None:
    with pytest.raises(RepositoryConfigError):
        settings_from_env({"BATCHTRACE_MODE": "DATABRICKS"}, load_dotenv=False)
    with pytest.raises(RepositoryConfigError, match="DEMO"):
        settings_from_env(
            {
                "BATCHTRACE_MODE": "DEMO",
                "DATABRICKS_HOST": "ws.invalid",
                "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/wh",
                "DATABRICKS_CATALOG": "cat",
                "DATABRICKS_SCHEMA_SILVER": "sil",
                "DATABRICKS_SCHEMA_GOLD": "gld",
            },
            load_dotenv=False,
        )
    with pytest.raises(RepositoryConfigError, match="Invalid BATCHTRACE_MODE"):
        settings_from_env({"BATCHTRACE_MODE": "STAGING"}, load_dotenv=False)


def test_timeout_validation_and_statement_timeout_configuration() -> None:
    for bad_timeout in (float("nan"), float("inf"), float("-inf"), 0.0, -5.0, 301.0, True):
        with pytest.raises(RepositoryConfigError):
            DatabricksConnectionSettings(
                host="ok.invalid",
                http_path="/sql/1.0/warehouses/x",
                catalog="c",
                schema_silver="s",
                schema_gold="g",
                connect_timeout_seconds=bad_timeout,  # type: ignore[arg-type]
            )
        with pytest.raises(RepositoryConfigError):
            DatabricksConnectionSettings(
                host="ok.invalid",
                http_path="/sql/1.0/warehouses/x",
                catalog="c",
                schema_silver="s",
                schema_gold="g",
                query_timeout_seconds=bad_timeout,  # type: ignore[arg-type]
            )

    captured_kwargs: list[dict] = []

    def _connect(**kwargs):
        captured_kwargs.append(kwargs)
        return _RecordingConnection(_RecordingCursor([{"ok": 1}]))

    fractional = DatabricksConnectionSettings(
        host="ok.invalid",
        http_path="/sql/1.0/warehouses/x",
        catalog="c",
        schema_silver="s",
        schema_gold="g",
        connect_timeout_seconds=12.0,
        query_timeout_seconds=19.2,
    )
    repo = DatabricksRepository(fractional, load_dotenv=False, connect_fn=_connect)
    assert repo._fetch_all("SELECT 1 AS ok", max_rows=1) == [{"ok": 1}]
    assert captured_kwargs[0]["_socket_timeout"] == 12.0
    assert captured_kwargs[0]["session_configuration"] == {"STATEMENT_TIMEOUT": "20"}


def test_pat_and_oauth_m2m_validation_and_missing_sdk(monkeypatch) -> None:
    # PAT missing, placeholder, whitespace, and newline tokens rejected without echoing values.
    for bad_tok in ("", "   ", "<your-token>", "dapi abc def", "dapi_tok\nnewline"):
        repo_pat = DatabricksRepository(
            _settings(auth_type="pat"),
            env={"DATABRICKS_TOKEN": bad_tok},
            load_dotenv=False,
            connect_fn=lambda **_: pytest.fail("connect_fn must not be called for invalid PAT"),
        )
        with pytest.raises(RepositoryConfigError) as exc_info:
            repo_pat.list_documents()
        if bad_tok.strip() and not bad_tok.startswith("<"):
            assert bad_tok not in str(exc_info.value)

    # OAuth M2M missing client id / secret rejected.
    repo_m2m_missing = DatabricksRepository(
        _settings(auth_type="oauth-m2m"),
        env={"DATABRICKS_CLIENT_ID": "only-id"},
        load_dotenv=False,
        connect_fn=lambda **_: pytest.fail("connect_fn must not be called without client secret"),
    )
    with pytest.raises(RepositoryConfigError, match="DATABRICKS_CLIENT_SECRET"):
        repo_m2m_missing.list_documents()

    # OAuth M2M missing databricks-sdk raises actionable RepositoryConfigError.
    import builtins

    real_import = builtins.__import__

    def _block_sdk(name, *args, **kwargs):
        if name == "databricks.sdk.core" or name.startswith("databricks.sdk"):
            raise ImportError("simulated missing databricks-sdk")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_sdk)
    repo_m2m_nosdk = DatabricksRepository(
        _settings(auth_type="oauth-m2m"),
        env={
            "DATABRICKS_CLIENT_ID": "fake-client-id",
            "DATABRICKS_CLIENT_SECRET": "fake-client-secret",
        },
        load_dotenv=False,
        connect_fn=lambda **_: pytest.fail("connect_fn must not be called without SDK"),
    )
    with pytest.raises(RepositoryConfigError, match="databricks-sdk"):
        repo_m2m_nosdk.list_documents()


def test_populated_analytics_pipeline_status_input_guards_and_close_isolation() -> None:
    # Populated get_analytics() mapping across all 3 views.
    responses = [
        [
            {
                "agency": "Agency A",
                "time_period": "2026-12",
                "is_synthetic": True,
                "document_count": 3,
                "page_count": 9,
                "batch_record_count": 4,
                "missing_date_count": 1,
                "content_origin": "aggregated_analytics",
                "data_freshness_at": "2026-12-27T10:00:00Z",
            }
        ],
        [
            {
                "category": "Alert",
                "time_period": "2026-12",
                "is_synthetic": True,
                "document_count": 3,
                "page_count": 9,
                "batch_record_count": 4,
                "missing_date_count": 1,
                "content_origin": "aggregated_analytics",
                "data_freshness_at": "2026-12-27T10:00:00Z",
            }
        ],
        [
            {
                "source_id": "src_a",
                "is_synthetic": True,
                "document_count": 3,
                "page_count": 9,
                "batch_record_count": 4,
                "missing_date_count": 1,
                "extraction_failure_count": 0,
                "latest_retrieved_at": "2026-12-27T10:00:00Z",
                "latest_publication_date": "2026-12-15",
                "source_verification_status": "VERIFIED",
                "content_origin": "aggregated_analytics",
                "data_freshness_at": "2026-12-27T10:00:00Z",
            }
        ],
    ]
    idx = {"i": 0}

    def _analytics_conn(**_):
        rows = responses[idx["i"]]
        idx["i"] += 1
        return _RecordingConnection(_RecordingCursor(rows))

    snap = DatabricksRepository(_settings(), connect_fn=_analytics_conn).get_analytics()
    assert snap.agency_summary[0].document_count == 3
    assert snap.category_summary[0].category == "Alert"
    assert snap.source_summary[0].source_verification_status == "VERIFIED"

    # Populated get_pipeline_status() mapping.
    status_repo = DatabricksRepository(
        _settings(),
        connect_fn=lambda **_: _RecordingConnection(
            _RecordingCursor(
                [
                    {
                        "bronze_latest_run_id": "br_1",
                        "bronze_latest_ingested_at": "2026-12-27T09:00:00Z",
                        "bronze_latest_status": "COMPLETED",
                        "bronze_discovered": 10,
                        "bronze_accepted": 9,
                        "bronze_duplicates": 0,
                        "bronze_rejected": 1,
                        "silver_latest_run_id": "sr_1",
                        "silver_latest_processed_at": "2026-12-27T10:00:00Z",
                        "silver_latest_status": "COMPLETED",
                        "silver_total": 9,
                        "silver_valid": 8,
                        "silver_invalid": 1,
                        "silver_duplicates": 0,
                        "silver_missing_source_url": 0,
                        "silver_missing_date": 2,
                        "silver_missing_date_valid_docs": 1,
                        "silver_extraction_failures": 0,
                        "silver_document_extraction_failures": 0,
                        "silver_page_extraction_failures": 0,
                        "silver_batch_extraction_failures": 0,
                        "silver_quarantine_count": 4,
                        "silver_latest_run_quarantine_count": 1,
                        "silver_submitted_documents": 8,
                        "silver_inserted_documents": 8,
                        "silver_submitted_batches": 3,
                        "silver_inserted_batches": 3,
                        "data_freshness_at": "2026-12-27T10:00:00Z",
                    }
                ]
            )
        ),
    )
    st = status_repo.get_pipeline_status()
    assert st.bronze_latest_run_id == "br_1"
    assert st.silver_quarantine_count == 4
    assert st.silver_latest_run_quarantine_count == 1
    assert st.silver_inserted_batches == 3

    # get_document_detail() None & blank id rejected.
    empty_repo = DatabricksRepository(
        _settings(),
        connect_fn=lambda **_: _RecordingConnection(_RecordingCursor([])),
    )
    assert empty_repo.get_document_detail("missing_doc") is None
    with pytest.raises(RepositoryConfigError):
        empty_repo.get_document_detail("   ")

    # get_page_evidence() rejects invalid page_number values.
    for bad_page in (0, -1, True):
        with pytest.raises(RepositoryConfigError):
            empty_repo.get_page_evidence("doc_1", page_number=bad_page)  # type: ignore[arg-type]

    # search_batches() product_name filter and wildcard/special characters safely bound.
    recorded_cur: list[_RecordingCursor] = []

    def _batch_conn(**_):
        c = _RecordingCursor([_sample_batch_row("b1")])
        recorded_cur.append(c)
        return _RecordingConnection(c)

    b_repo = DatabricksRepository(_settings(), connect_fn=_batch_conn)
    b_repo.search_batches("AB-12", product_name="100%_Tab'X")
    b_sql, b_params = recorded_cur[0].executed[0]
    assert "100%_Tab'X" not in b_sql
    assert b_params is not None and b_params["product_name"] == "100%_Tab'X"

    # cursor.close() and connection.close() errors do not mask original query exception.
    class _ExplodingCloseCursor(_RecordingCursor):
        def close(self):
            raise RuntimeError("cursor close exploded")

    class _ExplodingCloseConn(_RecordingConnection):
        def close(self):
            raise RuntimeError("conn close exploded")

    err_repo = DatabricksRepository(
        _settings(),
        connect_fn=lambda **_: _ExplodingCloseConn(
            _ExplodingCloseCursor([], fail_exc=RuntimeError("503 warehouse unavailable"))
        ),
    )
    with pytest.raises(WarehouseUnavailableError):
        err_repo.list_documents()

    # Diagnostic returns NOT VERIFIED when SELECT 1 yields no row or ok=0.
    env_db = {
        "BATCHTRACE_MODE": "DATABRICKS",
        "DATABRICKS_HOST": "ws.invalid",
        "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/wh",
        "DATABRICKS_CATALOG": "cat",
        "DATABRICKS_SCHEMA_SILVER": "sil",
        "DATABRICKS_SCHEMA_GOLD": "gld",
    }
    for diag_rows in ([], [{"ok": 0}]):
        d_res = run_connectivity_diagnostic(
            env=env_db,
            load_dotenv=False,
            connect_fn=lambda r=diag_rows, **_: _RecordingConnection(_RecordingCursor(r)),
        )
        assert d_res.connectivity_status == "NOT VERIFIED"


def test_settings_from_env_derives_http_path_from_databricks_warehouse_id() -> None:
    settings = settings_from_env(
        {
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_AUTH_TYPE": "oauth-m2m",
            "DATABRICKS_HOST": "ws.cloud.databricks.com",
            "DATABRICKS_WAREHOUSE_ID": "wh_apps_001",
            "DATABRICKS_CATALOG": "batchtrace_dev",
            "DATABRICKS_SCHEMA_SILVER": "silver",
            "DATABRICKS_SCHEMA_GOLD": "gold",
        },
        load_dotenv=False,
    )
    assert settings.auth_type == "oauth-m2m"
    assert settings.http_path == "/sql/1.0/warehouses/wh_apps_001"


def test_validate_host_normalizes_https_and_rejects_unsafe_forms() -> None:
    for raw, expected in (
        ("ws.cloud.databricks.com", "ws.cloud.databricks.com"),
        ("https://ws.cloud.databricks.com", "ws.cloud.databricks.com"),
        ("https://ws.cloud.databricks.com/", "ws.cloud.databricks.com"),
        ("ws.cloud.databricks.com/", "ws.cloud.databricks.com"),
    ):
        cfg = DatabricksConnectionSettings(
            host=raw,
            http_path="/sql/1.0/warehouses/wh_apps_001",
            catalog="batchtrace_dev",
            schema_silver="silver",
            schema_gold="gold",
        )
        assert cfg.host == expected

    for bad_host in (
        "",
        "   ",
        "<your-host>",
        "http://ws.cloud.databricks.com",
        "ftp://ws.cloud.databricks.com",
        "https://user:secret@ws.cloud.databricks.com",
        "user@ws.cloud.databricks.com",
        "https://ws.cloud.databricks.com/sql",
        "ws.cloud.databricks.com/sql",
        "https://ws.cloud.databricks.com?a=1",
        "https://ws.cloud.databricks.com#frag",
        "ws.cloud.databricks.com:443",
    ):
        with pytest.raises(RepositoryConfigError):
            DatabricksConnectionSettings(
                host=bad_host,
                http_path="/sql/1.0/warehouses/wh_apps_001",
                catalog="batchtrace_dev",
                schema_silver="silver",
                schema_gold="gold",
            )


def test_databricks_apps_runtime_env_smoke(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.state import build_service_bundle
    from backend.core.config import load_config

    runtime_env = {
        "BATCHTRACE_MODE": "DATABRICKS",
        "DATABRICKS_AUTH_TYPE": "oauth-m2m",
        "DATABRICKS_HOST": "https://ws.cloud.databricks.com/",
        "DATABRICKS_WAREHOUSE_ID": "wh_apps_001",
        "DATABRICKS_CATALOG": "batchtrace_dev",
        "DATABRICKS_SCHEMA_SILVER": "silver",
        "DATABRICKS_SCHEMA_GOLD": "gold",
        "DATABRICKS_CLIENT_ID": "sp-client-id-dummy",
        "DATABRICKS_CLIENT_SECRET": "sp-client-secret-dummy",
    }
    for k, v in runtime_env.items():
        monkeypatch.setenv(k, v)

    settings = settings_from_env(load_dotenv=False)
    assert settings.host == "ws.cloud.databricks.com"
    assert settings.http_path == "/sql/1.0/warehouses/wh_apps_001"
    assert settings.catalog == "batchtrace_dev"
    assert settings.schema_silver == "silver"
    assert settings.schema_gold == "gold"
    assert settings.auth_type == "oauth-m2m"

    app_cfg = load_config(load_dotenv=False, validate=True)
    bundle = build_service_bundle(app_cfg)
    assert bundle.is_available
    assert bundle.init_error is None
    assert bundle.search is not None
    assert bundle.evidence is not None
    assert bundle.export is not None
    assert bundle.analytics is not None
    assert bundle.pipeline_health is not None


def test_structured_error_logging_redacts_secrets_and_preserves_classification(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import json
    import logging

    oauth_secret = "sp_secret_value_abc123"
    bearer_tok = "eyJhbGciOiJSUzI1NiJ9.fake_jwt_payload"
    pat_tok = "dapi_synthetic_pat_987654321"
    raw_exc = RuntimeError(
        f"401 Unauthorized: Bearer {bearer_tok} client_secret={oauth_secret} "
        f"token={pat_tok} https://user:pass1234@ws.example.invalid"
    )

    with caplog.at_level(logging.WARNING, logger="batchtrace.databricks"):
        classified = classify_connector_error(
            raw_exc,
            phase="connect",
            secret_values=[oauth_secret, pat_tok],
        )

    assert isinstance(classified, PermissionDeniedError)
    assert oauth_secret not in str(classified)
    assert bearer_tok not in str(classified)
    assert pat_tok not in str(classified)
    assert "pass1234" not in str(classified)

    assert len(caplog.records) == 1
    payload = json.loads(caplog.records[0].getMessage())
    assert payload["event"] == "databricks_connector_error"
    assert payload["phase"] == "connect"
    assert payload["exception_type"] == "RuntimeError"
    assert payload["timestamp"].endswith("Z")
    sanitized = payload["sanitized_message"]
    assert oauth_secret not in sanitized
    assert bearer_tok not in sanitized
    assert pat_tok not in sanitized
    assert "pass1234" not in sanitized
    assert "[REDACTED]" in sanitized


def test_oauth_connect_failures_and_generic_connect_classification() -> None:
    from app.components.widgets import safe_error_message
    from backend.repositories.exceptions import RepositoryError, configure_databricks_logger

    # 1. OAuth M2M / OIDC rejections -> PermissionDeniedError (never WarehouseUnavailableError).
    for oauth_msg in (
        "default auth: oauth-m2m: invalid_client",
        "OIDC token endpoint rejected request: invalid_grant",
        "oauth-m2m unauthorized_client during token exchange",
    ):
        err = classify_connector_error(ValueError(oauth_msg), phase="connect")
        assert isinstance(err, PermissionDeniedError), oauth_msg
        assert "authentication or access authorization failed" in safe_error_message(err).lower()

    # 2. Generic TLS / DNS / HTTP 404 / generic connect failures -> generic RepositoryError.
    for generic_msg in (
        "SSL: CERTIFICATE_VERIFY_FAILED certificate verify failed",
        "NameResolutionError: Failed to resolve hostname",
        "404 Not Found from endpoint",
        "Unexpected socket EOF during handshake",
    ):
        err = classify_connector_error(RuntimeError(generic_msg), phase="connect")
        assert type(err) is RepositoryError, generic_msg
        assert not isinstance(err, WarehouseUnavailableError), generic_msg
        assert not isinstance(err, PermissionDeniedError), generic_msg
        assert "unavailable or stopped" not in safe_error_message(err).lower()

    # 3. Genuine warehouse stopped/starting and 502/503/504 -> WarehouseUnavailableError (or ConnectionTimeoutError on 504 Timeout).
    for wh_msg in (
        "SQL warehouse is stopped",
        "Warehouse is currently starting up",
        "502 Bad Gateway",
        "503 Service Unavailable",
        "HTTP 504 error",
    ):
        err = classify_connector_error(RuntimeError(wh_msg), phase="connect")
        assert isinstance(err, WarehouseUnavailableError), wh_msg
        assert "unavailable or stopped" in safe_error_message(err).lower()

    err_504 = classify_connector_error(RuntimeError("504 Gateway Timeout"), phase="connect")
    assert isinstance(err_504, (WarehouseUnavailableError, ConnectionTimeoutError))

    # 4. Logger configuration is idempotent across repeated calls / Streamlit reruns.
    log_a = configure_databricks_logger()
    count_before = len(log_a.handlers)
    log_b = configure_databricks_logger()
    assert log_a is log_b
    assert len(log_b.handlers) == count_before
    assert count_before >= 1


def test_oauth_m2m_requests_restricted_sql_scope_never_all_apis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import databricks.sdk.core as sdk_core
    from backend.repositories.databricks import (
        OAUTH_M2M_SQL_SCOPE,
        _AuthMaterial,
        _build_connect_kwargs,
    )

    captured_cfgs: list[dict] = []
    captured_scope_strings: list[str] = []

    class _FakeConfig:
        def __init__(self, **kwargs):
            captured_cfgs.append(kwargs)
            self.scopes = kwargs.get("scopes")

        def get_scopes(self):
            return self.scopes if self.scopes else ["all-apis"]

        def get_scopes_as_string(self):
            return " ".join(self.get_scopes())

    def _fake_oauth_sp(cfg):
        captured_scope_strings.append(cfg.get_scopes_as_string())
        return lambda: {"Authorization": "Bearer fake-token"}

    monkeypatch.setattr(sdk_core, "Config", _FakeConfig)
    monkeypatch.setattr(sdk_core, "oauth_service_principal", _fake_oauth_sp)

    kwargs = _build_connect_kwargs(
        _settings(auth_type="oauth-m2m"),
        _AuthMaterial(
            auth_type="oauth-m2m",
            client_id="sp-client-id-dummy",
            client_secret="sp-client-secret-dummy",
        ),
    )
    provider_factory = kwargs["credentials_provider"]
    header_provider = provider_factory()
    assert callable(header_provider)
    assert len(captured_cfgs) == 1
    assert captured_cfgs[0]["scopes"] == [OAUTH_M2M_SQL_SCOPE]
    assert captured_scope_strings == ["sql:restricted-query"]
    assert "all-apis" not in captured_scope_strings[0]

    # Verify PAT and oauth-u2m remain unchanged.
    pat_kwargs = _build_connect_kwargs(
        _settings(auth_type="pat"),
        _AuthMaterial(auth_type="pat", access_token="dapi_dummy_token"),
    )
    assert pat_kwargs["access_token"] == "dapi_dummy_token"
    assert "credentials_provider" not in pat_kwargs

    u2m_kwargs = _build_connect_kwargs(
        _settings(auth_type="oauth-u2m"),
        _AuthMaterial(auth_type="oauth-u2m"),
    )
    assert u2m_kwargs["auth_type"] == "databricks-oauth"
    assert "credentials_provider" not in u2m_kwargs
