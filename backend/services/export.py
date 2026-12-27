"""Safe, bounded CSV export service for filtered BatchTrace India search results.

Reuses Prompt 13 `SearchService` directly (never reimplements filtering).
Serializes strictly via Python's stdlib `csv` module (UTF-8) and neutralizes
spreadsheet formula injection on both headers and data cells without mutating
stored repository values.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
import io
from typing import Any, Callable, Iterable, Mapping, Optional

from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import MAX_PAGE_SIZE, PaginationParams
from backend.repositories.exceptions import RepositoryConfigError
from backend.services.search import (
    BatchSearchFilters,
    DocumentSearchFilters,
    INDEXED_SOURCE_NOTICE,
    SearchService,
    create_search_service,
)
from backend.repositories.demo import DEMO_DATA_NOTICE

DEFAULT_MAX_EXPORT_ROWS = 500
HARD_MAX_EXPORT_ROWS = 5000

_FORMULA_PREFIX_CHARS = ("=", "+", "-", "@", "\t", "\r")
_FORMULA_AFTER_WS_CHARS = ("=", "+", "-", "@")

DOCUMENT_EXPORT_COLUMNS: tuple[str, ...] = (
    "data_mode",
    "is_synthetic",
    "document_id",
    "source_document_id",
    "source_id",
    "title",
    "agency",
    "category",
    "publication_date",
    "source_url",
    "retrieved_at",
    "original_filename",
    "file_hash",
    "file_type",
    "extraction_status",
    "document_status",
    "page_count",
    "batch_record_count",
    "text_snippet",
    "snippet_source_page",
    "content_origin",
    "data_freshness_at",
)

BATCH_EXPORT_COLUMNS: tuple[str, ...] = (
    "data_mode",
    "is_synthetic",
    "batch_record_id",
    "product_name",
    "batch_number_original",
    "batch_number_normalized",
    "manufacturer",
    "manufacturing_date",
    "expiry_date",
    "failure_reason",
    "reporting_lab",
    "alert_month",
    "list_type",
    "document_id",
    "original_document_id",
    "source_id",
    "source_url",
    "original_filename",
    "document_title",
    "document_agency",
    "page_number",
    "continued_on_pages",
    "extraction_status",
    "original_extracted_row",
    "content_origin",
    "data_freshness_at",
    "match_rank",
)


def _first_effective_char(text: str) -> str:
    """Return the first character after skipping whitespace, BOM, and control chars."""
    for ch in text:
        if ch.isspace() or ch == "\ufeff" or ord(ch) < 32 or ord(ch) == 127:
            continue
        return ch
    return ""


def sanitize_csv_cell(value: Any) -> str:
    """Serialize a cell value safely and neutralize spreadsheet formula injection.

    Prefixes a single quote (`'`) when a cell starts with `=`, `+`, `-`, `@`,
    tab (`\\t`), carriage return (`\\r`), or any combination of leading
    whitespace, Unicode BOM (`\\ufeff`), and ASCII control characters followed by
    `=`, `+`, `-`, or `@`. Leaves stored database values untouched.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        text = "true" if value else "false"
    else:
        text = str(value)

    if not text:
        return ""
    if text[0] in _FORMULA_PREFIX_CHARS:
        return f"'{text}"
    first_eff = _first_effective_char(text)
    if first_eff in _FORMULA_AFTER_WS_CHARS:
        return f"'{text}"
    return text


def _validate_max_rows(max_rows: Optional[int]) -> int:
    limit = DEFAULT_MAX_EXPORT_ROWS if max_rows is None else max_rows
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not (1 <= limit <= HARD_MAX_EXPORT_ROWS)
    ):
        raise RepositoryConfigError(
            f"'max_rows' must be an integer between 1 and {HARD_MAX_EXPORT_ROWS}."
        )
    return limit


def _render_csv(columns: tuple[str, ...], rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, dialect="excel", lineterminator="\n")
    writer.writerow([sanitize_csv_cell(col) for col in columns])
    for row in rows:
        writer.writerow([sanitize_csv_cell(row.get(col)) for col in columns])
    return buf.getvalue()


@dataclass(frozen=True)
class CsvExportResult:
    """Deterministic UTF-8 CSV export payload with explicit truncation metadata."""

    csv_content: str
    columns: tuple[str, ...]
    exported_count: int
    total_matching_count: int
    max_rows: int
    truncated: bool
    query_executed: bool
    data_mode: str
    contains_synthetic: bool
    indexed_scope_notice: str
    demo_notice: Optional[str] = None
    status_message: Optional[str] = None


class ExportService:
    """Exports filtered search results strictly through `SearchService`."""

    def __init__(
        self,
        search_service: SearchService,
        *,
        default_max_rows: int = DEFAULT_MAX_EXPORT_ROWS,
    ) -> None:
        self._search_service = search_service
        self._default_max_rows = _validate_max_rows(default_max_rows)

    def export_documents(
        self,
        filters: Optional[DocumentSearchFilters] = None,
        *,
        max_rows: Optional[int] = None,
        selected_document_ids: Optional[Iterable[str]] = None,
    ) -> CsvExportResult:
        limit = _validate_max_rows(max_rows if max_rows is not None else self._default_max_rows)
        selected = (
            {s.strip() for s in selected_document_ids if isinstance(s, str) and s.strip()}
            if selected_document_ids is not None
            else None
        )

        collected = []
        offset = 0
        total_matching = 0
        query_executed = False
        status_msg: Optional[str] = None
        truncated = False

        while True:
            if selected is None:
                remaining = limit - len(collected)
                if remaining <= 0:
                    break
                page_size = min(MAX_PAGE_SIZE, remaining)
            else:
                page_size = MAX_PAGE_SIZE

            page_res = self._search_service.search_documents(
                filters,
                pagination=PaginationParams(limit=page_size, offset=offset),
            )
            query_executed = page_res.query_executed
            status_msg = page_res.status_message
            total_matching = page_res.total_count
            if not page_res.query_executed or not page_res.items:
                break

            for item in page_res.items:
                if selected is not None and item.document_id not in selected:
                    continue
                if len(collected) >= limit:
                    truncated = True
                    break
                collected.append(item)

            if truncated or not page_res.has_more:
                break
            if selected is not None and len(collected) == len(selected):
                break
            offset += len(page_res.items)

        if selected is None and total_matching > len(collected):
            truncated = True

        mode_str = self._search_service.data_mode.value
        contains_syn = any(item.is_synthetic for item in collected)
        rows = [
            {
                "data_mode": mode_str,
                "is_synthetic": item.is_synthetic,
                "document_id": item.document_id,
                "source_document_id": item.source_document_id,
                "source_id": item.source_id,
                "title": item.title,
                "agency": item.agency,
                "category": item.category,
                "publication_date": item.publication_date,
                "source_url": item.source_url,
                "retrieved_at": item.retrieved_at,
                "original_filename": item.original_filename,
                "file_hash": item.file_hash,
                "file_type": item.file_type,
                "extraction_status": item.extraction_status,
                "document_status": item.document_status,
                "page_count": item.page_count,
                "batch_record_count": item.batch_record_count,
                "text_snippet": item.text_snippet,
                "snippet_source_page": item.snippet_source_page,
                "content_origin": item.content_origin,
                "data_freshness_at": item.data_freshness_at,
            }
            for item in collected
        ]
        demo_notice = (
            DEMO_DATA_NOTICE
            if (self._search_service.data_mode is AppMode.DEMO or contains_syn)
            else None
        )
        if truncated:
            status_msg = (
                f"Export truncated to {len(collected)} row(s) (maximum limit: {limit}). "
                f"Total matching records: {total_matching}."
            )
        return CsvExportResult(
            csv_content=_render_csv(DOCUMENT_EXPORT_COLUMNS, rows),
            columns=DOCUMENT_EXPORT_COLUMNS,
            exported_count=len(collected),
            total_matching_count=total_matching,
            max_rows=limit,
            truncated=truncated,
            query_executed=query_executed,
            data_mode=mode_str,
            contains_synthetic=contains_syn,
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            demo_notice=demo_notice,
            status_message=status_msg,
        )

    def export_batches(
        self,
        filters: Optional[BatchSearchFilters] = None,
        *,
        max_rows: Optional[int] = None,
        selected_batch_record_ids: Optional[Iterable[str]] = None,
    ) -> CsvExportResult:
        limit = _validate_max_rows(max_rows if max_rows is not None else self._default_max_rows)
        selected = (
            {s.strip() for s in selected_batch_record_ids if isinstance(s, str) and s.strip()}
            if selected_batch_record_ids is not None
            else None
        )

        collected = []
        offset = 0
        total_matching = 0
        query_executed = False
        status_msg: Optional[str] = None
        truncated = False

        while True:
            if selected is None:
                remaining = limit - len(collected)
                if remaining <= 0:
                    break
                page_size = min(MAX_PAGE_SIZE, remaining)
            else:
                page_size = MAX_PAGE_SIZE

            page_res = self._search_service.search_batches(
                filters,
                pagination=PaginationParams(limit=page_size, offset=offset),
            )
            query_executed = page_res.query_executed
            status_msg = page_res.status_message
            total_matching = page_res.total_count
            if not page_res.query_executed or not page_res.items:
                break

            for item in page_res.items:
                if selected is not None and item.batch_record_id not in selected:
                    continue
                if len(collected) >= limit:
                    truncated = True
                    break
                collected.append(item)

            if truncated or not page_res.has_more:
                break
            if selected is not None and len(collected) == len(selected):
                break
            offset += len(page_res.items)

        if selected is None and total_matching > len(collected):
            truncated = True

        mode_str = self._search_service.data_mode.value
        contains_syn = any(item.is_synthetic for item in collected)
        rows = [
            {
                "data_mode": mode_str,
                "is_synthetic": item.is_synthetic,
                "batch_record_id": item.batch_record_id,
                "product_name": item.product_name,
                "batch_number_original": item.batch_number_original,
                "batch_number_normalized": item.batch_number_normalized,
                "manufacturer": item.manufacturer,
                "manufacturing_date": item.manufacturing_date,
                "expiry_date": item.expiry_date,
                "failure_reason": item.failure_reason,
                "reporting_lab": item.reporting_lab,
                "alert_month": item.alert_month,
                "list_type": item.list_type,
                "document_id": item.document_id,
                "original_document_id": item.original_document_id,
                "source_id": item.source_id,
                "source_url": item.source_url,
                "original_filename": item.original_filename,
                "document_title": item.document_title,
                "document_agency": item.document_agency,
                "page_number": item.page_number,
                "continued_on_pages": item.continued_on_pages,
                "extraction_status": item.extraction_status,
                "original_extracted_row": item.original_extracted_row,
                "content_origin": item.content_origin,
                "data_freshness_at": item.data_freshness_at,
                "match_rank": item.match_rank,
            }
            for item in collected
        ]
        demo_notice = (
            DEMO_DATA_NOTICE
            if (self._search_service.data_mode is AppMode.DEMO or contains_syn)
            else None
        )
        if truncated:
            status_msg = (
                f"Export truncated to {len(collected)} row(s) (maximum limit: {limit}). "
                f"Total matching records: {total_matching}."
            )
        return CsvExportResult(
            csv_content=_render_csv(BATCH_EXPORT_COLUMNS, rows),
            columns=BATCH_EXPORT_COLUMNS,
            exported_count=len(collected),
            total_matching_count=total_matching,
            max_rows=limit,
            truncated=truncated,
            query_executed=query_executed,
            data_mode=mode_str,
            contains_synthetic=contains_syn,
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            demo_notice=demo_notice,
            status_message=status_msg,
        )


def create_export_service(
    config: AppConfig,
    *,
    env: Optional[Mapping[str, str]] = None,
    load_dotenv: bool = True,
    connect_fn: Optional[Callable[..., Any]] = None,
    default_max_rows: int = DEFAULT_MAX_EXPORT_ROWS,
) -> ExportService:
    """Create an ExportService strictly bound to `config.mode` via `SearchService`."""
    search_svc = create_search_service(
        config,
        env=env,
        load_dotenv=load_dotenv,
        connect_fn=connect_fn,
    )
    return ExportService(search_svc, default_max_rows=default_max_rows)


__all__ = [
    "BATCH_EXPORT_COLUMNS",
    "CsvExportResult",
    "DEFAULT_MAX_EXPORT_ROWS",
    "DOCUMENT_EXPORT_COLUMNS",
    "ExportService",
    "HARD_MAX_EXPORT_ROWS",
    "create_export_service",
    "sanitize_csv_cell",
]
