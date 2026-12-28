"""Session-state helpers, navigation constants, and service wiring for the UI."""

from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Optional

import streamlit as st

from backend.core.config import AppConfig, AppMode
from backend.repositories.cache import CachedDatabricksRepository
from backend.repositories.databricks import DatabricksRepository, settings_from_env
from backend.repositories.exceptions import RepositoryConfigError, RepositoryError
from backend.services.analytics import AnalyticsService, create_analytics_service
from backend.services.evidence import EvidenceService, create_evidence_service
from backend.services.export import ExportService, create_export_service
from backend.services.pipeline_health import (
    PipelineHealthService,
    create_pipeline_health_service,
)
from backend.services.search import SearchService, create_search_service

_REPO_POOL_LOCK = threading.RLock()
_SHARED_DATABRICKS_REPOS: dict[tuple[str, str, str, str, str, str], CachedDatabricksRepository] = {}

NAV_OVERVIEW = "Overview"
NAV_DOCUMENTS = "Document Explorer"
NAV_BATCHES = "Batch Search"
NAV_EVIDENCE = "Document Details / Evidence"
NAV_ANALYTICS = "Analytics"
NAV_PIPELINE = "Pipeline Monitor"
NAV_BILL_UPLOAD = "Upload Medicine Bill"
NAV_CAMERA_SCAN = "Scan Medicine"
NAV_CHAT = "Ask BatchTrace"
NAV_VENDOR_NOTIFY = "Vendor Notification"

NAV_SECTIONS: tuple[str, ...] = (
    NAV_OVERVIEW,
    NAV_DOCUMENTS,
    NAV_BATCHES,
    NAV_EVIDENCE,
    NAV_ANALYTICS,
    NAV_PIPELINE,
    NAV_BILL_UPLOAD,
    NAV_CAMERA_SCAN,
    NAV_CHAT,
    NAV_VENDOR_NOTIFY,
)

# Canonical session-state keys.
KEY_VIEW_MODE = "bt_view_mode"  # "landing" | "dashboard"
KEY_NAV = "bt_nav_section"
KEY_PENDING_NAV = "bt_pending_nav"
KEY_SELECTED_DOC_ID = "bt_selected_document_id"
KEY_SELECTED_PAGE_NUM = "bt_selected_page_number"
KEY_SELECTED_BATCH_ID = "bt_selected_batch_record_id"
KEY_EVIDENCE_MODE = "bt_evidence_focus"  # "document" | "batch"

# Document explorer state keys.
KEY_DOC_QUERY = "bt_doc_query"
KEY_DOC_AGENCY = "bt_doc_agency"
KEY_DOC_CATEGORY = "bt_doc_category"
KEY_DOC_SOURCE = "bt_doc_source"
KEY_DOC_EXT_STATUS = "bt_doc_ext_status"
KEY_DOC_STATUS = "bt_doc_status"
KEY_DOC_FROM = "bt_doc_from"
KEY_DOC_TO = "bt_doc_to"
KEY_DOC_SORT = "bt_doc_sort"
KEY_DOC_PAGE_SIZE = "bt_doc_page_size"
KEY_DOC_OFFSET = "bt_doc_offset"
KEY_DOC_SUBMITTED = "bt_doc_submitted"
KEY_DOC_FILTER_SIG = "bt_doc_filter_sig"

# Batch search state keys.
KEY_BATCH_QUERY = "bt_batch_query"
KEY_BATCH_PRODUCT = "bt_batch_product"
KEY_BATCH_MFG = "bt_batch_mfg"
KEY_BATCH_LAB = "bt_batch_lab"
KEY_BATCH_MONTH = "bt_batch_month"
KEY_BATCH_LIST_TYPE = "bt_batch_list_type"
KEY_BATCH_DOC_ID = "bt_batch_doc_id"
KEY_BATCH_SORT = "bt_batch_sort"
KEY_BATCH_PAGE_SIZE = "bt_batch_page_size"
KEY_BATCH_OFFSET = "bt_batch_offset"
KEY_BATCH_SUBMITTED = "bt_batch_submitted"
KEY_BATCH_FILTER_SIG = "bt_batch_filter_sig"

# Bill upload state keys (ephemeral, in-memory only).
KEY_BILL_UPLOAD_SIG = "bt_bill_upload_sig"
KEY_BILL_EXTRACTION = "bt_bill_extraction_result"
KEY_BILL_UPLOADER_NONCE = "bt_bill_uploader_nonce"
KEY_BILL_PARSED = "bt_bill_parsed_result"
KEY_BILL_REVIEW_SIG = "bt_bill_review_signature"
KEY_BILL_VERIFICATION = "bt_bill_verification_result"

# Camera scanner state keys (ephemeral, in-memory only).
KEY_SCAN_SIG = "bt_scan_sig"
KEY_SCAN_EXTRACTION = "bt_scan_extraction_result"
KEY_SCAN_VERIFICATION = "bt_scan_verification_result"
KEY_SCAN_NONCE = "bt_scan_nonce"

# Chat assistant state key (session-only).
KEY_CHAT_HISTORY = "bt_chat_history"

# Vendor notification draft state keys (session-only, NOT SENT).
KEY_VENDOR_SELECTED_ENTRY = "bt_vendor_selected_entry"
KEY_VENDOR_DRAFT_SUBJECT = "bt_vendor_draft_subject"
KEY_VENDOR_DRAFT_BODY = "bt_vendor_draft_body"
KEY_VENDOR_NONCE = "bt_vendor_nonce"


@dataclass(frozen=True)
class ServiceBundle:
    """Initialized backend services bound strictly to the active runtime mode."""

    search: Optional[SearchService] = None
    evidence: Optional[EvidenceService] = None
    export: Optional[ExportService] = None
    analytics: Optional[AnalyticsService] = None
    pipeline_health: Optional[PipelineHealthService] = None
    cache_repo: Optional[CachedDatabricksRepository] = None
    init_error: Optional[str] = None

    @property
    def is_available(self) -> bool:
        return self.init_error is None and self.search is not None


def _safe_init_error(exc: Exception) -> str:
    if isinstance(exc, RepositoryConfigError):
        return str(exc)
    if isinstance(exc, RepositoryError):
        return str(exc)
    return "The configured data backend could not be initialized."


def _get_or_create_shared_databricks_repo() -> CachedDatabricksRepository:
    settings = settings_from_env()
    key = (
        settings.host,
        settings.http_path,
        settings.auth_type,
        settings.catalog,
        settings.schema_silver,
        settings.schema_gold,
    )
    with _REPO_POOL_LOCK:
        cached = _SHARED_DATABRICKS_REPOS.get(key)
        if cached is None:
            inner = DatabricksRepository(settings, reuse_connection=True)
            cached = CachedDatabricksRepository(inner)
            _SHARED_DATABRICKS_REPOS[key] = cached
        return cached


def build_service_bundle(config: AppConfig) -> ServiceBundle:
    """Create all services strictly bound to `config.mode` without silent fallback."""
    try:
        if config.mode is AppMode.DATABRICKS:
            cache_repo = _get_or_create_shared_databricks_repo()
            search = SearchService(cache_repo, data_mode=AppMode.DATABRICKS)
            evidence = EvidenceService(cache_repo, data_mode=AppMode.DATABRICKS)
            export = ExportService(search)
            analytics = AnalyticsService(cache_repo, data_mode=AppMode.DATABRICKS)
            pipeline_health = PipelineHealthService(cache_repo, data_mode=AppMode.DATABRICKS)
            return ServiceBundle(
                search=search,
                evidence=evidence,
                export=export,
                analytics=analytics,
                pipeline_health=pipeline_health,
                cache_repo=cache_repo,
            )

        search = create_search_service(config)
        evidence = create_evidence_service(config)
        export = create_export_service(config)
        analytics = create_analytics_service(config)
        pipeline_health = create_pipeline_health_service(config)
        return ServiceBundle(
            search=search,
            evidence=evidence,
            export=export,
            analytics=analytics,
            pipeline_health=pipeline_health,
        )
    except (RepositoryConfigError, RepositoryError, ValueError) as exc:
        return ServiceBundle(init_error=_safe_init_error(exc))


def init_session_state() -> None:
    """Initialize only minimal required session-state defaults."""
    pending_nav = st.session_state.pop(KEY_PENDING_NAV, None)
    if pending_nav in NAV_SECTIONS:
        st.session_state[KEY_NAV] = pending_nav
        st.session_state[KEY_VIEW_MODE] = "dashboard"
    if KEY_VIEW_MODE not in st.session_state:
        # Preserve direct dashboard entry when a caller/test explicitly pre-sets KEY_NAV.
        st.session_state[KEY_VIEW_MODE] = (
            "dashboard" if st.session_state.get(KEY_NAV) in NAV_SECTIONS else "landing"
        )
    if st.session_state.get(KEY_NAV) not in NAV_SECTIONS:
        st.session_state[KEY_NAV] = NAV_OVERVIEW
    st.session_state.setdefault(KEY_SELECTED_DOC_ID, None)
    st.session_state.setdefault(KEY_SELECTED_PAGE_NUM, 1)
    st.session_state.setdefault(KEY_SELECTED_BATCH_ID, None)
    st.session_state.setdefault(KEY_EVIDENCE_MODE, "document")
    st.session_state.setdefault(KEY_DOC_OFFSET, 0)
    st.session_state.setdefault(KEY_DOC_SUBMITTED, False)
    st.session_state.setdefault(KEY_BATCH_OFFSET, 0)
    st.session_state.setdefault(KEY_BATCH_SUBMITTED, False)
    st.session_state.setdefault(KEY_BILL_UPLOADER_NONCE, 0)
    st.session_state.setdefault(KEY_SCAN_NONCE, 0)
    st.session_state.setdefault(KEY_CHAT_HISTORY, [])
    st.session_state.setdefault(KEY_VENDOR_NONCE, 0)


def clear_chat_history() -> None:
    """Clear ephemeral session-only chat history."""
    st.session_state[KEY_CHAT_HISTORY] = []


def clear_vendor_notification_state(*, reset_nonce: bool = True) -> None:
    """Clear ephemeral session-only vendor notification draft state."""
    for key in (
        KEY_VENDOR_SELECTED_ENTRY,
        KEY_VENDOR_DRAFT_SUBJECT,
        KEY_VENDOR_DRAFT_BODY,
        "bt_vendor_show_copy_block",
    ):
        st.session_state.pop(key, None)
    if reset_nonce:
        st.session_state[KEY_VENDOR_NONCE] = int(
            st.session_state.get(KEY_VENDOR_NONCE, 0)
        ) + 1


def clear_camera_scan_state(*, reset_inputs: bool = True) -> None:
    """Clear ephemeral in-memory camera capture, OCR, and verification state."""
    for key in (
        KEY_SCAN_SIG,
        KEY_SCAN_EXTRACTION,
        KEY_SCAN_VERIFICATION,
    ):
        st.session_state.pop(key, None)
    if reset_inputs:
        st.session_state[KEY_SCAN_NONCE] = int(
            st.session_state.get(KEY_SCAN_NONCE, 0)
        ) + 1


def clear_bill_upload_state(*, reset_uploader: bool = True) -> None:
    """Clear ephemeral in-memory bill extraction, review, and verification state."""
    for key in (
        KEY_BILL_UPLOAD_SIG,
        KEY_BILL_EXTRACTION,
        KEY_BILL_PARSED,
        KEY_BILL_REVIEW_SIG,
        KEY_BILL_VERIFICATION,
    ):
        st.session_state.pop(key, None)
    if reset_uploader:
        st.session_state[KEY_BILL_UPLOADER_NONCE] = int(
            st.session_state.get(KEY_BILL_UPLOADER_NONCE, 0)
        ) + 1


def navigate_to(section: str) -> None:
    """Navigate cleanly to one of the seven supported dashboard sections."""
    if section not in NAV_SECTIONS:
        return
    st.session_state[KEY_VIEW_MODE] = "dashboard"
    st.session_state[KEY_NAV] = section


def enter_dashboard(section: str = NAV_OVERVIEW) -> None:
    """Transition from the public landing page into the BatchTrace dashboard."""
    target = section if section in NAV_SECTIONS else NAV_OVERVIEW
    st.session_state[KEY_VIEW_MODE] = "dashboard"
    st.session_state[KEY_NAV] = target


def return_to_landing() -> None:
    """Return from the dashboard to the public landing page."""
    st.session_state[KEY_VIEW_MODE] = "landing"


def open_document_evidence(document_id: str, page_number: int = 1) -> None:
    """Select a document and jump to Document Details / Evidence."""
    st.session_state[KEY_SELECTED_DOC_ID] = document_id.strip() if document_id else None
    st.session_state[KEY_SELECTED_PAGE_NUM] = max(1, int(page_number))
    st.session_state[KEY_SELECTED_BATCH_ID] = None
    st.session_state[KEY_EVIDENCE_MODE] = "document"
    st.session_state[KEY_NAV] = NAV_EVIDENCE


def open_batch_evidence(batch_record_id: str, document_id: Optional[str] = None, page_number: int = 1) -> None:
    """Select a unique batch record and jump to Document Details / Evidence."""
    st.session_state[KEY_SELECTED_BATCH_ID] = batch_record_id.strip() if batch_record_id else None
    if document_id:
        st.session_state[KEY_SELECTED_DOC_ID] = document_id.strip()
    st.session_state[KEY_SELECTED_PAGE_NUM] = max(1, int(page_number))
    st.session_state[KEY_EVIDENCE_MODE] = "batch"
    st.session_state[KEY_NAV] = NAV_EVIDENCE


def open_batch_search(
    *,
    batch_query: str = "",
    document_id: str = "",
) -> None:
    """Jump to Batch Search with an explicit batch query or source document filter."""
    st.session_state[KEY_BATCH_QUERY] = batch_query.strip() if batch_query else ""
    st.session_state[KEY_BATCH_DOC_ID] = document_id.strip() if document_id else ""
    st.session_state[KEY_BATCH_PRODUCT] = ""
    st.session_state[KEY_BATCH_MFG] = ""
    st.session_state[KEY_BATCH_LAB] = ""
    st.session_state[KEY_BATCH_MONTH] = ""
    st.session_state[KEY_BATCH_LIST_TYPE] = ""
    st.session_state[KEY_BATCH_SORT] = "relevance"
    st.session_state[KEY_BATCH_OFFSET] = 0
    st.session_state[KEY_BATCH_SUBMITTED] = bool(
        st.session_state[KEY_BATCH_QUERY] or st.session_state[KEY_BATCH_DOC_ID]
    )
    st.session_state[KEY_BATCH_FILTER_SIG] = None
    st.session_state[KEY_SELECTED_BATCH_ID] = None
    st.session_state.pop("bt_batch_csv_payload", None)
    st.session_state.pop("bt_batch_csv_note", None)
    st.session_state[KEY_PENDING_NAV] = NAV_BATCHES


def reset_document_filters() -> None:
    """Clear Document Explorer filters, pagination, and dependent selection state."""
    for key in (
        KEY_DOC_QUERY,
        KEY_DOC_AGENCY,
        KEY_DOC_CATEGORY,
        KEY_DOC_SOURCE,
        KEY_DOC_FROM,
        KEY_DOC_TO,
        KEY_DOC_FILTER_SIG,
    ):
        st.session_state[key] = None if key in (KEY_DOC_FROM, KEY_DOC_TO) else ""
    st.session_state[KEY_DOC_EXT_STATUS] = "Any"
    st.session_state[KEY_DOC_STATUS] = "Any"
    st.session_state[KEY_DOC_SORT] = "document_id"
    st.session_state[KEY_DOC_OFFSET] = 0
    st.session_state[KEY_DOC_SUBMITTED] = False
    st.session_state[KEY_SELECTED_DOC_ID] = None
    st.session_state[KEY_SELECTED_PAGE_NUM] = 1
    st.session_state.pop("bt_doc_csv_payload", None)
    st.session_state.pop("bt_doc_csv_note", None)


def reset_batch_filters() -> None:
    """Clear Batch Search filters, pagination, and dependent selection state."""
    for key in (
        KEY_BATCH_QUERY,
        KEY_BATCH_PRODUCT,
        KEY_BATCH_MFG,
        KEY_BATCH_LAB,
        KEY_BATCH_MONTH,
        KEY_BATCH_LIST_TYPE,
        KEY_BATCH_DOC_ID,
        KEY_BATCH_FILTER_SIG,
    ):
        st.session_state[key] = ""
    st.session_state[KEY_BATCH_SORT] = "relevance"
    st.session_state[KEY_BATCH_OFFSET] = 0
    st.session_state[KEY_BATCH_SUBMITTED] = False
    st.session_state[KEY_SELECTED_BATCH_ID] = None
    st.session_state.pop("bt_batch_csv_payload", None)
    st.session_state.pop("bt_batch_csv_note", None)


def prune_selected_document(valid_doc_ids: set[str]) -> bool:
    """Clear a stale selected document ID if it is no longer present in the result set.

    Returns True when a stale selection was cleared.
    """
    current = st.session_state.get(KEY_SELECTED_DOC_ID)
    if current and st.session_state.get(KEY_EVIDENCE_MODE) == "document" and current not in valid_doc_ids:
        st.session_state[KEY_SELECTED_DOC_ID] = None
        st.session_state[KEY_SELECTED_PAGE_NUM] = 1
        return True
    return False


def prune_selected_batch(valid_batch_ids: set[str]) -> bool:
    """Clear a stale selected batch record ID if it is no longer in the result set.

    Returns True when a stale selection was cleared.
    """
    current = st.session_state.get(KEY_SELECTED_BATCH_ID)
    if current and current not in valid_batch_ids:
        st.session_state[KEY_SELECTED_BATCH_ID] = None
        return True
    return False
