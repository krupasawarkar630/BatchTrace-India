"""Unit-test-only in-memory repository implementing BatchTraceRepository.

WARNING: Never use this class as a silent fallback when BATCHTRACE_MODE=DATABRICKS.
"""

from __future__ import annotations

from typing import Iterable, Optional

from backend.core.normalization import normalize_batch_number
from backend.repositories.contracts import (
    AgencySummaryRow,
    AnalyticsSnapshot,
    BatchSearchItem,
    CategorySummaryRow,
    DocumentDetail,
    DocumentSummary,
    PageEvidence,
    PaginatedResult,
    PaginationParams,
    PipelineStatusRecord,
    SourceSummaryRow,
)
from backend.repositories.exceptions import RepositoryConfigError


def _require_non_empty_id(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RepositoryConfigError(f"'{field_name}' must be a non-empty string.")
    return value.strip()


def _paginate(items: list, pagination: PaginationParams) -> PaginatedResult:
    total = len(items)
    sliced = items[pagination.offset : pagination.offset + pagination.limit]
    has_more = pagination.offset + len(sliced) < total
    return PaginatedResult(
        items=tuple(sliced),
        limit=pagination.limit,
        offset=pagination.offset,
        has_more=has_more,
        total_count=total,
    )


class MockBatchTraceRepository:
    """In-memory mock repository for unit tests ONLY."""

    def __init__(
        self,
        *,
        documents: Iterable[DocumentSummary] = (),
        pages: Iterable[PageEvidence] = (),
        batches: Iterable[BatchSearchItem] = (),
        agency_summary: Iterable[AgencySummaryRow] = (),
        category_summary: Iterable[CategorySummaryRow] = (),
        source_summary: Iterable[SourceSummaryRow] = (),
        pipeline_status: Optional[PipelineStatusRecord] = None,
    ) -> None:
        self._documents = list(documents)
        self._pages = list(pages)
        self._batches = list(batches)
        self._agency_summary = tuple(agency_summary)
        self._category_summary = tuple(category_summary)
        self._source_summary = tuple(source_summary)
        self._pipeline_status = pipeline_status or PipelineStatusRecord(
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

    def list_documents(
        self,
        *,
        pagination: Optional[PaginationParams] = None,
        source_id: Optional[str] = None,
        agency: Optional[str] = None,
        category: Optional[str] = None,
    ) -> PaginatedResult[DocumentSummary]:
        page = pagination or PaginationParams()
        filtered = [
            d
            for d in self._documents
            if (source_id is None or d.source_id == source_id)
            and (agency is None or d.agency == agency)
            and (category is None or d.category == category)
        ]
        filtered.sort(key=lambda d: d.document_id)
        return _paginate(filtered, page)

    def get_document_detail(self, document_id: str) -> Optional[DocumentDetail]:
        doc_id = _require_non_empty_id(document_id, "document_id")
        for doc in self._documents:
            if doc.document_id == doc_id:
                return DocumentDetail(summary=doc)
        return None

    def get_page_evidence(
        self,
        document_id: str,
        *,
        page_number: Optional[int] = None,
        pagination: Optional[PaginationParams] = None,
    ) -> PaginatedResult[PageEvidence]:
        doc_id = _require_non_empty_id(document_id, "document_id")
        if page_number is not None and (
            isinstance(page_number, bool)
            or not isinstance(page_number, int)
            or page_number < 1
        ):
            raise RepositoryConfigError("'page_number' must be an integer >= 1.")
        page = pagination or PaginationParams()
        filtered = [
            p
            for p in self._pages
            if p.document_id == doc_id
            and (page_number is None or p.page_number == page_number)
        ]
        filtered.sort(key=lambda p: (p.page_number, p.page_id))
        return _paginate(filtered, page)

    def search_batches(
        self,
        batch_query: str,
        *,
        pagination: Optional[PaginationParams] = None,
        manufacturer: Optional[str] = None,
        product_name: Optional[str] = None,
    ) -> PaginatedResult[BatchSearchItem]:
        page = pagination or PaginationParams()
        norm_query = normalize_batch_number(batch_query)
        if norm_query is None:
            return PaginatedResult(
                items=(),
                limit=page.limit,
                offset=page.offset,
                has_more=False,
                total_count=0,
            )

        mfg_filter = manufacturer.strip().lower() if manufacturer and manufacturer.strip() else None
        prod_filter = product_name.strip().lower() if product_name and product_name.strip() else None

        ranked: list[BatchSearchItem] = []
        for item in self._batches:
            if mfg_filter and mfg_filter not in item.manufacturer.lower():
                continue
            if prod_filter and prod_filter not in item.product_name.lower():
                continue
            if item.batch_number_normalized == norm_query:
                rank = 0
            elif norm_query in item.batch_number_normalized:
                rank = 1
            else:
                continue
            ranked.append(
                BatchSearchItem(
                    **{**item.__dict__, "match_rank": rank}  # type: ignore[arg-type]
                )
            )

        ranked.sort(
            key=lambda b: (
                b.match_rank if b.match_rank is not None else 9,
                b.manufacturer.lower(),
                b.product_name.lower(),
                b.document_id,
                b.page_number,
                b.batch_record_id,
            )
        )
        return _paginate(ranked, page)

    def get_analytics(self) -> AnalyticsSnapshot:
        return AnalyticsSnapshot(
            agency_summary=self._agency_summary,
            category_summary=self._category_summary,
            source_summary=self._source_summary,
        )

    def get_pipeline_status(self) -> PipelineStatusRecord:
        return self._pipeline_status


__all__ = ["MockBatchTraceRepository"]
