"""Page-by-page text extraction for text-based PDFs using open-source pypdf.

Distinguishes machine-extracted text from original source PDF content, preserves
exact 1-based page numbers, original file reference, and SHA-256 hash, and never
fabricates text for empty, near-empty, scanned/image-only, encrypted, or
corrupted PDFs. No OCR engine or paid API is invoked.

Batch-level table extraction belongs to Prompt 8B.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional

import pypdf
from pypdf.errors import PdfReadError

from ingestion.validators import DEFAULT_MAX_FILE_SIZE_BYTES, compute_sha256

PARSER_NAME = "pypdf"
_PDF_HEADER_SCAN_BYTES = 1024
DEFAULT_MAX_PAGES = 200
DEFAULT_NEAR_EMPTY_CHAR_THRESHOLD = 25
DEFAULT_MAX_CHARS_PER_PAGE = 200_000


class DocumentExtractionStatus(str, Enum):
    """Document-level PDF text extraction status."""

    EXTRACTED = "EXTRACTED"
    PARTIAL = "PARTIAL"
    OCR_PENDING = "OCR_PENDING"
    ENCRYPTED = "ENCRYPTED"
    CORRUPTED = "CORRUPTED"
    SKIPPED_LIMIT_EXCEEDED = "SKIPPED_LIMIT_EXCEEDED"
    FAILED = "FAILED"


class PageExtractionStatus(str, Enum):
    """Page-level PDF text extraction status."""

    EXTRACTED = "EXTRACTED"
    EMPTY = "EMPTY"
    NEAR_EMPTY = "NEAR_EMPTY"
    ERROR = "ERROR"


@dataclass(frozen=True)
class PdfExtractionConfig:
    """Bounded resource limits for safe PDF text extraction."""

    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES
    max_pages: int = DEFAULT_MAX_PAGES
    near_empty_char_threshold: int = DEFAULT_NEAR_EMPTY_CHAR_THRESHOLD
    max_chars_per_page: int = DEFAULT_MAX_CHARS_PER_PAGE

    def __post_init__(self) -> None:
        if self.max_file_size_bytes <= 0:
            raise ValueError("max_file_size_bytes must be a positive integer.")
        if self.max_pages <= 0:
            raise ValueError("max_pages must be a positive integer.")
        if self.near_empty_char_threshold <= 0:
            raise ValueError("near_empty_char_threshold must be a positive integer.")
        if self.max_chars_per_page <= 0:
            raise ValueError("max_chars_per_page must be a positive integer.")


@dataclass(frozen=True)
class PageExtractionRecord:
    """Extracted text and provenance for a single 1-based PDF page."""

    page_id: Optional[str]
    document_id: Optional[str]
    page_number: int
    extracted_text: str
    char_count: int
    extraction_status: str
    content_origin: str
    parser_name: str
    parser_version: str
    extracted_at: str
    truncated: bool = False
    error_detail: Optional[str] = None


@dataclass(frozen=True)
class DocumentExtractionResult:
    """Document-level extraction summary linked to original PDF and SHA-256 hash."""

    document_id: Optional[str]
    source_id: Optional[str]
    original_filename: str
    source_url: Optional[str]
    original_pdf_path: str
    sha256_hash: Optional[str]
    file_size_bytes: int
    page_count: Optional[int]
    extraction_status: str
    content_origin: str
    parser_name: str
    parser_version: str
    extracted_at: str
    is_synthetic: bool
    extracted_pages: int
    empty_pages: int
    near_empty_pages: int
    error_pages: int
    error_detail: Optional[str]
    pages: tuple[PageExtractionRecord, ...]


@dataclass(frozen=True)
class PdfExtractionRequest:
    """Input descriptor for extracting one permitted PDF with preserved provenance."""

    pdf_path: Path
    document_id: Optional[str] = None
    source_id: Optional[str] = None
    source_url: Optional[str] = None
    original_filename: Optional[str] = None
    is_synthetic: bool = False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _non_whitespace_count(text: str) -> int:
    return len("".join(text.split()))


def _make_page_id(document_id: Optional[str], page_number: int) -> Optional[str]:
    if not document_id:
        return None
    return f"{document_id}_p{page_number:04d}"


def _build_failure(
    *,
    request: PdfExtractionRequest,
    original_filename: str,
    sha256_hash: Optional[str],
    file_size_bytes: int,
    page_count: Optional[int],
    status: DocumentExtractionStatus,
    error_detail: str,
    extracted_at: str,
    parser_version: str,
) -> DocumentExtractionResult:
    return DocumentExtractionResult(
        document_id=request.document_id,
        source_id=request.source_id,
        original_filename=original_filename,
        source_url=request.source_url,
        original_pdf_path=str(request.pdf_path),
        sha256_hash=sha256_hash,
        file_size_bytes=file_size_bytes,
        page_count=page_count,
        extraction_status=status.value,
        content_origin="machine_extracted_text",
        parser_name=PARSER_NAME,
        parser_version=parser_version,
        extracted_at=extracted_at,
        is_synthetic=request.is_synthetic,
        extracted_pages=0,
        empty_pages=0,
        near_empty_pages=0,
        error_pages=0,
        error_detail=error_detail,
        pages=(),
    )


def extract_pdf_pages(
    pdf_path: Path,
    *,
    document_id: Optional[str] = None,
    source_id: Optional[str] = None,
    source_url: Optional[str] = None,
    original_filename: Optional[str] = None,
    is_synthetic: bool = False,
    config: Optional[PdfExtractionConfig] = None,
) -> DocumentExtractionResult:
    """Extract text page by page from a text-based PDF without modifying the source.

    Empty or near-empty pages are flagged honestly (and documents containing only
    empty/near-empty pages are marked OCR_PENDING). Encrypted, corrupted,
    oversized, or over-page-limit PDFs return structured statuses without raising.
    """
    cfg = PdfExtractionConfig() if config is None else config
    target = Path(pdf_path)
    filename = original_filename or target.name
    extracted_at = _utc_now_iso()
    parser_version = str(getattr(pypdf, "__version__", "unknown"))

    request = PdfExtractionRequest(
        pdf_path=target,
        document_id=document_id,
        source_id=source_id,
        source_url=source_url,
        original_filename=filename,
        is_synthetic=is_synthetic,
    )

    if not target.exists():
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=None,
            file_size_bytes=0,
            page_count=None,
            status=DocumentExtractionStatus.FAILED,
            error_detail=f"PDF file does not exist: {target}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    if not target.is_file():
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=None,
            file_size_bytes=0,
            page_count=None,
            status=DocumentExtractionStatus.FAILED,
            error_detail=f"Path is not a regular file: {target}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    try:
        file_size = target.stat().st_size
    except OSError as exc:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=None,
            file_size_bytes=0,
            page_count=None,
            status=DocumentExtractionStatus.FAILED,
            error_detail=f"Could not stat PDF file: {exc}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    if file_size == 0:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=None,
            file_size_bytes=0,
            page_count=None,
            status=DocumentExtractionStatus.CORRUPTED,
            error_detail="PDF file is empty (0 bytes).",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    if file_size > cfg.max_file_size_bytes:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=None,
            file_size_bytes=file_size,
            page_count=None,
            status=DocumentExtractionStatus.SKIPPED_LIMIT_EXCEEDED,
            error_detail=(
                f"PDF size ({file_size} bytes) exceeds limit "
                f"({cfg.max_file_size_bytes} bytes)."
            ),
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    try:
        sha256_hash = compute_sha256(target)
    except OSError as exc:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=None,
            file_size_bytes=file_size,
            page_count=None,
            status=DocumentExtractionStatus.FAILED,
            error_detail=f"Could not compute SHA-256 hash: {exc}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    try:
        with target.open("rb") as handle:
            header = handle.read(_PDF_HEADER_SCAN_BYTES)
    except OSError as exc:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=DocumentExtractionStatus.FAILED,
            error_detail=f"Could not read PDF file: {exc}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    if b"%PDF-" not in header:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=DocumentExtractionStatus.CORRUPTED,
            error_detail="Missing '%PDF-' signature in file header.",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    try:
        reader = pypdf.PdfReader(str(target), strict=False)
    except (PdfReadError, OSError, ValueError, Exception) as exc:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=DocumentExtractionStatus.CORRUPTED,
            error_detail=f"Failed to parse PDF structure: {exc}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    try:
        is_encrypted = bool(reader.is_encrypted)
    except Exception as exc:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=DocumentExtractionStatus.CORRUPTED,
            error_detail=f"Failed to check PDF encryption status: {exc}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    if is_encrypted:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=DocumentExtractionStatus.ENCRYPTED,
            error_detail=(
                "PDF is encrypted and cannot be extracted without authorized decryption."
            ),
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    try:
        page_count = len(reader.pages)
    except (PdfReadError, ValueError, Exception) as exc:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=None,
            status=DocumentExtractionStatus.CORRUPTED,
            error_detail=f"Failed to read PDF page tree: {exc}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    if page_count == 0:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=0,
            status=DocumentExtractionStatus.CORRUPTED,
            error_detail="PDF contains 0 pages.",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    if page_count > cfg.max_pages:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=page_count,
            status=DocumentExtractionStatus.SKIPPED_LIMIT_EXCEEDED,
            error_detail=(
                f"PDF page count ({page_count}) exceeds limit ({cfg.max_pages})."
            ),
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    pages: list[PageExtractionRecord] = []
    extracted_pages = 0
    empty_pages = 0
    near_empty_pages = 0
    error_pages = 0
    iteration_interrupted = False
    iteration_error: Optional[str] = None

    try:
        page_iter = iter(enumerate(reader.pages, start=1))
    except Exception as exc:
        return _build_failure(
            request=request,
            original_filename=filename,
            sha256_hash=sha256_hash,
            file_size_bytes=file_size,
            page_count=page_count,
            status=DocumentExtractionStatus.CORRUPTED,
            error_detail=f"Failed to initialize PDF page iteration: {exc}",
            extracted_at=extracted_at,
            parser_version=parser_version,
        )

    while True:
        try:
            page_number, page = next(page_iter)
        except StopIteration:
            break
        except Exception as exc:
            iteration_interrupted = True
            iteration_error = f"Page iteration failed: {exc}"
            break

        page_id = _make_page_id(document_id, page_number)
        try:
            raw_text = page.extract_text() or ""
        except Exception as exc:
            error_pages += 1
            pages.append(
                PageExtractionRecord(
                    page_id=page_id,
                    document_id=document_id,
                    page_number=page_number,
                    extracted_text="",
                    char_count=0,
                    extraction_status=PageExtractionStatus.ERROR.value,
                    content_origin="machine_extracted_text",
                    parser_name=PARSER_NAME,
                    parser_version=parser_version,
                    extracted_at=extracted_at,
                    truncated=False,
                    error_detail=f"Page extraction failed: {exc}",
                )
            )
            continue

        # Whitespace-only pages stay EMPTY and are not marked truncated.
        if _non_whitespace_count(raw_text) == 0:
            empty_pages += 1
            pages.append(
                PageExtractionRecord(
                    page_id=page_id,
                    document_id=document_id,
                    page_number=page_number,
                    extracted_text="",
                    char_count=0,
                    extraction_status=PageExtractionStatus.EMPTY.value,
                    content_origin="machine_extracted_text",
                    parser_name=PARSER_NAME,
                    parser_version=parser_version,
                    extracted_at=extracted_at,
                    truncated=False,
                    error_detail=None,
                )
            )
            continue

        truncated = False
        if len(raw_text) > cfg.max_chars_per_page:
            raw_text = raw_text[: cfg.max_chars_per_page]
            truncated = True

        char_count = _non_whitespace_count(raw_text)
        if char_count == 0:
            page_status = PageExtractionStatus.EMPTY
            empty_pages += 1
            text_out = ""
        elif char_count < cfg.near_empty_char_threshold:
            page_status = PageExtractionStatus.NEAR_EMPTY
            near_empty_pages += 1
            text_out = raw_text
        else:
            page_status = PageExtractionStatus.EXTRACTED
            extracted_pages += 1
            text_out = raw_text

        pages.append(
            PageExtractionRecord(
                page_id=page_id,
                document_id=document_id,
                page_number=page_number,
                extracted_text=text_out,
                char_count=char_count,
                extraction_status=page_status.value,
                content_origin="machine_extracted_text",
                parser_name=PARSER_NAME,
                parser_version=parser_version,
                extracted_at=extracted_at,
                truncated=truncated,
                error_detail=None,
            )
        )

    if iteration_interrupted:
        if not pages:
            doc_status = DocumentExtractionStatus.CORRUPTED
            doc_error = iteration_error
        else:
            doc_status = DocumentExtractionStatus.PARTIAL
            doc_error = (
                f"Page iteration interrupted after {len(pages)} of {page_count} page(s): "
                f"{iteration_error}"
            )
    elif extracted_pages == page_count:
        doc_status = DocumentExtractionStatus.EXTRACTED
        doc_error = None
    elif (empty_pages + near_empty_pages) == page_count and error_pages == 0:
        doc_status = DocumentExtractionStatus.OCR_PENDING
        doc_error = (
            "All pages are empty or near-empty; PDF may be scanned/image-only. "
            "No text fabricated and no OCR engine was run."
        )
    elif error_pages == page_count:
        doc_status = DocumentExtractionStatus.FAILED
        doc_error = "Text extraction failed on every page."
    else:
        doc_status = DocumentExtractionStatus.PARTIAL
        doc_error = (
            f"Mixed page outcomes: extracted={extracted_pages}, empty={empty_pages}, "
            f"near_empty={near_empty_pages}, error={error_pages}."
        )

    return DocumentExtractionResult(
        document_id=document_id,
        source_id=source_id,
        original_filename=filename,
        source_url=source_url,
        original_pdf_path=str(target),
        sha256_hash=sha256_hash,
        file_size_bytes=file_size,
        page_count=page_count,
        extraction_status=doc_status.value,
        content_origin="machine_extracted_text",
        parser_name=PARSER_NAME,
        parser_version=parser_version,
        extracted_at=extracted_at,
        is_synthetic=is_synthetic,
        extracted_pages=extracted_pages,
        empty_pages=empty_pages,
        near_empty_pages=near_empty_pages,
        error_pages=error_pages,
        error_detail=doc_error,
        pages=tuple(pages),
    )


def extract_pdf_batch(
    requests: list[PdfExtractionRequest] | tuple[PdfExtractionRequest, ...],
    *,
    config: Optional[PdfExtractionConfig] = None,
) -> tuple[DocumentExtractionResult, ...]:
    """Extract multiple PDFs safely so one failing file never crashes the batch."""
    results: list[DocumentExtractionResult] = []
    for req in requests:
        results.append(
            extract_pdf_pages(
                req.pdf_path,
                document_id=req.document_id,
                source_id=req.source_id,
                source_url=req.source_url,
                original_filename=req.original_filename,
                is_synthetic=req.is_synthetic,
                config=config,
            )
        )
    return tuple(results)
