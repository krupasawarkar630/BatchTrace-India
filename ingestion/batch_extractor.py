"""Medicine batch-level table extraction from permitted regulatory drug-alert PDFs.

Uses open-source `pdfplumber` to extract structured batch rows separately from
document-level metadata. Handles wrapped cells and rows continuing across pages,
preserves original batch numbers alongside normalized search values, keeps full
raw extracted row text for audit, and quarantines ambiguous or incomplete rows
without ever guessing missing values.

No OCR engine, paid API, or decryption bypass is performed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
import hashlib
from pathlib import Path
import re
from typing import Any, Optional

import pdfplumber

from ingestion.validators import DEFAULT_MAX_FILE_SIZE_BYTES, compute_sha256

PARSER_NAME = "pdfplumber"
CONTENT_ORIGIN = "machine_extracted_table"
_PDF_HEADER_SCAN_BYTES = 1024
DEFAULT_MAX_PAGES = 200
DEFAULT_MAX_TABLES_PER_PAGE = 50
DEFAULT_MAX_ROWS_PER_TABLE = 5000

_BATCH_NORM_STRIP_RE = re.compile(r"[\s\-_/.,]+")
_NON_ALNUM_RE = re.compile(r"[^A-Z0-9]")
_WHITESPACE_RE = re.compile(r"\s+")
_HEADER_CLEAN_RE = re.compile(r"[^a-z0-9]+")

_UNCLEAR_PLACEHOLDERS = frozenset(
    {
        "",
        "-",
        "--",
        "na",
        "n/a",
        "nil",
        "none",
        "null",
        "unknown",
        "not available",
        "not mentioned",
        "not known",
        "not specified",
        "tba",
        "tbd",
        "?",
    }
)

# Canonical header synonym mapping (lowercase, punctuation collapsed to single spaces).
_COLUMN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "serial_no": ("sl no", "sr no", "s no", "sno", "sl", "serial no", "serial number"),
    "product_name": (
        "name of the drug",
        "name of drug",
        "name of the product",
        "product name",
        "drug name",
        "medicine name",
        "product",
    ),
    "batch_number_original": (
        "batch no",
        "batch number",
        "batch lot no",
        "batch",
        "b no",
        "lot no",
        "lot number",
    ),
    "manufacturing_date": (
        "date of manufacture",
        "manufacturing date",
        "mfg date",
        "mfd date",
        "m d",
        "mfg",
        "mfd",
    ),
    "expiry_date": (
        "date of expiry",
        "expiry date",
        "exp date",
        "e d",
        "exp",
    ),
    "manufacturer": (
        "name and address of the manufacturer",
        "name and address of manufacturer",
        "name of the manufacturer",
        "name of manufacturer",
        "manufactured by",
        "manufacturer",
    ),
    "failure_reason": (
        "reason for declaring as not of standard quality",
        "reason for failure",
        "failure reason",
        "test failed",
        "parameter failed",
        "remarks",
        "reason",
    ),
    "reporting_lab": (
        "drawn by",
        "reporting laboratory",
        "reporting lab",
        "testing laboratory",
        "testing lab",
        "laboratory",
        "lab",
    ),
}

# Only longer multi-word or distinctive phrases are eligible for word-boundary
# fallback matching. Short tokens such as "sl", "lab", "exp", "mfg", "mfd",
# "m d", "e d", and "b no" require EXACT normalized cell equality.
_EXACT_MATCH_MAP: dict[str, str] = {
    syn: field
    for field, synonyms in _COLUMN_SYNONYMS.items()
    for syn in synonyms
}

_BOUNDARY_SYNONYMS: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    sorted(
        (
            (
                syn,
                field,
                re.compile(rf"\b{re.escape(syn)}\b"),
            )
            for field, synonyms in _COLUMN_SYNONYMS.items()
            for syn in synonyms
            if " " in syn and len(syn) >= 6
        ),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)

_MAX_HEADER_CELL_CHARS = 64
_MAX_HEADER_CELL_WORDS = 10
_MINIMUM_REQUIRED_HEADER_FIELDS = ("product_name", "batch_number_original", "manufacturer")


class BatchDocumentStatus(str, Enum):
    """Document-level batch-table extraction outcome."""

    EXTRACTED = "EXTRACTED"
    PARTIAL = "PARTIAL"
    NO_TABLES_FOUND = "NO_TABLES_FOUND"
    ENCRYPTED = "ENCRYPTED"
    CORRUPTED = "CORRUPTED"
    SKIPPED_LIMIT_EXCEEDED = "SKIPPED_LIMIT_EXCEEDED"
    FAILED = "FAILED"


class BatchRecordStatus(str, Enum):
    """Row-level extraction status."""

    ACCEPTED = "ACCEPTED"
    QUARANTINED = "QUARANTINED"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class BatchExtractionConfig:
    """Bounded resource limits for safe PDF table extraction."""

    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES
    max_pages: int = DEFAULT_MAX_PAGES
    max_tables_per_page: int = DEFAULT_MAX_TABLES_PER_PAGE
    max_rows_per_table: int = DEFAULT_MAX_ROWS_PER_TABLE

    def __post_init__(self) -> None:
        if self.max_file_size_bytes <= 0:
            raise ValueError("max_file_size_bytes must be a positive integer.")
        if self.max_pages <= 0:
            raise ValueError("max_pages must be a positive integer.")
        if self.max_tables_per_page <= 0:
            raise ValueError("max_tables_per_page must be a positive integer.")
        if self.max_rows_per_table <= 0:
            raise ValueError("max_rows_per_table must be a positive integer.")


@dataclass(frozen=True)
class BatchRecord:
    """Single machine-extracted medicine batch-level record linked to source PDF/page.

    Never treat `batch_number_original` or `batch_number_normalized` alone as a
    globally unique identifier — different manufacturers can share a batch number.
    """

    batch_record_id: str
    product_name: Optional[str]
    batch_number_original: Optional[str]
    batch_number_normalized: Optional[str]
    manufacturing_date: Optional[str]
    expiry_date: Optional[str]
    manufacturer: Optional[str]
    failure_reason: Optional[str]
    reporting_lab: Optional[str]
    alert_month: Optional[str]
    list_type: Optional[str]
    document_id: Optional[str]
    page_number: int
    continued_on_pages: tuple[int, ...]
    extraction_status: str
    quarantine_reason: Optional[str]
    raw_row_text: str
    content_origin: str
    parser_name: str
    parser_version: str
    extracted_at: str
    is_synthetic: bool


@dataclass(frozen=True)
class PageBatchCounts:
    """Row counts reported per 1-based PDF page."""

    page_number: int
    tables_found: int
    extracted_rows: int
    accepted_rows: int
    quarantined_rows: int
    rejected_rows: int
    merged_continuations: int
    error_detail: Optional[str] = None


@dataclass(frozen=True)
class BatchExtractionResult:
    """Document-level summary plus separate accepted and quarantined batch records."""

    document_id: Optional[str]
    source_id: Optional[str]
    original_filename: str
    source_url: Optional[str]
    original_pdf_path: str
    sha256_hash: Optional[str]
    file_size_bytes: int
    page_count: Optional[int]
    alert_month: Optional[str]
    list_type: Optional[str]
    extraction_status: str
    content_origin: str
    parser_name: str
    parser_version: str
    extracted_at: str
    is_synthetic: bool
    extracted_rows: int
    accepted_rows: int
    quarantined_rows: int
    rejected_rows: int
    merged_continuations: int
    page_counts: tuple[PageBatchCounts, ...]
    accepted_records: tuple[BatchRecord, ...]
    quarantined_records: tuple[BatchRecord, ...]
    error_detail: Optional[str] = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean_text(value: Any) -> Optional[str]:
    """Collapse wrapped newlines/spaces cleanly while preserving exact characters."""
    if value is None:
        return None
    text = _WHITESPACE_RE.sub(" ", str(value)).strip()
    return text if text else None


def _clean_header_token(value: Any) -> str:
    if value is None:
        return ""
    return _HEADER_CLEAN_RE.sub(" ", str(value).lower()).strip()


def _is_unclear(value: Optional[str]) -> bool:
    if value is None:
        return True
    return value.strip().lower() in _UNCLEAR_PLACEHOLDERS


def _is_encryption_exception(exc: BaseException) -> bool:
    """Detect encryption/password errors by class name as well as message text."""
    cls_names = " ".join(c.__name__.lower() for c in type(exc).__mro__)
    message = str(exc).lower()
    return (
        "password" in cls_names
        or "encrypt" in cls_names
        or "password" in message
        or "encrypt" in message
    )


def normalize_batch_number(original: Optional[str]) -> Optional[str]:
    """Create an uppercase alphanumeric search value without altering original text.

    Returns None when input is blank, a known placeholder (e.g. 'N/A', 'NIL'),
    or contains no alphanumeric characters.
    """
    if original is None:
        return None
    cleaned = _WHITESPACE_RE.sub(" ", original).strip()
    if _is_unclear(cleaned):
        return None
    compact = _BATCH_NORM_STRIP_RE.sub("", cleaned).upper()
    if not compact or not _NON_ALNUM_RE.sub("", compact):
        return None
    return compact


def _make_batch_record_id(
    document_id: Optional[str],
    page_number: int,
    row_index: int,
    raw_row_text: str,
) -> str:
    key = f"{document_id or ''}|{page_number}|{row_index}|{raw_row_text}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return f"batch_{digest[:24]}"


def _format_raw_row(row: list[Any]) -> str:
    return " | ".join("" if cell is None else str(cell).strip() for cell in row)


def _match_header_cell(cell_text: str) -> Optional[str]:
    """Match a single normalized header cell without unsafe short-token substrings."""
    if not cell_text:
        return None
    if len(cell_text) > _MAX_HEADER_CELL_CHARS:
        return None
    if len(cell_text.split()) > _MAX_HEADER_CELL_WORDS:
        return None
    # Real column headers do not normally contain digits (e.g., doses, dates, batch IDs).
    if any(ch.isdigit() for ch in cell_text):
        return None

    exact = _EXACT_MATCH_MAP.get(cell_text)
    if exact is not None:
        return exact

    for _, field_name, pattern in _BOUNDARY_SYNONYMS:
        if pattern.search(cell_text):
            return field_name
    return None


def _detect_header_map(row: list[Any]) -> tuple[Optional[dict[str, int]], Optional[str]]:
    """Detect canonical header mapping, flagging duplicate semantic columns.

    Returns:
        (mapping, None) for a valid unambiguous header row.
        (None, reason) for an ambiguous duplicate-header row.
        (None, None) when the row is not a recognized header row.
    """
    cleaned_cells = [_clean_header_token(cell) for cell in row]
    # Data rows rarely match header labels across almost every non-empty cell.
    non_empty_count = sum(1 for cell in cleaned_cells if cell)
    if non_empty_count == 0:
        return None, None

    mapping: dict[str, int] = {}
    duplicates: list[str] = []
    matched_count = 0

    for col_idx, cell_text in enumerate(cleaned_cells):
        if not cell_text:
            continue
        field_name = _match_header_cell(cell_text)
        if field_name is None:
            continue
        matched_count += 1
        if field_name in mapping:
            duplicates.append(field_name)
        else:
            mapping[field_name] = col_idx

    if not all(req in mapping for req in _MINIMUM_REQUIRED_HEADER_FIELDS):
        return None, None

    if duplicates:
        dup_list = ", ".join(sorted(set(duplicates)))
        return None, f"Ambiguous duplicate header columns mapped to: {dup_list}."

    # Guard against prose/data rows accidentally containing header keywords.
    if matched_count < 3 or (matched_count / non_empty_count) < 0.6:
        return None, None

    return mapping, None


def _get_cell(row: list[Any], header_map: dict[str, int], field_name: str) -> Optional[str]:
    col_idx = header_map.get(field_name)
    if col_idx is None or col_idx >= len(row):
        return None
    return _clean_text(row[col_idx])


def _append_text(base: Optional[str], continuation: Optional[str]) -> Optional[str]:
    if not continuation:
        return base
    if not base:
        return continuation
    return f"{base} {continuation}"


def _build_failure(
    *,
    document_id: Optional[str],
    source_id: Optional[str],
    original_filename: str,
    source_url: Optional[str],
    original_pdf_path: str,
    sha256_hash: Optional[str],
    file_size_bytes: int,
    page_count: Optional[int],
    alert_month: Optional[str],
    list_type: Optional[str],
    status: BatchDocumentStatus,
    error_detail: str,
    extracted_at: str,
    parser_version: str,
    is_synthetic: bool,
) -> BatchExtractionResult:
    return BatchExtractionResult(
        document_id=document_id,
        source_id=source_id,
        original_filename=original_filename,
        source_url=source_url,
        original_pdf_path=original_pdf_path,
        sha256_hash=sha256_hash,
        file_size_bytes=file_size_bytes,
        page_count=page_count,
        alert_month=alert_month,
        list_type=list_type,
        extraction_status=status.value,
        content_origin=CONTENT_ORIGIN,
        parser_name=PARSER_NAME,
        parser_version=parser_version,
        extracted_at=extracted_at,
        is_synthetic=is_synthetic,
        extracted_rows=0,
        accepted_rows=0,
        quarantined_rows=0,
        rejected_rows=0,
        merged_continuations=0,
        page_counts=(),
        accepted_records=(),
        quarantined_records=(),
        error_detail=error_detail,
    )


def _validate_record_reasons(record: BatchRecord) -> list[str]:
    reasons: list[str] = []
    if _is_unclear(record.product_name):
        reasons.append("missing or unclear product_name")
    if _is_unclear(record.batch_number_original) or not record.batch_number_normalized:
        reasons.append("missing or unclear batch_number")
    if _is_unclear(record.manufacturer):
        reasons.append("missing or unclear manufacturer")
    return reasons


def batch_record_to_bronze_dict(
    record: BatchRecord,
    *,
    source_id: Optional[str],
    source_filename: str,
    content_hash: Optional[str],
) -> dict[str, Any]:
    """Serialize a BatchRecord into a dict compatible with Prompt 7 Bronze batch JSONL."""
    return {
        "batch_record_id": record.batch_record_id,
        "document_id": record.document_id,
        "source_id": source_id,
        "source_filename": source_filename,
        "content_hash": content_hash,
        "page_number": record.page_number,
        "continued_on_pages": list(record.continued_on_pages),
        "product_name": record.product_name,
        "batch_number_original": record.batch_number_original,
        "batch_number_normalized": record.batch_number_normalized,
        "manufacturing_date": record.manufacturing_date,
        "expiry_date": record.expiry_date,
        "manufacturer": record.manufacturer,
        "failure_reason": record.failure_reason,
        "reporting_lab": record.reporting_lab,
        "alert_month": record.alert_month,
        "list_type": record.list_type,
        "extraction_status": record.extraction_status,
        "quarantine_reason": record.quarantine_reason,
        "raw_row_text": record.raw_row_text,
        "content_origin": record.content_origin,
        "parser_name": record.parser_name,
        "parser_version": record.parser_version,
        "extracted_at": record.extracted_at,
        "is_synthetic": record.is_synthetic,
    }


def _make_quarantined_record(
    *,
    document_id: Optional[str],
    page_number: int,
    row_seq: int,
    raw_row_text: str,
    reason: str,
    alert_month: Optional[str],
    list_type: Optional[str],
    parser_version: str,
    extracted_at: str,
    is_synthetic: bool,
    product_name: Optional[str] = None,
    batch_number_original: Optional[str] = None,
    manufacturing_date: Optional[str] = None,
    expiry_date: Optional[str] = None,
    manufacturer: Optional[str] = None,
    failure_reason: Optional[str] = None,
    reporting_lab: Optional[str] = None,
) -> BatchRecord:
    return BatchRecord(
        batch_record_id=_make_batch_record_id(document_id, page_number, row_seq, raw_row_text),
        product_name=product_name,
        batch_number_original=batch_number_original,
        batch_number_normalized=normalize_batch_number(batch_number_original),
        manufacturing_date=manufacturing_date,
        expiry_date=expiry_date,
        manufacturer=manufacturer,
        failure_reason=failure_reason,
        reporting_lab=reporting_lab,
        alert_month=alert_month,
        list_type=list_type,
        document_id=document_id,
        page_number=page_number,
        continued_on_pages=(),
        extraction_status=BatchRecordStatus.QUARANTINED.value,
        quarantine_reason=reason,
        raw_row_text=raw_row_text,
        content_origin=CONTENT_ORIGIN,
        parser_name=PARSER_NAME,
        parser_version=parser_version,
        extracted_at=extracted_at,
        is_synthetic=is_synthetic,
    )


def extract_batch_records(
    pdf_path: Path,
    *,
    document_id: Optional[str] = None,
    source_id: Optional[str] = None,
    source_url: Optional[str] = None,
    original_filename: Optional[str] = None,
    alert_month: Optional[str] = None,
    list_type: Optional[str] = None,
    is_synthetic: bool = False,
    config: Optional[BatchExtractionConfig] = None,
) -> BatchExtractionResult:
    """Extract medicine batch-level records from tables in a permitted PDF.

    Preserves the original PDF untouched, never guesses missing/ambiguous values,
    merges valid wrapped/cross-page continuations cleanly (requiring a `serial_no`
    column as structural evidence), and quarantines ambiguous or unparseable rows
    with explicit reasons.
    """
    cfg = BatchExtractionConfig() if config is None else config
    target = Path(pdf_path)
    filename = original_filename or target.name
    extracted_at = _utc_now_iso()
    parser_version = str(getattr(pdfplumber, "__version__", "unknown"))
    clean_alert_month = _clean_text(alert_month)
    clean_list_type = _clean_text(list_type)

    fail_kwargs = {
        "document_id": document_id,
        "source_id": source_id,
        "original_filename": filename,
        "source_url": source_url,
        "original_pdf_path": str(target),
        "alert_month": clean_alert_month,
        "list_type": clean_list_type,
        "extracted_at": extracted_at,
        "parser_version": parser_version,
        "is_synthetic": is_synthetic,
    }

    if not target.exists():
        return _build_failure(
            **fail_kwargs,
            sha256_hash=None,
            file_size_bytes=0,
            page_count=None,
            status=BatchDocumentStatus.FAILED,
            error_detail=f"PDF file does not exist: {target}",
        )

    if not target.is_file():
        return _build_failure(
            **fail_kwargs,
            sha256_hash=None,
            file_size_bytes=0,
            page_count=None,
            status=BatchDocumentStatus.FAILED,
            error_detail=f"Path is not a regular file: {target}",
        )

    try:
        file_size = target.stat().st_size
    except OSError as exc:
        return _build_failure(
            **fail_kwargs,
            sha256_hash=None,
            file_size_bytes=0,
            page_count=None,
            status=BatchDocumentStatus.FAILED,
            error_detail=f"Could not stat PDF file: {exc}",
        )

    if file_size == 0:
        return _build_failure(
            **fail_kwargs,
            sha256_hash=None,
            file_size_bytes=0,
            page_count=None,
            status=BatchDocumentStatus.CORRUPTED,
            error_detail="PDF file is empty (0 bytes).",
        )

    if file_size > cfg.max_file_size_bytes:
        return _build_failure(
            **fail_kwargs,
            sha256_hash=None,
            file_size_bytes=file_size,
            page_count=None,
            status=BatchDocumentStatus.SKIPPED_LIMIT_EXCEEDED,
            error_detail=(
                f"PDF size ({file_size} bytes) exceeds limit ({cfg.max_file_size_bytes} bytes)."
            ),
        )

    try:
        sha256_hash = compute_sha256(target)
    except OSError as exc:
        return _build_failure(
            **fail_kwargs,
            sha256_hash=None,
            file_size_bytes=file_size,
            page_count=None,
            status=BatchDocumentStatus.FAILED,
            error_detail=f"Could not compute SHA-256 hash: {exc}",
        )

    try:
        with target.open("rb") as handle:
            header = handle.read(_PDF_HEADER_SCAN_BYTES)
    except OSError as exc:
        return _build_failure(
            **fail_kwargs,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=BatchDocumentStatus.FAILED,
            error_detail=f"Could not read PDF file: {exc}",
        )

    if b"%PDF-" not in header:
        return _build_failure(
            **fail_kwargs,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=BatchDocumentStatus.CORRUPTED,
            error_detail="Missing '%PDF-' signature in file header.",
        )

    try:
        pdf_ctx = pdfplumber.open(str(target))
        pdf = pdf_ctx.__enter__()
    except Exception as exc:
        status = (
            BatchDocumentStatus.ENCRYPTED
            if _is_encryption_exception(exc)
            else BatchDocumentStatus.CORRUPTED
        )
        return _build_failure(
            **fail_kwargs,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=status,
            error_detail=f"Failed to open PDF with pdfplumber: {exc}",
        )

    pending_records: list[BatchRecord] = []
    page_counts: list[PageBatchCounts] = []
    page_row_bucket: dict[int, list[int]] = {}
    total_tables_found = 0
    total_rejected = 0
    total_merged = 0
    total_extracted = 0
    page_errors = 0
    truncated_content = False
    iteration_interrupted = False
    iteration_error: Optional[str] = None
    page_count: Optional[int] = None
    exit_error: Optional[str] = None

    try:
        try:
            page_count = len(pdf.pages)
        except Exception as exc:
            return _build_failure(
                **fail_kwargs,
                sha256_hash=sha256_hash,
                file_size_bytes=file_size,
                page_count=None,
                status=BatchDocumentStatus.CORRUPTED,
                error_detail=f"Failed to read PDF page tree: {exc}",
            )

        if page_count == 0:
            return _build_failure(
                **fail_kwargs,
                sha256_hash=sha256_hash,
                file_size_bytes=file_size,
                page_count=0,
                status=BatchDocumentStatus.CORRUPTED,
                error_detail="PDF contains 0 pages.",
            )

        if page_count > cfg.max_pages:
            return _build_failure(
                **fail_kwargs,
                sha256_hash=sha256_hash,
                file_size_bytes=file_size,
                page_count=page_count,
                status=BatchDocumentStatus.SKIPPED_LIMIT_EXCEEDED,
                error_detail=(
                    f"PDF page count ({page_count}) exceeds limit ({cfg.max_pages})."
                ),
            )

        try:
            page_iter = iter(enumerate(pdf.pages, start=1))
        except Exception as exc:
            return _build_failure(
                **fail_kwargs,
                sha256_hash=sha256_hash,
                file_size_bytes=file_size,
                page_count=page_count,
                status=BatchDocumentStatus.CORRUPTED,
                error_detail=f"Failed to initialize PDF page iteration: {exc}",
            )

        active_header: Optional[dict[str, int]] = None
        active_record_index: Optional[int] = None
        global_row_seq = 0

        while True:
            try:
                page_number, page = next(page_iter)
            except StopIteration:
                break
            except Exception as exc:
                iteration_interrupted = True
                iteration_error = f"Page iteration failed: {exc}"
                break

            p_extracted = 0
            p_rejected = 0
            p_merged = 0
            p_error_parts: list[str] = []
            tables: list[Any] = []

            try:
                raw_tables = page.extract_tables() or []
                if len(raw_tables) > cfg.max_tables_per_page:
                    truncated_content = True
                    p_error_parts.append(
                        f"Page had {len(raw_tables)} tables; processed first "
                        f"{cfg.max_tables_per_page} only."
                    )
                tables = raw_tables[: cfg.max_tables_per_page]
            except Exception as exc:
                page_errors += 1
                p_error_parts.append(f"Table extraction failed on page {page_number}: {exc}")

            total_tables_found += len(tables)

            for table_idx, table in enumerate(tables):
                # Never carry open continuation state into a subsequent table on the same page.
                if table_idx > 0:
                    active_header = None
                    active_record_index = None

                table_ambiguous_reason: Optional[str] = None
                if not isinstance(table, list):
                    p_extracted += 1
                    global_row_seq += 1
                    rec = _make_quarantined_record(
                        document_id=document_id,
                        page_number=page_number,
                        row_seq=global_row_seq,
                        raw_row_text=str(table),
                        reason="Malformed non-list table object returned by parser.",
                        alert_month=clean_alert_month,
                        list_type=clean_list_type,
                        parser_version=parser_version,
                        extracted_at=extracted_at,
                        is_synthetic=is_synthetic,
                    )
                    pending_records.append(rec)
                    page_row_bucket.setdefault(page_number, []).append(len(pending_records) - 1)
                    active_record_index = None
                    continue

                if len(table) > cfg.max_rows_per_table:
                    truncated_content = True
                    p_error_parts.append(
                        f"Table on page {page_number} exceeded {cfg.max_rows_per_table} rows; "
                        "extra rows skipped."
                    )
                    table_rows = table[: cfg.max_rows_per_table]
                else:
                    table_rows = table

                for row in table_rows:
                    if not isinstance(row, list):
                        p_extracted += 1
                        global_row_seq += 1
                        rec = _make_quarantined_record(
                            document_id=document_id,
                            page_number=page_number,
                            row_seq=global_row_seq,
                            raw_row_text=str(row),
                            reason="Malformed non-list table row returned by parser.",
                            alert_month=clean_alert_month,
                            list_type=clean_list_type,
                            parser_version=parser_version,
                            extracted_at=extracted_at,
                            is_synthetic=is_synthetic,
                        )
                        pending_records.append(rec)
                        page_row_bucket.setdefault(page_number, []).append(
                            len(pending_records) - 1
                        )
                        active_record_index = None
                        continue

                    if all(_clean_text(cell) is None for cell in row):
                        p_extracted += 1
                        p_rejected += 1
                        continue

                    detected_header, ambiguous_header_reason = _detect_header_map(row)
                    if ambiguous_header_reason is not None:
                        table_ambiguous_reason = ambiguous_header_reason
                        active_header = None
                        active_record_index = None
                        p_extracted += 1
                        global_row_seq += 1
                        rec = _make_quarantined_record(
                            document_id=document_id,
                            page_number=page_number,
                            row_seq=global_row_seq,
                            raw_row_text=_format_raw_row(row),
                            reason=ambiguous_header_reason,
                            alert_month=clean_alert_month,
                            list_type=clean_list_type,
                            parser_version=parser_version,
                            extracted_at=extracted_at,
                            is_synthetic=is_synthetic,
                        )
                        pending_records.append(rec)
                        page_row_bucket.setdefault(page_number, []).append(
                            len(pending_records) - 1
                        )
                        continue

                    if detected_header is not None:
                        # A new header row (even identical to prior page) marks a table boundary.
                        table_ambiguous_reason = None
                        active_header = detected_header
                        active_record_index = None
                        continue

                    p_extracted += 1
                    global_row_seq += 1
                    raw_row_text = _format_raw_row(row)

                    if table_ambiguous_reason is not None:
                        rec = _make_quarantined_record(
                            document_id=document_id,
                            page_number=page_number,
                            row_seq=global_row_seq,
                            raw_row_text=raw_row_text,
                            reason=table_ambiguous_reason,
                            alert_month=clean_alert_month,
                            list_type=clean_list_type,
                            parser_version=parser_version,
                            extracted_at=extracted_at,
                            is_synthetic=is_synthetic,
                        )
                        pending_records.append(rec)
                        page_row_bucket.setdefault(page_number, []).append(
                            len(pending_records) - 1
                        )
                        active_record_index = None
                        continue

                    if active_header is None:
                        rec = _make_quarantined_record(
                            document_id=document_id,
                            page_number=page_number,
                            row_seq=global_row_seq,
                            raw_row_text=raw_row_text,
                            reason="Unrecognized table header; cannot map columns safely.",
                            alert_month=clean_alert_month,
                            list_type=clean_list_type,
                            parser_version=parser_version,
                            extracted_at=extracted_at,
                            is_synthetic=is_synthetic,
                        )
                        pending_records.append(rec)
                        page_row_bucket.setdefault(page_number, []).append(
                            len(pending_records) - 1
                        )
                        active_record_index = None
                        continue

                    has_serial_col = "serial_no" in active_header
                    serial_val = _get_cell(row, active_header, "serial_no")
                    product = _get_cell(row, active_header, "product_name")
                    batch_orig = _get_cell(row, active_header, "batch_number_original")
                    mfg_date = _get_cell(row, active_header, "manufacturing_date")
                    exp_date = _get_cell(row, active_header, "expiry_date")
                    manufacturer = _get_cell(row, active_header, "manufacturer")
                    failure_reason = _get_cell(row, active_header, "failure_reason")
                    reporting_lab = _get_cell(row, active_header, "reporting_lab")

                    has_continuation_text = any(
                        val is not None
                        for val in (product, manufacturer, failure_reason, reporting_lab)
                    )
                    # Require an explicit serial_no column with an empty serial cell as
                    # structural evidence that a row continues the previous record.
                    is_continuation_candidate = (
                        has_serial_col
                        and serial_val is None
                        and batch_orig is None
                        and has_continuation_text
                    )

                    if is_continuation_candidate and active_record_index is not None:
                        prev = pending_records[active_record_index]
                        conflicting_mfg = (
                            mfg_date is not None
                            and prev.manufacturing_date is not None
                            and mfg_date != prev.manufacturing_date
                        )
                        conflicting_exp = (
                            exp_date is not None
                            and prev.expiry_date is not None
                            and exp_date != prev.expiry_date
                        )
                        if not conflicting_mfg and not conflicting_exp:
                            cont_pages = prev.continued_on_pages
                            if page_number != prev.page_number and page_number not in cont_pages:
                                cont_pages = cont_pages + (page_number,)
                            pending_records[active_record_index] = replace(
                                prev,
                                product_name=_append_text(prev.product_name, product),
                                manufacturing_date=prev.manufacturing_date or mfg_date,
                                expiry_date=prev.expiry_date or exp_date,
                                manufacturer=_append_text(prev.manufacturer, manufacturer),
                                failure_reason=_append_text(
                                    prev.failure_reason, failure_reason
                                ),
                                reporting_lab=_append_text(
                                    prev.reporting_lab, reporting_lab
                                ),
                                continued_on_pages=cont_pages,
                                raw_row_text=f"{prev.raw_row_text} || {raw_row_text}",
                            )
                            p_merged += 1
                            continue

                        quarantine_rec = _make_quarantined_record(
                            document_id=document_id,
                            page_number=page_number,
                            row_seq=global_row_seq,
                            raw_row_text=raw_row_text,
                            reason="Ambiguous continuation row with conflicting date fields.",
                            alert_month=clean_alert_month,
                            list_type=clean_list_type,
                            parser_version=parser_version,
                            extracted_at=extracted_at,
                            is_synthetic=is_synthetic,
                            product_name=product,
                            batch_number_original=batch_orig,
                            manufacturing_date=mfg_date,
                            expiry_date=exp_date,
                            manufacturer=manufacturer,
                            failure_reason=failure_reason,
                            reporting_lab=reporting_lab,
                        )
                        pending_records.append(quarantine_rec)
                        page_row_bucket.setdefault(page_number, []).append(
                            len(pending_records) - 1
                        )
                        continue

                    if is_continuation_candidate and active_record_index is None:
                        orphan_rec = _make_quarantined_record(
                            document_id=document_id,
                            page_number=page_number,
                            row_seq=global_row_seq,
                            raw_row_text=raw_row_text,
                            reason="Orphan continuation row with no preceding batch record.",
                            alert_month=clean_alert_month,
                            list_type=clean_list_type,
                            parser_version=parser_version,
                            extracted_at=extracted_at,
                            is_synthetic=is_synthetic,
                            product_name=product,
                            batch_number_original=None,
                            manufacturing_date=mfg_date,
                            expiry_date=exp_date,
                            manufacturer=manufacturer,
                            failure_reason=failure_reason,
                            reporting_lab=reporting_lab,
                        )
                        pending_records.append(orphan_rec)
                        page_row_bucket.setdefault(page_number, []).append(
                            len(pending_records) - 1
                        )
                        continue

                    new_rec = BatchRecord(
                        batch_record_id=_make_batch_record_id(
                            document_id, page_number, global_row_seq, raw_row_text
                        ),
                        product_name=product,
                        batch_number_original=batch_orig,
                        batch_number_normalized=normalize_batch_number(batch_orig),
                        manufacturing_date=mfg_date,
                        expiry_date=exp_date,
                        manufacturer=manufacturer,
                        failure_reason=failure_reason,
                        reporting_lab=reporting_lab,
                        alert_month=clean_alert_month,
                        list_type=clean_list_type,
                        document_id=document_id,
                        page_number=page_number,
                        continued_on_pages=(),
                        extraction_status=BatchRecordStatus.ACCEPTED.value,
                        quarantine_reason=None,
                        raw_row_text=raw_row_text,
                        content_origin=CONTENT_ORIGIN,
                        parser_name=PARSER_NAME,
                        parser_version=parser_version,
                        extracted_at=extracted_at,
                        is_synthetic=is_synthetic,
                    )
                    pending_records.append(new_rec)
                    # Only track as merge target when structural serial_no column exists.
                    active_record_index = (
                        len(pending_records) - 1 if has_serial_col else None
                    )
                    page_row_bucket.setdefault(page_number, []).append(
                        len(pending_records) - 1
                    )

            total_extracted += p_extracted
            total_rejected += p_rejected
            total_merged += p_merged
            page_counts.append(
                PageBatchCounts(
                    page_number=page_number,
                    tables_found=len(tables),
                    extracted_rows=p_extracted,
                    accepted_rows=0,  # finalized after cross-page continuations resolve
                    quarantined_rows=0,
                    rejected_rows=p_rejected,
                    merged_continuations=p_merged,
                    error_detail="; ".join(p_error_parts) if p_error_parts else None,
                )
            )
    finally:
        try:
            pdf_ctx.__exit__(None, None, None)
        except Exception as exc:
            exit_error = f"PDF close warning: {exc}"

    # Finalize classification after all cross-page continuations have merged.
    accepted_records: list[BatchRecord] = []
    quarantined_records: list[BatchRecord] = []
    finalized_by_index: dict[int, BatchRecord] = {}

    for idx, rec in enumerate(pending_records):
        if rec.quarantine_reason is not None:
            quarantined_records.append(rec)
            finalized_by_index[idx] = rec
            continue

        reasons = _validate_record_reasons(rec)
        if reasons:
            quarantined = replace(
                rec,
                extraction_status=BatchRecordStatus.QUARANTINED.value,
                quarantine_reason="; ".join(reasons),
            )
            quarantined_records.append(quarantined)
            finalized_by_index[idx] = quarantined
        else:
            accepted_records.append(rec)
            finalized_by_index[idx] = rec

    final_page_counts: list[PageBatchCounts] = []
    for pc in page_counts:
        indices = page_row_bucket.get(pc.page_number, [])
        p_acc = sum(
            1
            for idx in indices
            if finalized_by_index[idx].extraction_status == BatchRecordStatus.ACCEPTED.value
        )
        p_quar = sum(
            1
            for idx in indices
            if finalized_by_index[idx].extraction_status == BatchRecordStatus.QUARANTINED.value
        )
        final_page_counts.append(
            replace(pc, accepted_rows=p_acc, quarantined_rows=p_quar)
        )

    if iteration_interrupted:
        if not page_counts:
            doc_status = BatchDocumentStatus.CORRUPTED
            doc_error = iteration_error
        else:
            doc_status = BatchDocumentStatus.PARTIAL
            doc_error = (
                f"Page iteration interrupted after {len(page_counts)} of {page_count} page(s): "
                f"{iteration_error}"
            )
    elif page_errors == page_count:
        doc_status = BatchDocumentStatus.FAILED
        doc_error = "Table extraction failed on every page."
    elif total_tables_found == 0 and page_errors == 0:
        doc_status = BatchDocumentStatus.NO_TABLES_FOUND
        doc_error = "No tables detected in PDF."
    elif truncated_content or page_errors > 0:
        doc_status = BatchDocumentStatus.PARTIAL
        doc_error = (
            f"Incomplete extraction (truncated={truncated_content}, page_errors={page_errors}): "
            f"extracted={total_extracted}, accepted={len(accepted_records)}, "
            f"quarantined={len(quarantined_records)}, rejected={total_rejected}, "
            f"merged_continuations={total_merged}."
        )
    elif quarantined_records and accepted_records:
        doc_status = BatchDocumentStatus.PARTIAL
        doc_error = (
            f"extracted={total_extracted}, accepted={len(accepted_records)}, "
            f"quarantined={len(quarantined_records)}, rejected={total_rejected}, "
            f"merged_continuations={total_merged}."
        )
    elif quarantined_records and not accepted_records:
        doc_status = BatchDocumentStatus.PARTIAL
        doc_error = (
            f"All {len(quarantined_records)} candidate row(s) were quarantined; "
            "no records accepted."
        )
    elif not accepted_records:
        doc_status = BatchDocumentStatus.PARTIAL
        doc_error = (
            "Tables detected, but contained no extractable batch rows "
            "(header-only or empty rows)."
        )
    else:
        doc_status = BatchDocumentStatus.EXTRACTED
        doc_error = None

    if exit_error is not None:
        doc_error = f"{doc_error} ({exit_error})" if doc_error else exit_error

    return BatchExtractionResult(
        document_id=document_id,
        source_id=source_id,
        original_filename=filename,
        source_url=source_url,
        original_pdf_path=str(target),
        sha256_hash=sha256_hash,
        file_size_bytes=file_size,
        page_count=page_count,
        alert_month=clean_alert_month,
        list_type=clean_list_type,
        extraction_status=doc_status.value,
        content_origin=CONTENT_ORIGIN,
        parser_name=PARSER_NAME,
        parser_version=parser_version,
        extracted_at=extracted_at,
        is_synthetic=is_synthetic,
        extracted_rows=total_extracted,
        accepted_rows=len(accepted_records),
        quarantined_rows=len(quarantined_records),
        rejected_rows=total_rejected,
        merged_continuations=total_merged,
        page_counts=tuple(final_page_counts),
        accepted_records=tuple(accepted_records),
        quarantined_records=tuple(quarantined_records),
        error_detail=doc_error,
    )
