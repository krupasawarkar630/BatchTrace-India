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

    def get_batch_record(self, batch_record_id: str) -> Optional[BatchSearchItem]:
        record_id = _require_non_empty_id(batch_record_id, "batch_record_id")
        for item in self._batches:
            if item.batch_record_id == record_id:
                return item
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

    def get_extraction_status_distributions(self) -> tuple[list[dict], list[dict]]:
        doc_counts: dict[tuple[str, bool], int] = {}
        for doc in self._documents:
            key = (doc.extraction_status or "UNKNOWN", bool(doc.is_synthetic))
            doc_counts[key] = doc_counts.get(key, 0) + 1
        batch_counts: dict[tuple[str, bool], int] = {}
        for batch in self._batches:
            key = (batch.extraction_status or "UNKNOWN", bool(batch.is_synthetic))
            batch_counts[key] = batch_counts.get(key, 0) + 1
        doc_rows = [
            {"status": status, "is_synthetic": is_syn, "record_count": count}
            for (status, is_syn), count in sorted(doc_counts.items())
        ]
        batch_rows = [
            {"status": status, "is_synthetic": is_syn, "record_count": count}
            for (status, is_syn), count in sorted(batch_counts.items())
        ]
        return doc_rows, batch_rows

    def check_warehouse_connectivity(self) -> bool:
        return False

    def check_gold_table_availability(self, view_name: str) -> str:
        mapping = {
            "document_search": bool(self._documents),
            "batch_search": bool(self._batches),
            "agency_summary": bool(self._agency_summary),
            "category_summary": bool(self._category_summary),
            "pipeline_health": self._pipeline_status.silver_latest_run_id is not None
            or self._pipeline_status.bronze_latest_run_id is not None,
            "source_summary": bool(self._source_summary),
        }
        if view_name not in mapping:
            raise RepositoryConfigError(f"Unsupported Gold view name '{view_name}'.")
        return "POPULATED" if mapping[view_name] else "EMPTY"

    def search_documents_filtered(
        self,
        *,
        query: Optional[str] = None,
        agency: Optional[str] = None,
        category: Optional[str] = None,
        source_id: Optional[str] = None,
        extraction_status: Optional[str] = None,
        document_status: Optional[str] = None,
        published_from: Optional[str] = None,
        published_to: Optional[str] = None,
        sort_by: str = "document_id",
        pagination: Optional[PaginationParams] = None,
    ) -> PaginatedResult[DocumentSummary]:
        page = pagination or PaginationParams()
        q = query.strip().lower() if query and query.strip() else None
        agency_f = agency.strip().lower() if agency and agency.strip() else None
        cat_f = category.strip().lower() if category and category.strip() else None
        src_f = source_id.strip() if source_id and source_id.strip() else None
        ext_f = extraction_status.strip().upper() if extraction_status and extraction_status.strip() else None
        doc_f = document_status.strip().upper() if document_status and document_status.strip() else None
        from_f = published_from.strip() if published_from and published_from.strip() else None
        to_f = published_to.strip() if published_to and published_to.strip() else None

        matched: list[DocumentSummary] = []
        for doc in self._documents:
            if q is not None:
                fields = (
                    doc.title or "",
                    doc.agency or "",
                    doc.category or "",
                    doc.document_id,
                    doc.source_document_id or "",
                    doc.text_snippet or "",
                )
                if not any(q in field.lower() for field in fields):
                    continue
            if agency_f and (doc.agency or "").lower() != agency_f:
                continue
            if cat_f and (doc.category or "").lower() != cat_f:
                continue
            if src_f and doc.source_id != src_f:
                continue
            if ext_f and doc.extraction_status.upper() != ext_f:
                continue
            if doc_f and doc.document_status.upper() != doc_f:
                continue
            if from_f and (doc.publication_date is None or doc.publication_date < from_f):
                continue
            if to_f and (doc.publication_date is None or doc.publication_date > to_f):
                continue
            matched.append(doc)

        if sort_by == "document_id":
            matched.sort(key=lambda d: d.document_id)
        elif sort_by == "publication_date_desc":
            matched.sort(key=lambda d: d.document_id)
            matched.sort(key=lambda d: d.publication_date or "", reverse=True)
        elif sort_by == "publication_date_asc":
            matched.sort(key=lambda d: (1 if d.publication_date is None else 0, d.publication_date or "", d.document_id))
        elif sort_by == "title_asc":
            matched.sort(key=lambda d: ((d.title or "").lower(), d.document_id))
        else:
            raise RepositoryConfigError(f"Unsupported document sort_by '{sort_by}'.")

        return _paginate(matched, page)

    def search_batches_filtered(
        self,
        *,
        batch_query: Optional[str] = None,
        product_name: Optional[str] = None,
        manufacturer: Optional[str] = None,
        reporting_lab: Optional[str] = None,
        alert_month: Optional[str] = None,
        list_type: Optional[str] = None,
        document_id: Optional[str] = None,
        sort_by: str = "relevance",
        pagination: Optional[PaginationParams] = None,
    ) -> PaginatedResult[BatchSearchItem]:
        page = pagination or PaginationParams()
        norm_query: Optional[str] = None
        if batch_query is not None and batch_query.strip():
            norm_query = normalize_batch_number(batch_query)
            if norm_query is None:
                return PaginatedResult(
                    items=(),
                    limit=page.limit,
                    offset=page.offset,
                    has_more=False,
                    total_count=0,
                )

        prod_f = product_name.strip().lower() if product_name and product_name.strip() else None
        mfg_f = manufacturer.strip().lower() if manufacturer and manufacturer.strip() else None
        lab_f = reporting_lab.strip().lower() if reporting_lab and reporting_lab.strip() else None
        month_f = alert_month.strip() if alert_month and alert_month.strip() else None
        list_f = list_type.strip().upper() if list_type and list_type.strip() else None
        doc_f = document_id.strip() if document_id and document_id.strip() else None

        matched: list[BatchSearchItem] = []
        for item in self._batches:
            rank = 0
            if norm_query is not None:
                if item.batch_number_normalized == norm_query:
                    rank = 0
                elif norm_query in item.batch_number_normalized:
                    rank = 1
                else:
                    continue
            if prod_f and prod_f not in item.product_name.lower():
                continue
            if mfg_f and mfg_f not in item.manufacturer.lower():
                continue
            if lab_f and lab_f not in (item.reporting_lab or "").lower():
                continue
            if month_f and item.alert_month != month_f:
                continue
            if list_f and (item.list_type or "").upper() != list_f:
                continue
            if doc_f and item.document_id != doc_f and item.original_document_id != doc_f:
                continue
            matched.append(
                BatchSearchItem(**{**item.__dict__, "match_rank": rank})  # type: ignore[arg-type]
            )

        if sort_by == "relevance":
            matched.sort(
                key=lambda b: (
                    b.match_rank if b.match_rank is not None else 9,
                    b.manufacturer.lower(),
                    b.product_name.lower(),
                    b.document_id,
                    b.page_number,
                    b.batch_record_id,
                )
            )
        elif sort_by == "manufacturer_asc":
            matched.sort(
                key=lambda b: (
                    b.manufacturer.lower(),
                    b.product_name.lower(),
                    b.document_id,
                    b.page_number,
                    b.batch_record_id,
                )
            )
        elif sort_by == "product_asc":
            matched.sort(
                key=lambda b: (
                    b.product_name.lower(),
                    b.manufacturer.lower(),
                    b.document_id,
                    b.page_number,
                    b.batch_record_id,
                )
            )
        elif sort_by == "page_asc":
            matched.sort(
                key=lambda b: (
                    b.document_id,
                    b.page_number,
                    b.manufacturer.lower(),
                    b.product_name.lower(),
                    b.batch_record_id,
                )
            )
        else:
            raise RepositoryConfigError(f"Unsupported batch sort_by '{sort_by}'.")

        return _paginate(matched, page)


__all__ = ["MockBatchTraceRepository"]
