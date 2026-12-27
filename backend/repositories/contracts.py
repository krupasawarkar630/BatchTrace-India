"""Typed repository contracts, pagination guards, and models for BatchTrace India."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, Optional, Protocol, TypeVar

from backend.repositories.exceptions import RepositoryConfigError

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
MAX_OFFSET = 100_000

T = TypeVar("T")


@dataclass(frozen=True)
class PaginationParams:
    """Bounded pagination parameters enforced across every list/search query."""

    limit: int = DEFAULT_PAGE_SIZE
    offset: int = 0

    def __post_init__(self) -> None:
        if (
            isinstance(self.limit, bool)
            or not isinstance(self.limit, int)
            or not (1 <= self.limit <= MAX_PAGE_SIZE)
        ):
            raise RepositoryConfigError(
                f"Pagination 'limit' must be an integer between 1 and {MAX_PAGE_SIZE}."
            )
        if (
            isinstance(self.offset, bool)
            or not isinstance(self.offset, int)
            or not (0 <= self.offset <= MAX_OFFSET)
        ):
            raise RepositoryConfigError(
                f"Pagination 'offset' must be an integer between 0 and {MAX_OFFSET}."
            )


@dataclass(frozen=True)
class PaginatedResult(Generic[T]):
    """Bounded page of repository results with explicit pagination metadata."""

    items: tuple[T, ...]
    limit: int
    offset: int
    has_more: bool
    total_count: Optional[int] = None


@dataclass(frozen=True)
class DocumentSummary:
    """Searchable Gold document row (bounded snippet only; no unlimited full text)."""

    document_id: str
    source_document_id: Optional[str]
    source_id: str
    title: Optional[str]
    agency: Optional[str]
    category: Optional[str]
    publication_date: Optional[str]
    publication_period: str
    source_url: str
    retrieved_at: str
    original_filename: str
    file_hash: str
    file_type: str
    extraction_status: str
    document_status: str
    page_count: int
    batch_record_count: int
    text_snippet: Optional[str]
    snippet_truncated: bool
    snippet_source_page: Optional[int]
    content_origin: str
    is_synthetic: bool
    data_freshness_at: Optional[str]


@dataclass(frozen=True)
class DocumentDetail:
    """Detailed document record preserving exact provenance."""

    summary: DocumentSummary


@dataclass(frozen=True)
class PageEvidence:
    """Exact 1-based page-level extracted text evidence linked to a source document."""

    page_id: str
    document_id: str
    original_document_id: str
    page_number: int
    extracted_text: str
    char_count: int
    extraction_status: str
    parser_version: str
    extracted_at: str
    content_origin: str
    is_synthetic: bool


@dataclass(frozen=True)
class BatchSearchItem:
    """Searchable medicine batch record preserving product, manufacturer, document, and page."""

    batch_record_id: str
    product_name: str
    batch_number_original: str
    batch_number_normalized: str
    manufacturer: str
    manufacturing_date: Optional[str]
    expiry_date: Optional[str]
    failure_reason: Optional[str]
    reporting_lab: Optional[str]
    alert_month: Optional[str]
    list_type: Optional[str]
    document_id: str
    original_document_id: str
    source_id: Optional[str]
    source_url: Optional[str]
    original_filename: Optional[str]
    document_title: Optional[str]
    document_agency: Optional[str]
    page_number: int
    continued_on_pages: Optional[str]
    extraction_status: str
    original_extracted_row: str
    content_origin: str
    is_synthetic: bool
    data_freshness_at: Optional[str]
    match_rank: Optional[int] = None  # 0=exact normalized match, 1=partial


@dataclass(frozen=True)
class AgencySummaryRow:
    agency: str
    time_period: str
    is_synthetic: bool
    document_count: int
    page_count: int
    batch_record_count: int
    missing_date_count: int
    content_origin: str
    data_freshness_at: Optional[str]


@dataclass(frozen=True)
class CategorySummaryRow:
    category: str
    time_period: str
    is_synthetic: bool
    document_count: int
    page_count: int
    batch_record_count: int
    missing_date_count: int
    content_origin: str
    data_freshness_at: Optional[str]


@dataclass(frozen=True)
class SourceSummaryRow:
    source_id: str
    is_synthetic: bool
    document_count: int
    page_count: int
    batch_record_count: int
    missing_date_count: int
    extraction_failure_count: int
    latest_retrieved_at: Optional[str]
    latest_publication_date: Optional[str]
    source_verification_status: Optional[str]
    content_origin: str
    data_freshness_at: Optional[str]


@dataclass(frozen=True)
class AnalyticsSnapshot:
    """Bounded summary snapshot read from Gold analytics views."""

    agency_summary: tuple[AgencySummaryRow, ...]
    category_summary: tuple[CategorySummaryRow, ...]
    source_summary: tuple[SourceSummaryRow, ...]


@dataclass(frozen=True)
class PipelineStatusRecord:
    """Truthful latest Bronze/Silver pipeline health snapshot."""

    bronze_latest_run_id: Optional[str]
    bronze_latest_ingested_at: Optional[str]
    bronze_latest_status: str
    bronze_discovered: Optional[int]
    bronze_accepted: Optional[int]
    bronze_duplicates: Optional[int]
    bronze_rejected: Optional[int]
    silver_latest_run_id: Optional[str]
    silver_latest_processed_at: Optional[str]
    silver_latest_status: str
    silver_total: Optional[int]
    silver_valid: Optional[int]
    silver_invalid: Optional[int]
    silver_duplicates: Optional[int]
    silver_missing_source_url: Optional[int]
    silver_missing_date: Optional[int]
    silver_missing_date_valid_docs: Optional[int]
    silver_extraction_failures: Optional[int]
    silver_document_extraction_failures: Optional[int]
    silver_page_extraction_failures: Optional[int]
    silver_batch_extraction_failures: Optional[int]
    silver_quarantine_count: int
    silver_latest_run_quarantine_count: Optional[int]
    silver_submitted_documents: Optional[int]
    silver_inserted_documents: Optional[int]
    silver_submitted_batches: Optional[int]
    silver_inserted_batches: Optional[int]
    data_freshness_at: Optional[str]


class BatchTraceRepository(Protocol):
    """Repository interface shared by Databricks and unit-test mock adapters."""

    def list_documents(
        self,
        *,
        pagination: Optional[PaginationParams] = None,
        source_id: Optional[str] = None,
        agency: Optional[str] = None,
        category: Optional[str] = None,
    ) -> PaginatedResult[DocumentSummary]: ...

    def get_document_detail(self, document_id: str) -> Optional[DocumentDetail]: ...

    def get_page_evidence(
        self,
        document_id: str,
        *,
        page_number: Optional[int] = None,
        pagination: Optional[PaginationParams] = None,
    ) -> PaginatedResult[PageEvidence]: ...

    def search_batches(
        self,
        batch_query: str,
        *,
        pagination: Optional[PaginationParams] = None,
        manufacturer: Optional[str] = None,
        product_name: Optional[str] = None,
    ) -> PaginatedResult[BatchSearchItem]: ...

    def get_analytics(self) -> AnalyticsSnapshot: ...

    def get_pipeline_status(self) -> PipelineStatusRecord: ...


__all__ = [
    "AgencySummaryRow",
    "AnalyticsSnapshot",
    "BatchSearchItem",
    "BatchTraceRepository",
    "CategorySummaryRow",
    "DEFAULT_PAGE_SIZE",
    "DocumentDetail",
    "DocumentSummary",
    "MAX_OFFSET",
    "MAX_PAGE_SIZE",
    "PageEvidence",
    "PaginatedResult",
    "PaginationParams",
    "PipelineStatusRecord",
    "SourceSummaryRow",
]
