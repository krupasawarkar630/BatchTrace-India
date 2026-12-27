"""Canonical document, page, and medicine batch models for BatchTrace India.

Defines stable identifiers, uniqueness rules, safe conversion bridges from
Prompt 8 (`PageExtractionRecord`) and Prompt 8B (`BatchRecord`), and exact-first
then partial batch-number matching.

Missing optional metadata remains explicitly None — never fabricated.
Different manufacturers can share the same batch number; batch number alone is
never treated as a globally unique identifier.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import TYPE_CHECKING, Iterable, Optional
from urllib.parse import urlparse

from backend.core.normalization import (
    normalize_alert_month,
    normalize_batch_number,
    normalize_date,
    normalize_whitespace,
)

if TYPE_CHECKING:
    from ingestion.batch_extractor import BatchRecord as ExtractedBatchRecord
    from ingestion.pdf_extractor import PageExtractionRecord

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ALLOWED_FILE_TYPES = frozenset({"pdf", "csv", "xlsx"})


class ModelValidationError(ValueError):
    """Raised when a canonical document, page, or batch record violates invariants."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _require_non_empty(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ModelValidationError(f"Field '{field_name}' must be a non-empty string.")


def _require_http_url(url: str, field_name: str = "source_url") -> None:
    _require_non_empty(url, field_name)
    cleaned = url.strip()
    if any(ch.isspace() for ch in cleaned):
        raise ModelValidationError(f"Field '{field_name}' must not contain whitespace.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ModelValidationError(
            f"Field '{field_name}' must be a valid http:// or https:// URL."
        )


def make_page_id(document_id: str, page_number: int) -> str:
    """Build deterministic page identifier linked to document and 1-based page."""
    _require_non_empty(document_id, "document_id")
    if isinstance(page_number, bool) or not isinstance(page_number, int) or page_number < 1:
        raise ModelValidationError("page_number must be an integer >= 1.")
    return f"{document_id}_p{page_number:04d}"


@dataclass(frozen=True)
class DocumentRecord:
    """Canonical document-level metadata record (one row per accepted document)."""

    document_id: str
    source_document_id: Optional[str]
    source_id: str
    title: Optional[str]
    agency: Optional[str]
    category: Optional[str]
    publication_date: Optional[str]
    source_url: str
    retrieved_at: str
    original_filename: str
    file_hash: str
    file_type: str
    extraction_status: str
    document_status: str
    created_at: str
    updated_at: str
    publication_date_original: Optional[str] = None
    publication_date_parse_error: Optional[str] = None
    is_synthetic: bool = False
    content_origin: str = "normalized_metadata"

    def __post_init__(self) -> None:
        _require_non_empty(self.document_id, "document_id")
        _require_non_empty(self.source_id, "source_id")
        _require_http_url(self.source_url, "source_url")
        _require_non_empty(self.retrieved_at, "retrieved_at")
        _require_non_empty(self.original_filename, "original_filename")
        if not isinstance(self.file_hash, str) or not _SHA256_RE.fullmatch(self.file_hash):
            raise ModelValidationError(
                "Field 'file_hash' must be a 64-character lowercase SHA-256 hex digest."
            )
        if self.file_type not in _ALLOWED_FILE_TYPES:
            raise ModelValidationError(
                f"Field 'file_type' must be one of {sorted(_ALLOWED_FILE_TYPES)}."
            )
        _require_non_empty(self.extraction_status, "extraction_status")
        _require_non_empty(self.document_status, "document_status")
        _require_non_empty(self.created_at, "created_at")
        _require_non_empty(self.updated_at, "updated_at")


@dataclass(frozen=True)
class PageRecord:
    """Canonical page-level machine-extracted text record linked to a document."""

    page_id: str
    document_id: str
    page_number: int
    extracted_text: str
    extraction_status: str
    parser_version: str
    extracted_at: str
    content_origin: str = "machine_extracted_text"
    is_synthetic: bool = False

    def __post_init__(self) -> None:
        _require_non_empty(self.page_id, "page_id")
        _require_non_empty(self.document_id, "document_id")
        if isinstance(self.page_number, bool) or not isinstance(self.page_number, int) or self.page_number < 1:
            raise ModelValidationError("Field 'page_number' must be an integer >= 1.")
        if not isinstance(self.extracted_text, str):
            raise ModelValidationError("Field 'extracted_text' must be a string.")
        _require_non_empty(self.extraction_status, "extraction_status")
        _require_non_empty(self.parser_version, "parser_version")
        _require_non_empty(self.extracted_at, "extracted_at")


@dataclass(frozen=True)
class BatchModelRecord:
    """Canonical medicine batch-level record linked to source document and exact page.

    Never treat `batch_number_original` or `batch_number_normalized` alone as a
    globally unique identifier — different manufacturers can share a batch number.
    """

    batch_record_id: str
    product_name: Optional[str]
    batch_number_original: Optional[str]
    batch_number_normalized: Optional[str]
    manufacturer: Optional[str]
    manufacturing_date: Optional[str]
    expiry_date: Optional[str]
    failure_reason: Optional[str]
    reporting_lab: Optional[str]
    alert_month: Optional[str]
    list_type: Optional[str]
    document_id: str
    page_number: int
    extraction_status: str
    original_extracted_row: str
    created_at: str
    updated_at: str
    manufacturing_date_original: Optional[str] = None
    manufacturing_date_parse_error: Optional[str] = None
    expiry_date_original: Optional[str] = None
    expiry_date_parse_error: Optional[str] = None
    alert_month_original: Optional[str] = None
    alert_month_parse_error: Optional[str] = None
    continued_on_pages: tuple[int, ...] = ()
    quarantine_reason: Optional[str] = None
    content_origin: str = "machine_extracted_table"
    is_synthetic: bool = False

    def __post_init__(self) -> None:
        _require_non_empty(self.batch_record_id, "batch_record_id")
        _require_non_empty(self.document_id, "document_id")
        if isinstance(self.page_number, bool) or not isinstance(self.page_number, int) or self.page_number < 1:
            raise ModelValidationError("Field 'page_number' must be an integer >= 1.")
        _require_non_empty(self.extraction_status, "extraction_status")
        if not isinstance(self.original_extracted_row, str):
            raise ModelValidationError("Field 'original_extracted_row' must be a string.")
        _require_non_empty(self.created_at, "created_at")
        _require_non_empty(self.updated_at, "updated_at")
        for cont in self.continued_on_pages:
            if isinstance(cont, bool) or not isinstance(cont, int) or cont < 1:
                raise ModelValidationError("continued_on_pages entries must be integers >= 1.")


def normalize_document_metadata(
    *,
    document_id: str,
    source_id: str,
    source_url: str,
    retrieved_at: str,
    original_filename: str,
    file_hash: str,
    file_type: str,
    extraction_status: str,
    document_status: str,
    source_document_id: Optional[str] = None,
    title: Optional[str] = None,
    agency: Optional[str] = None,
    category: Optional[str] = None,
    publication_date: Optional[str] = None,
    created_at: Optional[str] = None,
    updated_at: Optional[str] = None,
    is_synthetic: bool = False,
) -> DocumentRecord:
    """Build a normalized DocumentRecord without fabricating missing optional fields."""
    now = _utc_now_iso()
    pub_res = normalize_date(publication_date)
    return DocumentRecord(
        document_id=document_id.strip(),
        source_document_id=normalize_whitespace(source_document_id),
        source_id=source_id.strip(),
        title=normalize_whitespace(title),
        agency=normalize_whitespace(agency),
        category=normalize_whitespace(category),
        publication_date=pub_res.normalized,
        publication_date_original=pub_res.original,
        publication_date_parse_error=pub_res.parse_error,
        source_url=source_url.strip(),
        retrieved_at=retrieved_at.strip(),
        original_filename=original_filename.strip(),
        file_hash=file_hash.strip().lower(),
        file_type=file_type.strip().lower(),
        extraction_status=extraction_status.strip(),
        document_status=document_status.strip(),
        created_at=(created_at or now).strip(),
        updated_at=(updated_at or now).strip(),
        is_synthetic=is_synthetic,
    )


def page_from_extraction(
    record: PageExtractionRecord,
    *,
    document_id: Optional[str] = None,
    is_synthetic: bool = False,
) -> PageRecord:
    """Convert a Prompt 8 PageExtractionRecord into a canonical PageRecord."""
    resolved_doc_id = (document_id or record.document_id or "").strip()
    if not resolved_doc_id:
        raise ModelValidationError(
            "document_id is required to convert a PageExtractionRecord into PageRecord."
        )
    page_id = record.page_id or make_page_id(resolved_doc_id, record.page_number)
    return PageRecord(
        page_id=page_id,
        document_id=resolved_doc_id,
        page_number=record.page_number,
        extracted_text=record.extracted_text,
        extraction_status=record.extraction_status,
        parser_version=record.parser_version,
        extracted_at=record.extracted_at,
        content_origin=record.content_origin,
        is_synthetic=is_synthetic,
    )


def batch_from_extracted(
    record: ExtractedBatchRecord,
    *,
    document_id: Optional[str] = None,
    created_at: Optional[str] = None,
    updated_at: Optional[str] = None,
) -> BatchModelRecord:
    """Convert a Prompt 8B BatchRecord into a canonical BatchModelRecord.

    Safely normalizes manufacturing_date, expiry_date, and alert_month while
    keeping every original string and recording any parse error without guessing.
    """
    resolved_doc_id = (document_id or record.document_id or "").strip()
    if not resolved_doc_id:
        raise ModelValidationError(
            "document_id is required to convert an ExtractedBatchRecord into BatchModelRecord."
        )
    now = _utc_now_iso()
    mfg_res = normalize_date(record.manufacturing_date)
    exp_res = normalize_date(record.expiry_date)
    alert_res = normalize_alert_month(record.alert_month)

    normalized_batch = (
        record.batch_number_normalized
        if record.batch_number_normalized is not None
        else normalize_batch_number(record.batch_number_original)
    )

    return BatchModelRecord(
        batch_record_id=record.batch_record_id,
        product_name=normalize_whitespace(record.product_name),
        batch_number_original=record.batch_number_original,
        batch_number_normalized=normalized_batch,
        manufacturer=normalize_whitespace(record.manufacturer),
        manufacturing_date=mfg_res.normalized,
        manufacturing_date_original=mfg_res.original,
        manufacturing_date_parse_error=mfg_res.parse_error,
        expiry_date=exp_res.normalized,
        expiry_date_original=exp_res.original,
        expiry_date_parse_error=exp_res.parse_error,
        failure_reason=normalize_whitespace(record.failure_reason),
        reporting_lab=normalize_whitespace(record.reporting_lab),
        alert_month=alert_res.normalized,
        alert_month_original=alert_res.original,
        alert_month_parse_error=alert_res.parse_error,
        list_type=normalize_whitespace(record.list_type),
        document_id=resolved_doc_id,
        page_number=record.page_number,
        continued_on_pages=record.continued_on_pages,
        extraction_status=record.extraction_status,
        original_extracted_row=record.raw_row_text,
        quarantine_reason=record.quarantine_reason,
        created_at=(created_at or now).strip(),
        updated_at=(updated_at or now).strip(),
        content_origin=record.content_origin,
        is_synthetic=record.is_synthetic,
    )


def validate_document_uniqueness(records: Iterable[DocumentRecord]) -> None:
    """Enforce unique `document_id` across canonical document records."""
    seen: set[str] = set()
    for rec in records:
        if rec.document_id in seen:
            raise ModelValidationError(f"Duplicate document_id: '{rec.document_id}'.")
        seen.add(rec.document_id)


def validate_page_uniqueness(records: Iterable[PageRecord]) -> None:
    """Enforce unique `page_id` and `(document_id, page_number)` across page records."""
    seen_ids: set[str] = set()
    seen_doc_pages: set[tuple[str, int]] = set()
    for rec in records:
        if rec.page_id in seen_ids:
            raise ModelValidationError(f"Duplicate page_id: '{rec.page_id}'.")
        doc_page = (rec.document_id, rec.page_number)
        if doc_page in seen_doc_pages:
            raise ModelValidationError(
                f"Duplicate (document_id, page_number): {doc_page}."
            )
        seen_ids.add(rec.page_id)
        seen_doc_pages.add(doc_page)


def validate_batch_uniqueness(records: Iterable[BatchModelRecord]) -> None:
    """Enforce unique `batch_record_id` only.

    Intentionally ALLOWS multiple records with the same `batch_number_normalized`
    because different manufacturers can share a batch number.
    """
    seen_ids: set[str] = set()
    for rec in records:
        if rec.batch_record_id in seen_ids:
            raise ModelValidationError(
                f"Duplicate batch_record_id: '{rec.batch_record_id}'."
            )
        seen_ids.add(rec.batch_record_id)


def match_batch_records(
    query: Optional[str],
    records: Iterable[BatchModelRecord],
) -> list[BatchModelRecord]:
    """Match batch records: exact normalized batch number first, then partial.

    Returns deterministic ordering across manufacturers, documents, and pages.
    Returns an empty list for blank or placeholder queries.
    """
    norm_query = normalize_batch_number(query)
    if norm_query is None:
        return []

    def _sort_key(rec: BatchModelRecord) -> tuple[str, str, str, int, str]:
        return (
            (rec.manufacturer or "").lower(),
            (rec.product_name or "").lower(),
            rec.document_id,
            rec.page_number,
            rec.batch_record_id,
        )

    exact: list[BatchModelRecord] = []
    partial: list[BatchModelRecord] = []

    for rec in records:
        norm_val = rec.batch_number_normalized
        if not norm_val:
            continue
        if norm_val == norm_query:
            exact.append(rec)
        elif norm_query in norm_val:
            partial.append(rec)

    exact.sort(key=_sort_key)
    partial.sort(key=_sort_key)
    return exact + partial
