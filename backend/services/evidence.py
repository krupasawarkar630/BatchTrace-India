"""Evidence retrieval and document-details service for BatchTrace India.

Retrieves document metadata, exact 1-based page-level extracted text, and
batch-level evidence linked by unique `batch_record_id` (never batch number alone).

Safety & provenance rules:
- Missing optional fields remain explicitly `None` — never fabricated.
- Missing documents, batches, or pages return explicit unavailable results
  with reasons — never substitutes another page or invents text.
- Distinguishes machine-extracted text from original source PDF content.
- Validates source URLs (`http://` / `https://` only); rejects `javascript:`,
  `data:`, `file:`, `ftp:`, and whitespace-containing URLs.
- Strictly separates DEMO and DATABRICKS modes with zero silent fallback.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlparse

from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import (
    BatchSearchItem,
    DocumentSummary,
    PageEvidence,
    PaginationParams,
)
from backend.repositories.databricks import DatabricksRepository, settings_from_env
from backend.repositories.demo import DEMO_DATA_NOTICE, DemoBatchTraceRepository
from backend.repositories.exceptions import RepositoryConfigError
from backend.services.search import INDEXED_SOURCE_NOTICE

EXTRACTED_TEXT_DISCLAIMER = (
    "Machine-extracted text may contain OCR, layout, or table-parsing errors. "
    "It is NOT a verified verbatim quotation from the original PDF — verify "
    "important details against the linked source document when available."
)

_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})


class SourceLinkStatus(str, Enum):
    """Explicit validation state for an original document source URL."""

    VALID = "VALID"
    MISSING = "MISSING"
    INVALID = "INVALID"


@dataclass(frozen=True)
class SourceLinkInfo:
    """Validated source link preserving distinction between missing and invalid URLs."""

    url: Optional[str]
    status: SourceLinkStatus
    reason: Optional[str] = None
    is_official_source_confirmed: bool = False


def validate_source_url(
    raw_url: Optional[str],
    *,
    agency: Optional[str] = None,
    verified_official_hosts: Optional[frozenset[str]] = None,
) -> SourceLinkInfo:
    """Validate a source URL strictly without inventing replacement URLs.

    Unsafe schemes (`javascript:`, `data:`, `file:`, etc.), embedded userinfo
    (`user:pass@host`), whitespace, and control characters return `status=INVALID`
    with `url=None`. `is_official_source_confirmed` defaults to `False` and is
    set `True` ONLY when the normalized hostname exactly matches an entry in an
    explicitly supplied `verified_official_hosts` register (never inferred from
    `agency` metadata or URL prefixes; `example.invalid` and its subdomains are
    always unverified).
    """
    del agency  # Agency text alone never establishes official URL ownership.
    if raw_url is None or not raw_url.strip():
        return SourceLinkInfo(
            url=None,
            status=SourceLinkStatus.MISSING,
            reason="No source URL is recorded for this document.",
            is_official_source_confirmed=False,
        )
    cleaned = raw_url.strip()
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return SourceLinkInfo(
            url=None,
            status=SourceLinkStatus.INVALID,
            reason="Recorded source URL contains whitespace or control characters.",
            is_official_source_confirmed=False,
        )
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_URL_SCHEMES or not parsed.netloc or not parsed.hostname:
        return SourceLinkInfo(
            url=None,
            status=SourceLinkStatus.INVALID,
            reason=f"Unsupported or invalid source URL scheme '{scheme or 'missing'}'. Only http/https are allowed.",
            is_official_source_confirmed=False,
        )
    if parsed.username is not None or parsed.password is not None:
        return SourceLinkInfo(
            url=None,
            status=SourceLinkStatus.INVALID,
            reason="Recorded source URL must not contain embedded username or password credentials.",
            is_official_source_confirmed=False,
        )
    host = parsed.hostname.strip().lower().rstrip(".")
    is_reserved_demo = host == "example.invalid" or host.endswith(".example.invalid")
    confirmed = False
    if verified_official_hosts and not is_reserved_demo:
        normalized_register = {
            h.strip().lower().rstrip(".") for h in verified_official_hosts if h and h.strip()
        }
        confirmed = host in normalized_register
    return SourceLinkInfo(
        url=cleaned,
        status=SourceLinkStatus.VALID,
        reason=None,
        is_official_source_confirmed=confirmed,
    )


def _require_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RepositoryConfigError(f"'{field_name}' must be a non-empty string.")
    return value.strip()


def _require_page_number(page_number: int) -> int:
    if isinstance(page_number, bool) or not isinstance(page_number, int) or page_number < 1:
        raise RepositoryConfigError("'page_number' must be a positive integer >= 1.")
    return page_number


@dataclass(frozen=True)
class DocumentDetailsResult:
    """Detailed document metadata with validated source link and provenance."""

    found: bool
    document_id: str
    document: Optional[DocumentSummary]
    source_link: Optional[SourceLinkInfo]
    data_mode: str
    is_synthetic: bool
    indexed_scope_notice: str
    demo_notice: Optional[str] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class PageEvidenceResult:
    """Exact 1-based page-level extracted text evidence result."""

    available: bool
    document_id: str
    page_number: int
    page: Optional[PageEvidence]
    source_link: Optional[SourceLinkInfo]
    original_filename: Optional[str]
    is_source_quotation: bool
    extracted_text_disclaimer: str
    data_mode: str
    is_synthetic: bool
    indexed_scope_notice: str
    demo_notice: Optional[str] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class BatchEvidenceResult:
    """Batch-level evidence resolved by unique `batch_record_id` + exact page."""

    available: bool
    batch_record_id: str
    batch: Optional[BatchSearchItem]
    document: Optional[DocumentSummary]
    page_available: bool
    page: Optional[PageEvidence]
    source_link: Optional[SourceLinkInfo]
    extracted_text_disclaimer: str
    data_mode: str
    is_synthetic: bool
    indexed_scope_notice: str
    demo_notice: Optional[str] = None
    reason: Optional[str] = None
    page_reason: Optional[str] = None


class EvidenceService:
    """Application evidence service delegating to DEMO or DATABRICKS repository."""

    def __init__(self, repository: Any, *, data_mode: AppMode) -> None:
        if not isinstance(data_mode, AppMode):
            raise RepositoryConfigError("data_mode must be an AppMode value.")
        self._repository = repository
        self._data_mode = data_mode

    @property
    def data_mode(self) -> AppMode:
        return self._data_mode

    def _demo_notice(self, is_synthetic: bool) -> Optional[str]:
        if self._data_mode is AppMode.DEMO or is_synthetic:
            return DEMO_DATA_NOTICE
        return None

    def get_document_details(self, document_id: str) -> DocumentDetailsResult:
        doc_id = _require_non_empty(document_id, "document_id")
        detail = self._repository.get_document_detail(doc_id)
        if detail is None:
            return DocumentDetailsResult(
                found=False,
                document_id=doc_id,
                document=None,
                source_link=None,
                data_mode=self._data_mode.value,
                is_synthetic=(self._data_mode is AppMode.DEMO),
                indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                demo_notice=self._demo_notice(False),
                reason=f"Document '{doc_id}' was not found in the indexed repository.",
            )
        doc = detail.summary
        link = validate_source_url(doc.source_url, agency=doc.agency)
        return DocumentDetailsResult(
            found=True,
            document_id=doc.document_id,
            document=doc,
            source_link=link,
            data_mode=self._data_mode.value,
            is_synthetic=doc.is_synthetic,
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            demo_notice=self._demo_notice(doc.is_synthetic),
        )

    def get_page_evidence(
        self,
        document_id: str,
        page_number: int,
    ) -> PageEvidenceResult:
        doc_id = _require_non_empty(document_id, "document_id")
        valid_page = _require_page_number(page_number)

        detail = self._repository.get_document_detail(doc_id)
        if detail is None:
            return PageEvidenceResult(
                available=False,
                document_id=doc_id,
                page_number=valid_page,
                page=None,
                source_link=None,
                original_filename=None,
                is_source_quotation=False,
                extracted_text_disclaimer=EXTRACTED_TEXT_DISCLAIMER,
                data_mode=self._data_mode.value,
                is_synthetic=(self._data_mode is AppMode.DEMO),
                indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                demo_notice=self._demo_notice(False),
                reason=f"Document '{doc_id}' was not found in the indexed repository.",
            )

        doc = detail.summary
        link = validate_source_url(doc.source_url, agency=doc.agency)
        page_res = self._repository.get_page_evidence(
            doc.document_id,
            page_number=valid_page,
            pagination=PaginationParams(limit=1, offset=0),
        )
        if not page_res.items:
            return PageEvidenceResult(
                available=False,
                document_id=doc.document_id,
                page_number=valid_page,
                page=None,
                source_link=link,
                original_filename=doc.original_filename,
                is_source_quotation=False,
                extracted_text_disclaimer=EXTRACTED_TEXT_DISCLAIMER,
                data_mode=self._data_mode.value,
                is_synthetic=doc.is_synthetic,
                indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                demo_notice=self._demo_notice(doc.is_synthetic),
                reason=(
                    f"Page {valid_page} is not available in the indexed evidence for "
                    f"document '{doc.document_id}'."
                ),
            )

        page = page_res.items[0]
        if page.page_number != valid_page:
            return PageEvidenceResult(
                available=False,
                document_id=doc.document_id,
                page_number=valid_page,
                page=None,
                source_link=link,
                original_filename=doc.original_filename,
                is_source_quotation=False,
                extracted_text_disclaimer=EXTRACTED_TEXT_DISCLAIMER,
                data_mode=self._data_mode.value,
                is_synthetic=doc.is_synthetic,
                indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                demo_notice=self._demo_notice(doc.is_synthetic),
                reason=f"Exact requested page {valid_page} could not be confirmed.",
            )

        return PageEvidenceResult(
            available=True,
            document_id=doc.document_id,
            page_number=page.page_number,
            page=page,
            source_link=link,
            original_filename=doc.original_filename,
            is_source_quotation=False,
            extracted_text_disclaimer=EXTRACTED_TEXT_DISCLAIMER,
            data_mode=self._data_mode.value,
            is_synthetic=(doc.is_synthetic or page.is_synthetic),
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            demo_notice=self._demo_notice(doc.is_synthetic or page.is_synthetic),
        )

    def get_batch_evidence(self, batch_record_id: str) -> BatchEvidenceResult:
        record_id = _require_non_empty(batch_record_id, "batch_record_id")
        batch = self._repository.get_batch_record(record_id)
        if batch is None:
            return BatchEvidenceResult(
                available=False,
                batch_record_id=record_id,
                batch=None,
                document=None,
                page_available=False,
                page=None,
                source_link=None,
                extracted_text_disclaimer=EXTRACTED_TEXT_DISCLAIMER,
                data_mode=self._data_mode.value,
                is_synthetic=(self._data_mode is AppMode.DEMO),
                indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                demo_notice=self._demo_notice(False),
                reason=f"Batch record '{record_id}' was not found in the indexed repository.",
            )

        detail = self._repository.get_document_detail(batch.document_id) if batch.document_id else None
        doc = detail.summary if detail else None
        raw_url = doc.source_url if doc else batch.source_url
        agency = doc.agency if doc else batch.document_agency
        link = validate_source_url(raw_url, agency=agency)

        if not isinstance(batch.page_number, int) or isinstance(batch.page_number, bool) or batch.page_number < 1:
            return BatchEvidenceResult(
                available=True,
                batch_record_id=batch.batch_record_id,
                batch=batch,
                document=doc,
                page_available=False,
                page=None,
                source_link=link,
                extracted_text_disclaimer=EXTRACTED_TEXT_DISCLAIMER,
                data_mode=self._data_mode.value,
                is_synthetic=batch.is_synthetic,
                indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                demo_notice=self._demo_notice(batch.is_synthetic),
                page_reason="Batch record does not contain a valid 1-based page reference.",
            )

        page_res = self._repository.get_page_evidence(
            batch.document_id,
            page_number=batch.page_number,
            pagination=PaginationParams(limit=1, offset=0),
        )
        matched_page = (
            page_res.items[0]
            if page_res.items and page_res.items[0].page_number == batch.page_number
            else None
        )
        is_syn = bool(batch.is_synthetic or (doc and doc.is_synthetic) or (matched_page and matched_page.is_synthetic))
        return BatchEvidenceResult(
            available=True,
            batch_record_id=batch.batch_record_id,
            batch=batch,
            document=doc,
            page_available=(matched_page is not None),
            page=matched_page,
            source_link=link,
            extracted_text_disclaimer=EXTRACTED_TEXT_DISCLAIMER,
            data_mode=self._data_mode.value,
            is_synthetic=is_syn,
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            demo_notice=self._demo_notice(is_syn),
            page_reason=(
                None
                if matched_page is not None
                else f"Page {batch.page_number} is not available in indexed evidence for document '{batch.document_id}'."
            ),
        )


def create_evidence_service(
    config: AppConfig,
    *,
    env: Optional[Mapping[str, str]] = None,
    load_dotenv: bool = True,
    connect_fn: Optional[Callable[..., Any]] = None,
) -> EvidenceService:
    """Create an EvidenceService strictly bound to `config.mode` (no silent fallback)."""
    if config.mode is AppMode.DEMO:
        return EvidenceService(DemoBatchTraceRepository(), data_mode=AppMode.DEMO)

    if config.mode is AppMode.DATABRICKS:
        settings = settings_from_env(env, load_dotenv=load_dotenv)
        repo = DatabricksRepository(
            settings,
            env=env,
            load_dotenv=load_dotenv,
            connect_fn=connect_fn,
        )
        return EvidenceService(repo, data_mode=AppMode.DATABRICKS)

    raise RepositoryConfigError(f"Unsupported runtime mode: {config.mode!r}.")


__all__ = [
    "BatchEvidenceResult",
    "DocumentDetailsResult",
    "EXTRACTED_TEXT_DISCLAIMER",
    "EvidenceService",
    "PageEvidenceResult",
    "SourceLinkInfo",
    "SourceLinkStatus",
    "create_evidence_service",
    "validate_source_url",
]
