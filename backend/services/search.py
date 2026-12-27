"""Dedicated Search Service for BatchTrace India (document & batch discovery).

Sits between Streamlit UI components and repository adapters:
    UI -> SearchService -> (DemoBatchTraceRepository | DatabricksRepository)

Safety & provenance rules:
- Explicitly separates DEMO and DATABRICKS modes; never falls back silently.
- Treats `%`, `_`, backslashes, and apostrophes as literal text (never wildcards
  or SQL syntax).
- Ranks exact normalized batch-number matches before partial matches while
  preserving original batch numbers, manufacturers, products, document IDs,
  and exact 1-based page numbers.
- Never merges distinct records based on batch number alone.
- Every result carries the indexed-source limitation notice and synthetic-data
  flag so absence of a match never implies medicine safety or approval.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, Mapping, Optional

from backend.core.config import AppConfig, AppMode
from backend.core.normalization import normalize_batch_number
from backend.repositories.contracts import (
    BatchSearchItem,
    DocumentSummary,
    PaginatedResult,
    PaginationParams,
)
from backend.repositories.databricks import DatabricksRepository, settings_from_env
from backend.repositories.demo import DEMO_DATA_NOTICE, DemoBatchTraceRepository
from backend.repositories.exceptions import RepositoryConfigError
from ingestion.sources import validate_iso_date

INDEXED_SOURCE_NOTICE = (
    "Results cover only the indexed sources and documents currently available in "
    "BatchTrace India. Absence of a result does not mean a medicine is safe, "
    "approved, or non-existent, and does not replace official regulator information."
)

DOCUMENT_SORT_OPTIONS: tuple[str, ...] = (
    "document_id",
    "publication_date_desc",
    "publication_date_asc",
    "title_asc",
)

BATCH_SORT_OPTIONS: tuple[str, ...] = (
    "relevance",
    "manufacturer_asc",
    "product_asc",
    "page_asc",
)

_ALERT_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def escape_like_pattern(value: str, escape_char: str = "\\") -> str:
    """Escape SQL LIKE wildcard characters (`%`, `_`, and escape char) literally."""
    return (
        value.replace(escape_char, escape_char + escape_char)
        .replace("%", escape_char + "%")
        .replace("_", escape_char + "_")
    )


def _clean_opt(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RepositoryConfigError("Search filter values must be strings.")
    stripped = value.strip()
    return stripped if stripped else None


def _validate_date_filter(value: Optional[str], field_name: str) -> Optional[str]:
    cleaned = _clean_opt(value)
    if cleaned is None:
        return None
    try:
        return validate_iso_date(cleaned, field_name=field_name)
    except ValueError as exc:
        raise RepositoryConfigError(str(exc)) from exc


def _validate_alert_month(value: Optional[str]) -> Optional[str]:
    cleaned = _clean_opt(value)
    if cleaned is None:
        return None
    if not _ALERT_MONTH_RE.fullmatch(cleaned):
        raise RepositoryConfigError(
            f"Invalid alert_month '{cleaned}'. Expected format YYYY-MM."
        )
    return cleaned


@dataclass(frozen=True)
class DocumentSearchFilters:
    """Validated filters for document search."""

    query: Optional[str] = None
    agency: Optional[str] = None
    category: Optional[str] = None
    source_id: Optional[str] = None
    extraction_status: Optional[str] = None
    document_status: Optional[str] = None
    published_from: Optional[str] = None
    published_to: Optional[str] = None
    sort_by: str = "document_id"

    def normalized(self) -> "DocumentSearchFilters":
        pub_from = _validate_date_filter(self.published_from, "published_from")
        pub_to = _validate_date_filter(self.published_to, "published_to")
        if pub_from and pub_to and pub_from > pub_to:
            raise RepositoryConfigError(
                "'published_from' must not be later than 'published_to'."
            )
        if self.sort_by not in DOCUMENT_SORT_OPTIONS:
            raise RepositoryConfigError(
                f"Unsupported document sort_by '{self.sort_by}'. "
                f"Allowed: {', '.join(DOCUMENT_SORT_OPTIONS)}."
            )
        return DocumentSearchFilters(
            query=_clean_opt(self.query),
            agency=_clean_opt(self.agency),
            category=_clean_opt(self.category),
            source_id=_clean_opt(self.source_id),
            extraction_status=_clean_opt(self.extraction_status),
            document_status=_clean_opt(self.document_status),
            published_from=pub_from,
            published_to=pub_to,
            sort_by=self.sort_by,
        )

    def has_any_criteria(self) -> bool:
        return any(
            (
                self.query,
                self.agency,
                self.category,
                self.source_id,
                self.extraction_status,
                self.document_status,
                self.published_from,
                self.published_to,
            )
        )


@dataclass(frozen=True)
class BatchSearchFilters:
    """Validated filters for medicine batch-level search."""

    batch_query: Optional[str] = None
    product_name: Optional[str] = None
    manufacturer: Optional[str] = None
    reporting_lab: Optional[str] = None
    alert_month: Optional[str] = None
    list_type: Optional[str] = None
    document_id: Optional[str] = None
    sort_by: str = "relevance"

    def normalized(self) -> "BatchSearchFilters":
        if self.sort_by not in BATCH_SORT_OPTIONS:
            raise RepositoryConfigError(
                f"Unsupported batch sort_by '{self.sort_by}'. "
                f"Allowed: {', '.join(BATCH_SORT_OPTIONS)}."
            )
        return BatchSearchFilters(
            batch_query=_clean_opt(self.batch_query),
            product_name=_clean_opt(self.product_name),
            manufacturer=_clean_opt(self.manufacturer),
            reporting_lab=_clean_opt(self.reporting_lab),
            alert_month=_validate_alert_month(self.alert_month),
            list_type=_clean_opt(self.list_type),
            document_id=_clean_opt(self.document_id),
            sort_by=self.sort_by,
        )

    def has_any_criteria(self) -> bool:
        return any(
            (
                self.batch_query,
                self.product_name,
                self.manufacturer,
                self.reporting_lab,
                self.alert_month,
                self.list_type,
                self.document_id,
            )
        )


@dataclass(frozen=True)
class DocumentSearchResult:
    """Search response for indexed documents with provenance & scope metadata."""

    items: tuple[DocumentSummary, ...]
    total_count: int
    limit: int
    offset: int
    has_more: bool
    query_executed: bool
    data_mode: str
    contains_synthetic: bool
    indexed_scope_notice: str
    demo_notice: Optional[str] = None
    status_message: Optional[str] = None


@dataclass(frozen=True)
class BatchSearchResult:
    """Search response for medicine batch records with exact-first priority & metadata."""

    items: tuple[BatchSearchItem, ...]
    total_count: int
    limit: int
    offset: int
    has_more: bool
    query_executed: bool
    normalized_batch_query: Optional[str]
    data_mode: str
    contains_synthetic: bool
    indexed_scope_notice: str
    demo_notice: Optional[str] = None
    status_message: Optional[str] = None


class SearchService:
    """Application search service delegating to a configured DEMO or DATABRICKS repository."""

    def __init__(
        self,
        repository: Any,
        *,
        data_mode: AppMode,
    ) -> None:
        if not isinstance(data_mode, AppMode):
            raise RepositoryConfigError("data_mode must be an AppMode value.")
        self._repository = repository
        self._data_mode = data_mode

    @property
    def data_mode(self) -> AppMode:
        return self._data_mode

    def search_documents(
        self,
        filters: Optional[DocumentSearchFilters] = None,
        *,
        pagination: Optional[PaginationParams] = None,
    ) -> DocumentSearchResult:
        """Search indexed documents safely with bounded pagination & total count."""
        page = pagination or PaginationParams()
        norm = (filters or DocumentSearchFilters()).normalized()
        demo_notice = DEMO_DATA_NOTICE if self._data_mode is AppMode.DEMO else None

        if not norm.has_any_criteria():
            return DocumentSearchResult(
                items=(),
                total_count=0,
                limit=page.limit,
                offset=page.offset,
                has_more=False,
                query_executed=False,
                data_mode=self._data_mode.value,
                contains_synthetic=(self._data_mode is AppMode.DEMO),
                indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                demo_notice=demo_notice,
                status_message=(
                    "Enter a search term or apply at least one filter to search indexed documents."
                ),
            )

        res: PaginatedResult[DocumentSummary] = self._repository.search_documents_filtered(
            query=norm.query,
            agency=norm.agency,
            category=norm.category,
            source_id=norm.source_id,
            extraction_status=norm.extraction_status,
            document_status=norm.document_status,
            published_from=norm.published_from,
            published_to=norm.published_to,
            sort_by=norm.sort_by,
            pagination=page,
        )
        contains_syn = any(item.is_synthetic for item in res.items)
        return DocumentSearchResult(
            items=res.items,
            total_count=res.total_count if res.total_count is not None else len(res.items),
            limit=res.limit,
            offset=res.offset,
            has_more=res.has_more,
            query_executed=True,
            data_mode=self._data_mode.value,
            contains_synthetic=contains_syn,
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            demo_notice=DEMO_DATA_NOTICE if (demo_notice or contains_syn) else None,
        )

    def search_batches(
        self,
        filters: Optional[BatchSearchFilters] = None,
        *,
        pagination: Optional[PaginationParams] = None,
    ) -> BatchSearchResult:
        """Search medicine batch records with exact normalized batch matching first."""
        page = pagination or PaginationParams()
        norm = (filters or BatchSearchFilters()).normalized()
        demo_notice = DEMO_DATA_NOTICE if self._data_mode is AppMode.DEMO else None

        if not norm.has_any_criteria():
            return BatchSearchResult(
                items=(),
                total_count=0,
                limit=page.limit,
                offset=page.offset,
                has_more=False,
                query_executed=False,
                normalized_batch_query=None,
                data_mode=self._data_mode.value,
                contains_synthetic=(self._data_mode is AppMode.DEMO),
                indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                demo_notice=demo_notice,
                status_message=(
                    "Enter a batch number or apply at least one filter to search indexed batch records."
                ),
            )

        norm_batch_q: Optional[str] = None
        if norm.batch_query is not None:
            norm_batch_q = normalize_batch_number(norm.batch_query)
            if norm_batch_q is None:
                return BatchSearchResult(
                    items=(),
                    total_count=0,
                    limit=page.limit,
                    offset=page.offset,
                    has_more=False,
                    query_executed=False,
                    normalized_batch_query=None,
                    data_mode=self._data_mode.value,
                    contains_synthetic=(self._data_mode is AppMode.DEMO),
                    indexed_scope_notice=INDEXED_SOURCE_NOTICE,
                    demo_notice=demo_notice,
                    status_message=(
                        f"Batch query '{norm.batch_query}' is blank or a placeholder and cannot be matched."
                    ),
                )

        res: PaginatedResult[BatchSearchItem] = self._repository.search_batches_filtered(
            batch_query=norm.batch_query,
            product_name=norm.product_name,
            manufacturer=norm.manufacturer,
            reporting_lab=norm.reporting_lab,
            alert_month=norm.alert_month,
            list_type=norm.list_type,
            document_id=norm.document_id,
            sort_by=norm.sort_by,
            pagination=page,
        )
        contains_syn = any(item.is_synthetic for item in res.items)
        return BatchSearchResult(
            items=res.items,
            total_count=res.total_count if res.total_count is not None else len(res.items),
            limit=res.limit,
            offset=res.offset,
            has_more=res.has_more,
            query_executed=True,
            normalized_batch_query=norm_batch_q,
            data_mode=self._data_mode.value,
            contains_synthetic=contains_syn,
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            demo_notice=DEMO_DATA_NOTICE if (demo_notice or contains_syn) else None,
        )


def create_search_service(
    config: AppConfig,
    *,
    env: Optional[Mapping[str, str]] = None,
    load_dotenv: bool = True,
    connect_fn: Optional[Callable[..., Any]] = None,
) -> SearchService:
    """Create a SearchService strictly bound to the configured mode (no silent fallback)."""
    if config.mode is AppMode.DEMO:
        return SearchService(DemoBatchTraceRepository(), data_mode=AppMode.DEMO)

    if config.mode is AppMode.DATABRICKS:
        settings = settings_from_env(env, load_dotenv=load_dotenv)
        repo = DatabricksRepository(
            settings,
            env=env,
            load_dotenv=load_dotenv,
            connect_fn=connect_fn,
        )
        return SearchService(repo, data_mode=AppMode.DATABRICKS)

    raise RepositoryConfigError(f"Unsupported runtime mode: {config.mode!r}.")


__all__ = [
    "BATCH_SORT_OPTIONS",
    "BatchSearchFilters",
    "BatchSearchResult",
    "DOCUMENT_SORT_OPTIONS",
    "DocumentSearchFilters",
    "DocumentSearchResult",
    "INDEXED_SOURCE_NOTICE",
    "SearchService",
    "create_search_service",
    "escape_like_pattern",
]
