"""Streamlit AppTest and component tests for BatchTrace India UI (Prompt 16)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest
from streamlit.testing.v1 import AppTest

from app.components import (
    UI_SCOPE_DISCLAIMER,
    infer_status_tone,
    safe_error_message,
)
from app.state import (
    KEY_EVIDENCE_MODE,
    KEY_NAV,
    KEY_SELECTED_BATCH_ID,
    KEY_SELECTED_DOC_ID,
    NAV_ANALYTICS,
    NAV_BATCHES,
    NAV_DOCUMENTS,
    NAV_EVIDENCE,
    NAV_OVERVIEW,
    NAV_PIPELINE,
    NAV_SECTIONS,
    ServiceBundle,
    build_service_bundle,
    prune_selected_batch,
    prune_selected_document,
)
from backend.core.config import AppConfig, AppMode
from backend.repositories.exceptions import (
    MalformedQueryError,
    PermissionDeniedError,
    QueryTimeoutError,
    WarehouseUnavailableError,
)

APP_MAIN_PATH = Path(__file__).resolve().parent.parent.parent / "app" / "main.py"

# Shared injection slot read by AppTest.from_string scripts without closures.
_TEST_CONFIG: Optional[AppConfig] = None
_TEST_SERVICES: Optional[ServiceBundle] = None
_TEST_INIT_STATE: dict[str, object] = {}


def _run_with_config(
    config: AppConfig,
    services: ServiceBundle | None = None,
    *,
    nav: str = NAV_OVERVIEW,
    extra_state: dict[str, object] | None = None,
) -> AppTest:
    global _TEST_CONFIG, _TEST_SERVICES, _TEST_INIT_STATE
    _TEST_CONFIG = config
    _TEST_SERVICES = services
    _TEST_INIT_STATE = {KEY_NAV: nav, **(extra_state or {})}

    script = (
        "import streamlit as st\n"
        "from app.main import render_app\n"
        "import tests.unit.test_ui as _tu\n"
        "for _k, _v in _tu._TEST_INIT_STATE.items():\n"
        "    st.session_state.setdefault(_k, _v)\n"
        "render_app(config_override=_tu._TEST_CONFIG, services_override=_tu._TEST_SERVICES)\n"
    )
    at = AppTest.from_string(script, default_timeout=15)
    at.run()
    return at


def _markdown_text(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_app_main_file_starts_cleanly_in_demo_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BATCHTRACE_MODE", "DEMO")
    at = AppTest.from_file(str(APP_MAIN_PATH), default_timeout=15)
    at.run()
    assert not at.exception
    md = _markdown_text(at)
    assert UI_SCOPE_DISCLAIMER in md
    assert "DEMO MODE" in md
    assert "SYNTHETIC DATA" in md
    assert len(at.sidebar.radio) == 0
    # Starts on the public landing page with sidebar hidden.
    assert "Every Medicine Has a Story. Verify Its Batch Before You Trust It." in md
    assert len(at.sidebar.button) == 0
    assert 'stSidebar' in md
    assert 'bt-blister-pack' in md
    assert 'bt-scan-line' in md
    explore_btn = next(b for b in at.main.button if b.key == "bt_landing_explore_cta")
    explore_btn.click().run()
    assert not at.exception

    md_dash = _markdown_text(at)
    assert tuple(b.label for b in at.sidebar.button)[: len(NAV_SECTIONS)] == NAV_SECTIONS
    assert any(b.key == "bt_nav_back_landing" for b in at.sidebar.button)
    # Overview pulls real DEMO counts from AnalyticsService (3 docs, 5 batches).
    assert "Indexed Documents" in md_dash
    assert ">3<" in md_dash
    assert "Batch Records" in md_dash
    assert ">5<" in md_dash

    # Can return cleanly to the landing page from the dashboard and sidebar hides again.
    back_btn = next(b for b in at.sidebar.button if b.key == "bt_nav_back_landing")
    back_btn.click().run()
    assert not at.exception
    assert len(at.sidebar.button) == 0
    assert "Every Medicine Has a Story. Verify Its Batch Before You Trust It." in _markdown_text(at)


def test_sidebar_navigation_button_switches_section() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_OVERVIEW)
    assert not at.exception
    doc_nav = next(b for b in at.sidebar.button if b.label == NAV_DOCUMENTS)
    doc_nav.click().run()
    assert not at.exception
    assert at.session_state[KEY_NAV] == NAV_DOCUMENTS
    assert "Document Explorer" in _markdown_text(at)


def test_no_auto_multipage_scripts_in_app_pages_and_sidebar_nav_disabled() -> None:
    pages_dir = APP_MAIN_PATH.parent / "pages"
    non_init_py = [p.name for p in pages_dir.glob("*.py") if p.name != "__init__.py"]
    assert non_init_py == []
    config_toml = (APP_MAIN_PATH.parent.parent / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert "showSidebarNavigation = false" in config_toml


def test_all_six_navigation_sections_render_cleanly_in_demo_mode() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    for section in NAV_SECTIONS:
        at = _run_with_config(cfg, nav=section)
        assert not at.exception, f"Exception while rendering {section}: {at.exception}"
        md = _markdown_text(at)
        assert UI_SCOPE_DISCLAIMER in md
        assert "DEMO MODE" in md
        assert section.split("/")[0].strip() in md


def test_databricks_mode_without_credentials_shows_unavailable_no_demo_fallback() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    services = build_service_bundle(cfg)
    assert not services.is_available
    assert services.init_error is not None

    for section in NAV_SECTIONS:
        at = _run_with_config(cfg, services=services, nav=section)
        assert not at.exception, f"Exception on {section} when backend unavailable"
        md = _markdown_text(at)
        assert "DATABRICKS MODE" in md
        assert "DEMO MODE" not in md
        assert "UNAVAILABLE" in md
        assert UI_SCOPE_DISCLAIMER in md


def test_document_explorer_search_and_empty_results() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_DOCUMENTS)
    assert not at.exception
    assert "Ready to search documents" in _markdown_text(at)

    # Search for an existing synthetic document.
    at.text_input[0].set_value("demo_doc_001")
    at.main.button[0].click().run()
    assert not at.exception
    assert len(at.dataframe) >= 1
    assert at.dataframe[0].value.iloc[0]["Document ID"] == "demo_doc_001"

    # Search for a non-existent term -> honest empty state.
    at.text_input[0].set_value("zzz_no_such_document_zzz")
    at.main.button[0].click().run()
    assert not at.exception
    assert "No matching documents found" in _markdown_text(at)


def test_batch_search_preserves_distinct_manufacturers_and_documents() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_BATCHES)
    assert not at.exception

    at.text_input[0].set_value("SYN-402")
    at.main.button[0].click().run()
    assert not at.exception
    assert len(at.dataframe) >= 1
    df = at.dataframe[0].value
    # SYN-402 exact + partial rows preserved separately (demo_batch_001..004).
    assert len(df) == 4
    assert len(set(df["Record ID"])) == 4
    assert {"Synthetic Alpha Pharma", "Synthetic Beta Labs"}.issubset(set(df["Manufacturer"]))
    assert {"demo_doc_001", "demo_doc_002"}.issubset(set(df["Source Doc"]))


def test_document_details_marks_demo_host_unverified() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(
        cfg,
        nav=NAV_EVIDENCE,
        extra_state={
            KEY_SELECTED_DOC_ID: "demo_doc_001",
            KEY_EVIDENCE_MODE: "document",
        },
    )
    assert not at.exception
    md = _markdown_text(at)
    assert "RESERVED DEMO HOST (UNVERIFIED)" in md
    assert "Machine-Extracted Page Text" in md
    assert "demo_doc_001" in md
    assert "OFFICIAL HOST CONFIRMED" not in md


def test_analytics_and_pipeline_monitor_surface_real_service_values() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)

    at_a = _run_with_config(cfg, nav=NAV_ANALYTICS)
    assert not at_a.exception
    sub_a = "\n".join(s.value for s in at_a.subheader)
    assert "Documents by Agency" in sub_a
    assert "Documents by Category" in sub_a
    assert "Documents by Publication Month / Year" in sub_a
    assert "Excluded (missing publication date): **1**" in "\n".join(c.value for c in at_a.caption)

    at_p = _run_with_config(cfg, nav=NAV_PIPELINE)
    assert not at_p.exception
    md_p = _markdown_text(at_p)
    assert "Application Health" in md_p
    assert "Warehouse Connectivity" in md_p
    assert "Data Freshness" in md_p
    assert "DEMO_ONLY" in md_p
    assert "AVAILABLE_SYNTHETIC" in md_p
    assert "TELEMETRY GAP DISCLOSED" in md_p


def test_service_exception_rendered_safely_without_leaking_secrets() -> None:
    class _BrokenAnalytics:
        def get_analytics_report(self):
            raise WarehouseUnavailableError("secret_token=dapi1234567890abcdef")

    class _BrokenHealth:
        def get_health_report(self):
            raise QueryTimeoutError("warehouse timed out")

    broken = ServiceBundle(
        search=object(),  # type: ignore[arg-type]
        evidence=object(),  # type: ignore[arg-type]
        export=None,
        analytics=_BrokenAnalytics(),  # type: ignore[arg-type]
        pipeline_health=_BrokenHealth(),  # type: ignore[arg-type]
    )
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    at = _run_with_config(cfg, services=broken, nav=NAV_OVERVIEW)
    assert not at.exception
    md = _markdown_text(at)
    assert "dapi1234567890abcdef" not in md
    assert "Unavailable" in md
    assert "Databricks SQL Warehouse is currently unavailable" in md


def test_safe_error_message_and_status_tones() -> None:
    assert "authentication" in safe_error_message(PermissionDeniedError("bad token")).lower()
    assert "token" not in safe_error_message(PermissionDeniedError("bad token")).lower()
    assert "malformed" in safe_error_message(MalformedQueryError("raw sql")).lower()
    assert "raw sql" not in safe_error_message(MalformedQueryError("raw sql")).lower()
    assert "unexpected" in safe_error_message(RuntimeError("internal stack trace")).lower()
    assert infer_status_tone("HEALTHY") == "ok"
    assert infer_status_tone("UNKNOWN") == "warn"
    assert infer_status_tone("EMPTY") == "warn"
    assert infer_status_tone("FAILED") == "err"


def test_stale_selection_pruning_helpers() -> None:
    import streamlit as st

    st.session_state[KEY_SELECTED_DOC_ID] = "old_doc"
    st.session_state[KEY_EVIDENCE_MODE] = "document"
    assert prune_selected_document({"doc_a", "doc_b"}) is True
    assert st.session_state[KEY_SELECTED_DOC_ID] is None

    st.session_state[KEY_SELECTED_BATCH_ID] = "old_batch"
    assert prune_selected_batch({"batch_1"}) is True
    assert st.session_state[KEY_SELECTED_BATCH_ID] is None


def test_overview_surfaces_sources_latest_success_charts_and_partial_failures() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_OVERVIEW)
    assert not at.exception
    md = _markdown_text(at)
    sub = "\n".join(s.value for s in at.subheader)
    assert "Represented Sources" in md
    assert ">2<" in md
    assert "Latest Successful Ingestion" in md
    assert "2026-12-27T09:00:00Z" in md
    assert "Documents by Agency" in sub
    assert "Documents by Category" in sub
    assert "Document Extraction" in sub
    assert "Batch Extraction" in sub
    assert "Publication Periods" in sub

    # Partial failure: analytics succeeds while pipeline_health fails.
    from backend.services.analytics import create_analytics_service

    class _FailingHealth:
        def get_health_report(self):
            raise QueryTimeoutError("health timed out")

    partial_bundle = ServiceBundle(
        search=object(),  # type: ignore[arg-type]
        evidence=object(),  # type: ignore[arg-type]
        export=None,
        analytics=create_analytics_service(cfg, load_dotenv=False),
        pipeline_health=_FailingHealth(),  # type: ignore[arg-type]
    )
    at_partial = _run_with_config(
        AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS),
        services=partial_bundle,
        nav=NAV_OVERVIEW,
    )
    assert not at_partial.exception
    md_p = _markdown_text(at_partial)
    assert "Pipeline health summary unavailable" in md_p
    assert "Indexed Documents" in md_p
    assert ">3<" in md_p


def test_overview_quick_batch_lookup_navigates_to_batch_search() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_OVERVIEW)
    assert not at.exception

    at.text_input[0].set_value("SYN-402")
    search_submit = next(b for b in at.main.button if b.label == "Search Batch Number")
    search_submit.click().run()
    assert not at.exception
    assert at.session_state[KEY_NAV] == NAV_BATCHES
    assert len(at.dataframe) >= 1
    assert len(at.dataframe[0].value) == 4


def test_document_explorer_filters_sort_reset_and_open_evidence() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_DOCUMENTS)
    assert not at.exception

    # Filter by agency + sort title_asc.
    at.text_input[1].set_value("Synthetic Demo Agency")
    at.selectbox[2].select("title_asc")
    at.main.button[0].click().run()
    assert not at.exception
    df = at.dataframe[0].value
    assert len(df) == 2
    assert list(df["Document ID"]) == ["demo_doc_001", "demo_doc_002"]

    # Open Details / Evidence on first document.
    open_btn = next(b for b in at.button if b.label == "Open Details / Evidence")
    open_btn.click().run()
    assert not at.exception
    assert at.session_state[KEY_NAV] == NAV_EVIDENCE
    assert at.session_state[KEY_SELECTED_DOC_ID] == "demo_doc_001"

    # Reset filters clears submitted state and selected doc.
    at2 = _run_with_config(cfg, nav=NAV_DOCUMENTS)
    at2.text_input[0].set_value("demo_doc_002")
    at2.button[0].click().run()
    assert len(at2.dataframe) >= 1
    clear_btn = next(b for b in at2.button if b.label == "Clear Filters")
    clear_btn.click().run()
    assert not at2.exception
    assert "Ready to search documents" in _markdown_text(at2)


def test_document_explorer_backend_failure_shows_safe_error() -> None:
    class _BrokenSearch:
        def search_documents(self, *_args, **_kwargs):
            raise WarehouseUnavailableError("token=dapi_secret_value warehouse stopped")

    bundle = ServiceBundle(
        search=_BrokenSearch(),  # type: ignore[arg-type]
        evidence=object(),  # type: ignore[arg-type]
        export=None,
        analytics=object(),  # type: ignore[arg-type]
        pipeline_health=object(),  # type: ignore[arg-type]
    )
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    at = _run_with_config(cfg, services=bundle, nav=NAV_DOCUMENTS)
    at.text_input[0].set_value("paracetamol")
    at.main.button[0].click().run()
    assert not at.exception
    md = _markdown_text(at)
    assert "Document search failed" in md
    assert "dapi_secret_value" not in md


def test_databricks_mocked_service_bundle_renders_overview_without_demo_fallback() -> None:
    from backend.repositories.contracts import (
        AgencySummaryRow,
        AnalyticsSnapshot,
        CategorySummaryRow,
        PipelineStatusRecord,
        SourceSummaryRow,
    )
    from backend.services.analytics import AnalyticsService
    from backend.services.pipeline_health import GOLD_VIEWS, PipelineHealthService

    class _MockDbxRepo:
        def check_warehouse_connectivity(self) -> bool:
            return True

        def check_gold_table_availability(self, _view: str) -> str:
            return "POPULATED"

        def get_extraction_status_distributions(self):
            return (
                [{"status": "EXTRACTED", "is_synthetic": False, "record_count": 2}],
                [{"status": "ACCEPTED", "is_synthetic": False, "record_count": 1}],
            )

        def get_analytics(self) -> AnalyticsSnapshot:
            return AnalyticsSnapshot(
                agency_summary=(
                    AgencySummaryRow("CDSCO", "2026-12", False, 2, 4, 1, 0, "aggregated_analytics", "2026-12-26T10:00:00Z"),
                ),
                category_summary=(
                    CategorySummaryRow("Alert", "2026-12", False, 2, 4, 1, 0, "aggregated_analytics", "2026-12-26T10:00:00Z"),
                ),
                source_summary=(
                    SourceSummaryRow("cdsco_alerts", False, 2, 4, 1, 0, 0, "2026-12-26T10:00:00Z", "2026-12-20", "VERIFIED", "aggregated_analytics", "2026-12-26T10:00:00Z"),
                ),
            )

        def get_pipeline_status(self) -> PipelineStatusRecord:
            return PipelineStatusRecord(
                bronze_latest_run_id="b_001",
                bronze_latest_ingested_at="2026-12-26T09:50:00Z",
                bronze_latest_status="COMPLETED",
                bronze_discovered=2,
                bronze_accepted=2,
                bronze_duplicates=0,
                bronze_rejected=0,
                silver_latest_run_id="s_001",
                silver_latest_processed_at="2026-12-26T10:00:00Z",
                silver_latest_status="COMPLETED",
                silver_total=2,
                silver_valid=2,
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
                silver_submitted_documents=2,
                silver_inserted_documents=2,
                silver_submitted_batches=1,
                silver_inserted_batches=1,
                data_freshness_at="2026-12-26T10:00:00Z",
            )

    repo = _MockDbxRepo()
    bundle = ServiceBundle(
        search=object(),  # type: ignore[arg-type]
        evidence=object(),  # type: ignore[arg-type]
        export=None,
        analytics=AnalyticsService(repo, data_mode=AppMode.DATABRICKS),
        pipeline_health=PipelineHealthService(repo, data_mode=AppMode.DATABRICKS),
    )
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    at = _run_with_config(cfg, services=bundle, nav=NAV_OVERVIEW)
    assert not at.exception
    md = _markdown_text(at)
    assert "DATABRICKS MODE" in md
    assert "DEMO MODE" not in md
    assert "SYNTHETIC DATA" not in md
    assert ">2<" in md
    assert "2026-12-26T10:00:00Z" in md


def test_document_evidence_page_navigation_and_missing_page() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(
        cfg,
        nav=NAV_EVIDENCE,
        extra_state={
            KEY_SELECTED_DOC_ID: "demo_doc_001",
            KEY_EVIDENCE_MODE: "document",
        },
    )
    assert not at.exception
    assert "Page 1 of 3" in _markdown_text(at)

    # Navigate to Page 2 using Next Page button.
    next_btn = next(b for b in at.button if b.label == "Next Page")
    next_btn.click().run()
    assert not at.exception
    md2 = _markdown_text(at)
    assert "Page 2 of 3" in md2
    assert "Synthetic Table Page 2" in md2

    # Requesting a non-existent page shows an honest unavailable panel.
    at_missing = _run_with_config(
        cfg,
        nav=NAV_EVIDENCE,
        extra_state={
            KEY_SELECTED_DOC_ID: "demo_doc_001",
            "bt_selected_page_number": 99,
            KEY_EVIDENCE_MODE: "document",
        },
    )
    assert not at_missing.exception
    assert "Page 99 unavailable" in _markdown_text(at_missing)


def test_batch_evidence_lookup_and_switch_to_document() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(
        cfg,
        nav=NAV_EVIDENCE,
        extra_state={
            KEY_SELECTED_BATCH_ID: "demo_batch_002",
            KEY_SELECTED_DOC_ID: "demo_doc_001",
            KEY_EVIDENCE_MODE: "batch",
        },
    )
    assert not at.exception
    md = _markdown_text(at)
    assert "demo_batch_002" in md
    assert "Synthetic Beta Labs" in md
    assert "Source-Stated Failure Reason" in md
    assert "Synthetic Table Page 3" in md

    # Switch back to full parent document details.
    doc_btn = next(b for b in at.button if b.label.startswith("View Full Document Details"))
    doc_btn.click().run()
    assert not at.exception
    assert at.session_state[KEY_EVIDENCE_MODE] == "document"
    assert at.session_state[KEY_SELECTED_DOC_ID] == "demo_doc_001"


def test_document_evidence_handles_invalid_and_unverified_urls() -> None:
    from backend.repositories.contracts import DocumentDetail, DocumentSummary, PageEvidence, PaginatedResult
    from backend.services.evidence import EvidenceService

    class _UrlTestRepo:
        def get_document_detail(self, document_id: str):
            url = "javascript:alert(1)" if document_id == "bad_url_doc" else "https://unverified.example.org/doc.pdf"
            return DocumentDetail(
                summary=DocumentSummary(
                    document_id=document_id,
                    source_document_id=None,
                    source_id="src_1",
                    title="URL Test Doc",
                    agency="Test Agency",
                    category="Alert",
                    publication_date=None,
                    publication_period="UNKNOWN",
                    source_url=url,
                    retrieved_at="2026-12-26T00:00:00Z",
                    original_filename="doc.pdf",
                    file_hash="a" * 64,
                    file_type="pdf",
                    extraction_status="EXTRACTED",
                    document_status="ACCEPTED",
                    page_count=1,
                    batch_record_count=0,
                    text_snippet=None,
                    snippet_truncated=False,
                    snippet_source_page=None,
                    content_origin="gold_search_projection",
                    is_synthetic=False,
                    data_freshness_at="2026-12-26T00:00:00Z",
                )
            )

        def get_page_evidence(self, document_id: str, *, page_number=None, pagination=None):
            return PaginatedResult(
                items=(
                    PageEvidence(
                        page_id=f"{document_id}_p0001",
                        document_id=document_id,
                        original_document_id=document_id,
                        page_number=1,
                        extracted_text="Sample page text.",
                        char_count=17,
                        extraction_status="EXTRACTED",
                        parser_version="pypdf",
                        extracted_at="2026-12-26T00:00:00Z",
                        content_origin="machine_extracted_text",
                        is_synthetic=False,
                    ),
                ),
                limit=1,
                offset=0,
                has_more=False,
                total_count=1,
            )

    svc = EvidenceService(_UrlTestRepo(), data_mode=AppMode.DATABRICKS)
    bundle = ServiceBundle(
        search=None,
        evidence=svc,
        export=None,
        analytics=object(),  # type: ignore[arg-type]
        pipeline_health=object(),  # type: ignore[arg-type]
    )
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)

    at_bad = _run_with_config(
        cfg,
        services=bundle,
        nav=NAV_EVIDENCE,
        extra_state={KEY_SELECTED_DOC_ID: "bad_url_doc", KEY_EVIDENCE_MODE: "document"},
    )
    assert not at_bad.exception
    md_bad = _markdown_text(at_bad)
    assert "Recorded source URL rejected" in md_bad
    assert "javascript:alert(1)" not in md_bad

    at_unv = _run_with_config(
        cfg,
        services=bundle,
        nav=NAV_EVIDENCE,
        extra_state={KEY_SELECTED_DOC_ID: "unv_url_doc", KEY_EVIDENCE_MODE: "document"},
    )
    assert not at_unv.exception
    md_unv = _markdown_text(at_unv)
    assert "UNVERIFIED SOURCE HOST" in md_unv
    assert "OFFICIAL HOST CONFIRMED" not in md_unv


def test_csv_export_in_ui_uses_export_service_and_clears_on_filter_change() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_BATCHES)
    at.text_input[0].set_value("SYN-402")
    at.main.button[0].click().run()
    assert not at.exception

    prep_btn = next(b for b in at.button if b.label == "Prepare Filtered CSV")
    prep_btn.click().run()
    assert not at.exception
    payload = at.session_state["bt_batch_csv_payload"]
    assert "SYN-402" in payload
    assert "demo_batch_001" in payload
    assert len(at.download_button) == 1

    # Changing filter clears stale CSV payload.
    at.text_input[0].set_value("DM-77/08")
    at.main.button[0].click().run()
    assert not at.exception
    assert "bt_batch_csv_payload" not in at.session_state


def test_pipeline_monitor_renders_partial_failures_and_failed_run_honestly() -> None:
    from backend.repositories.contracts import AnalyticsSnapshot, PipelineStatusRecord
    from backend.services.pipeline_health import GOLD_VIEWS, PipelineHealthService

    class _DegradedHealthRepo:
        def check_warehouse_connectivity(self) -> bool:
            raise WarehouseUnavailableError("Warehouse stopped.")

        def get_pipeline_status(self) -> PipelineStatusRecord:
            return PipelineStatusRecord(
                bronze_latest_run_id="b_002",
                bronze_latest_ingested_at="2026-12-26T11:00:00Z",
                bronze_latest_status="COMPLETED",
                bronze_discovered=5,
                bronze_accepted=5,
                bronze_duplicates=0,
                bronze_rejected=0,
                silver_latest_run_id="s_002",
                silver_latest_processed_at="2026-12-26T11:05:00Z",
                silver_latest_status="FAILED",
                silver_total=5,
                silver_valid=2,
                silver_invalid=3,
                silver_duplicates=0,
                silver_missing_source_url=0,
                silver_missing_date=0,
                silver_missing_date_valid_docs=0,
                silver_extraction_failures=1,
                silver_document_extraction_failures=1,
                silver_page_extraction_failures=0,
                silver_batch_extraction_failures=0,
                silver_quarantine_count=3,
                silver_latest_run_quarantine_count=3,
                silver_submitted_documents=2,
                silver_inserted_documents=2,
                silver_submitted_batches=0,
                silver_inserted_batches=0,
                data_freshness_at=None,
            )

        def get_analytics(self) -> AnalyticsSnapshot:
            return AnalyticsSnapshot((), (), ())

        def check_gold_table_availability(self, view_name: str) -> str:
            return "EMPTY" if view_name == "document_search" else "MISSING"

    svc = PipelineHealthService(_DegradedHealthRepo(), data_mode=AppMode.DATABRICKS)
    bundle = ServiceBundle(
        search=object(),  # type: ignore[arg-type]
        evidence=object(),  # type: ignore[arg-type]
        export=None,
        analytics=object(),  # type: ignore[arg-type]
        pipeline_health=svc,
    )
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    at = _run_with_config(cfg, services=bundle, nav=NAV_PIPELINE)
    assert not at.exception
    md = _markdown_text(at)
    assert "HEALTHY" in md  # Application health independent
    assert "UNAVAILABLE" in md  # Warehouse connectivity
    assert "UNKNOWN" in md  # Data freshness
    assert "FAILED" in md  # Latest run status
    assert "TELEMETRY GAP DISCLOSED" in md
    assert len(at.dataframe) >= 2  # Gold views + Check outcomes


def test_document_explorer_pagination_preserves_filters_and_prunes_stale_selection() -> None:
    from backend.repositories.demo import DemoBatchTraceRepository
    from backend.services.search import SearchService

    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    search_svc = SearchService(DemoBatchTraceRepository(), data_mode=AppMode.DEMO)
    bundle = ServiceBundle(
        search=search_svc,
        evidence=object(),  # type: ignore[arg-type]
        export=None,
        analytics=object(),  # type: ignore[arg-type]
        pipeline_health=object(),  # type: ignore[arg-type]
    )
    at = _run_with_config(
        cfg,
        services=bundle,
        nav=NAV_DOCUMENTS,
        extra_state={
            KEY_SELECTED_DOC_ID: "nonexistent_stale_doc",
            KEY_EVIDENCE_MODE: "document",
        },
    )
    at.text_input[1].set_value("Synthetic Demo Agency")
    at.main.button[0].click().run()
    assert not at.exception
    # Stale selection not in results is pruned automatically.
    assert at.session_state[KEY_SELECTED_DOC_ID] is None
    assert any("Previous document selection was cleared" in i.value for i in at.info)
    assert len(at.dataframe[0].value) == 2


def test_ui_renders_permission_denied_safely_without_leaking_details() -> None:
    class _DeniedSearch:
        def search_documents(self, *_args, **_kwargs):
            raise PermissionDeniedError("secret_principal_id=sp-9999 denied on catalog")

    bundle = ServiceBundle(
        search=_DeniedSearch(),  # type: ignore[arg-type]
        evidence=object(),  # type: ignore[arg-type]
        export=None,
        analytics=object(),  # type: ignore[arg-type]
        pipeline_health=object(),  # type: ignore[arg-type]
    )
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DATABRICKS)
    at = _run_with_config(cfg, services=bundle, nav=NAV_DOCUMENTS)
    at.text_input[0].set_value("alert")
    at.main.button[0].click().run()
    assert not at.exception
    md = _markdown_text(at)
    assert "Document search failed" in md
    assert "Databricks authentication or access authorization failed" in md
    assert "sp-9999" not in md


def test_v3_brand_svg_reduced_motion_and_pipeline_stage_flow() -> None:
    from app.styles.theme import TOKENS, build_css

    css = build_css()
    assert "prefers-reduced-motion: reduce" in css
    assert "bt-svg-scan" in css
    assert TOKENS["slate_blue"] == "#657D9B"
    assert TOKENS["cloud_white"] == "#F8F7F3"
    assert TOKENS["graphite"] == "#343943"
    assert "#657D9B" in css
    assert "#F8F7F3" in css
    assert "#D5D5E8" in css
    assert "#4A1F2B" not in css
    assert "#243B36" not in css

    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at_ov = _run_with_config(cfg, nav=NAV_OVERVIEW)
    assert not at_ov.exception
    md_ov = _markdown_text(at_ov)
    assert "bt-brand-logo" in md_ov
    assert "REGULATORY INTELLIGENCE" in md_ov
    assert "bt-hero" in md_ov
    assert "bt-hero-art" in md_ov

    at_pm = _run_with_config(cfg, nav=NAV_PIPELINE)
    assert not at_pm.exception
    md_pm = _markdown_text(at_pm)
    assert "Stage 01" in md_pm
    assert "Stage 04" in md_pm


def test_v31_streamlit_169_css_selectors_and_no_legacy_main_button() -> None:
    from app.styles.theme import build_css

    css = build_css()
    assert '[data-testid="stAppViewContainer"]' in css
    assert '[data-testid="stMainBlockContainer"]' in css
    assert '[data-testid="stSidebarContent"]' in css
    assert 'button[data-testid="stBaseButton-primary"]' in css
    assert 'button[data-testid="stBaseButton-secondary"]' in css
    assert '[data-testid="stForm"]' in css
    assert '[data-testid="stExpander"]' in css
    assert "div.stButton" not in css


def test_v31_document_explorer_renders_document_cards() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_DOCUMENTS)
    at.text_input[0].set_value("demo_doc_001")
    at.main.button[0].click().run()
    assert not at.exception
    md = _markdown_text(at)
    assert 'class="bt-doc-card"' in md
    assert 'class="bt-doc-title"' in md
    assert "demo_doc_001" in md


def test_v31_batch_search_renders_distinct_exact_and_partial_cards() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_BATCHES)
    at.text_input[0].set_value("SYN-402")
    at.main.button[0].click().run()
    assert not at.exception
    md = _markdown_text(at)
    assert 'class="bt-batch-card bt-batch-card-exact"' in md
    assert 'class="bt-batch-card bt-batch-card-partial"' in md
    assert "Exact Normalized Matches" in md
    assert "Partial Matches" in md
    assert "Synthetic Alpha Pharma" in md
    assert "Synthetic Beta Labs" in md


def test_v31_overview_health_strip_and_evidence_reader_header() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at_ov = _run_with_config(cfg, nav=NAV_OVERVIEW)
    assert not at_ov.exception
    md_ov = _markdown_text(at_ov)
    assert 'class="bt-health-strip"' in md_ov
    assert 'class="bt-health-pill"' in md_ov

    at_ev = _run_with_config(
        cfg,
        nav=NAV_EVIDENCE,
        extra_state={
            KEY_SELECTED_DOC_ID: "demo_doc_001",
            KEY_EVIDENCE_MODE: "document",
        },
    )
    assert not at_ev.exception
    md_ev = _markdown_text(at_ev)
    assert 'class="bt-reader-header"' in md_ev
    assert 'class="bt-evidence-box"' in md_ev
    assert "Page 1 of" in md_ev


def test_homepage_medicine_traceability_sections_and_entry_points() -> None:
    cfg = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    at = _run_with_config(cfg, nav=NAV_OVERVIEW)
    assert not at.exception
    md = _markdown_text(at)

    assert "Every Medicine Has a Story. Verify Its Batch Before You Trust It." in md
    assert "BatchTrace India helps users explore medicine batch records" in md
    for entry_title in ("Scan Medicine", "Upload Medicine Bill", "Search Batch", "Ask BatchTrace"):
        assert entry_title in md
    for step_text in (
        "Scan or upload medicine information.",
        "Extract medicine and batch details.",
        "Compare batches against available records.",
        "Review evidence, alerts and verification results.",
    ):
        assert step_text in md
    for trust_text in (
        "Results depend on available records",
        "A suspicious match is not proof of counterfeit medicine.",
        "No record found does not mean a medicine is fake",
        "verify important findings with official sources",
    ):
        assert trust_text in md

    # Search Batch entry point navigates cleanly to Batch Search.
    search_btn = next(b for b in at.button if b.key == "ov_entry_search_batch")
    search_btn.click().run(timeout=20)
    assert not at.exception
    assert at.session_state[KEY_NAV] == NAV_BATCHES

    # Ask BatchTrace entry point navigates cleanly to Ask BatchTrace.
    from app.state import NAV_CHAT

    at_ov2 = _run_with_config(cfg, nav=NAV_OVERVIEW)
    ask_btn = next(b for b in at_ov2.button if b.key == "ov_entry_ask")
    ask_btn.click().run(timeout=20)
    assert not at_ov2.exception
    assert at_ov2.session_state[KEY_NAV] == NAV_CHAT


def test_landing_page_sections_and_direct_bill_upload_cta(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.state import NAV_CAMERA_SCAN

    monkeypatch.setenv("BATCHTRACE_MODE", "DEMO")
    at = AppTest.from_file(str(APP_MAIN_PATH), default_timeout=15)
    at.run()
    assert not at.exception
    md = _markdown_text(at)
    all_text = md + "\n" + "\n".join(s.value for s in at.subheader)

    for expected in (
        "Every Medicine Has a Story. Verify Its Batch Before You Trust It.",
        "Product Overview",
        "How It Works",
        "Platform Capabilities",
        "Dashboard Preview",
        "Trust &amp; Transparency",
        "Make Every Batch Decision Evidence-Based.",
    ):
        assert expected in all_text

    # Header "Open Dashboard" and Final "Enter BatchTrace Dashboard" CTAs exist
    assert any(b.key == "bt_lp_header_open" for b in at.button)
    assert any(b.key == "bt_lp_final_cta" for b in at.button)

    scan_cta = next(b for b in at.main.button if b.key == "bt_landing_scan_cta")
    scan_cta.click().run(timeout=15)
    assert not at.exception
    assert at.session_state[KEY_NAV] == NAV_CAMERA_SCAN


