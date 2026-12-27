"""File validation, content-signature checks, macro safety, and SHA-256 hashing.

Validates permitted PDF, CSV, and XLSX files strictly by content and structure
without executing embedded scripts, macros, or active content. Zero external
paid services or non-stdlib dependencies are required.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from enum import Enum
import hashlib
import io
from pathlib import Path
import re
from typing import Optional
import zipfile

DEFAULT_MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024  # 50 MiB
DEFAULT_MAX_XLSX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024  # 200 MiB
_HASH_CHUNK_SIZE = 65536
_PDF_HEADER_SCAN_BYTES = 1024
_PDF_TRAILER_SCAN_BYTES = 4096

SUPPORTED_EXTENSIONS: dict[str, str] = {
    ".pdf": "pdf",
    ".csv": "csv",
    ".xlsx": "xlsx",
}

MIME_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

_PDF_SUSPICIOUS_TOKEN_RE = re.compile(rb"/(?:JavaScript|JS|Launch)\b")
_XLSX_REQUIRED_ENTRIES = ("[Content_Types].xml", "xl/workbook.xml")
_XLSX_MACRO_MARKERS = ("vbaproject.bin", "vbadata.xml")


class IngestionErrorCode(str, Enum):
    """Structured error codes returned by validation and ingestion operations."""

    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    NOT_A_REGULAR_FILE = "NOT_A_REGULAR_FILE"
    INVALID_FILENAME = "INVALID_FILENAME"
    UNSUPPORTED_EXTENSION = "UNSUPPORTED_EXTENSION"
    EMPTY_FILE = "EMPTY_FILE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    INVALID_PDF_SIGNATURE = "INVALID_PDF_SIGNATURE"
    MALFORMED_PDF = "MALFORMED_PDF"
    MALFORMED_CSV = "MALFORMED_CSV"
    INVALID_XLSX_CONTAINER = "INVALID_XLSX_CONTAINER"
    SUSPICIOUS_ACTIVE_CONTENT = "SUSPICIOUS_ACTIVE_CONTENT"
    SOURCE_INVALID = "SOURCE_INVALID"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    ARCHIVE_ERROR = "ARCHIVE_ERROR"


@dataclass(frozen=True)
class FileValidationResult:
    """Outcome of validating a single local file before acceptance."""

    valid: bool
    detected_type: Optional[str]
    mime_type: Optional[str]
    file_size_bytes: int
    sha256_hash: Optional[str]
    error_code: Optional[IngestionErrorCode] = None
    error_detail: Optional[str] = None


def sanitize_filename(filename: str) -> Optional[str]:
    """Return safe single-component filename, or None if invalid/traversal."""
    if not filename or filename in (".", ".."):
        return None
    if Path(filename).name != filename or "/" in filename or "\\" in filename:
        return None
    if any(ord(ch) < 32 for ch in filename):
        return None
    return filename


def compute_sha256(path: Path, chunk_size: int = _HASH_CHUNK_SIZE) -> str:
    """Compute a lowercase hexadecimal SHA-256 digest via streaming reads."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def make_document_id(source_id: str, sha256_hash: str) -> str:
    """Create a deterministic internal document ID without overwriting regulator IDs."""
    return f"doc_{source_id}_{sha256_hash[:24]}"


def _validate_pdf(path: Path, file_size: int) -> Optional[tuple[IngestionErrorCode, str]]:
    with path.open("rb") as handle:
        header = handle.read(_PDF_HEADER_SCAN_BYTES)
        if b"%PDF-" not in header:
            return (
                IngestionErrorCode.INVALID_PDF_SIGNATURE,
                "File does not contain a valid '%PDF-' signature in the header.",
            )

        tail_offset = max(0, file_size - _PDF_TRAILER_SCAN_BYTES)
        handle.seek(tail_offset)
        tail = handle.read(_PDF_TRAILER_SCAN_BYTES)
        if b"%%EOF" not in tail:
            return (
                IngestionErrorCode.MALFORMED_PDF,
                "PDF trailer is missing the '%%EOF' end-of-file marker.",
            )

        # Scan in overlapping chunks for embedded active-action tokens.
        handle.seek(0)
        overlap = b""
        while True:
            chunk = handle.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            window = overlap + chunk
            match = _PDF_SUSPICIOUS_TOKEN_RE.search(window)
            if match:
                token = match.group(0).decode("ascii", errors="replace")
                return (
                    IngestionErrorCode.SUSPICIOUS_ACTIVE_CONTENT,
                    f"PDF contains potentially active content token: {token}.",
                )
            overlap = window[-32:]

    return None


def _validate_csv(path: Path) -> Optional[tuple[IngestionErrorCode, str]]:
    raw = path.read_bytes()
    if b"\x00" in raw:
        return (
            IngestionErrorCode.MALFORMED_CSV,
            "CSV contains NUL bytes and appears to be binary or corrupted.",
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return (
            IngestionErrorCode.MALFORMED_CSV,
            f"CSV is not valid UTF-8 text: {exc}.",
        )

    try:
        reader = csv.reader(io.StringIO(text, newline=""))
        has_non_empty_row = any(
            any(cell.strip() for cell in row) for row in reader
        )
    except csv.Error as exc:
        return (
            IngestionErrorCode.MALFORMED_CSV,
            f"CSV could not be parsed: {exc}.",
        )

    if not has_non_empty_row:
        return (
            IngestionErrorCode.MALFORMED_CSV,
            "CSV contains no non-empty data rows.",
        )
    return None


def _validate_xlsx(
    path: Path,
    max_uncompressed_bytes: int,
) -> Optional[tuple[IngestionErrorCode, str]]:
    if not zipfile.is_zipfile(path):
        return (
            IngestionErrorCode.INVALID_XLSX_CONTAINER,
            "File is not a valid ZIP-based XLSX container.",
        )

    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = archive.namelist()
            if not names:
                return (
                    IngestionErrorCode.INVALID_XLSX_CONTAINER,
                    "XLSX archive contains no entries.",
                )

            total_uncompressed = 0
            normalized_names: set[str] = set()
            for info in archive.infolist():
                entry_name = info.filename
                if (
                    entry_name.startswith("/")
                    or entry_name.startswith("\\")
                    or ".." in entry_name.replace("\\", "/").split("/")
                ):
                    return (
                        IngestionErrorCode.SUSPICIOUS_ACTIVE_CONTENT,
                        f"XLSX contains unsafe archive entry path: '{entry_name}'.",
                    )

                lower_name = entry_name.lower()
                if any(marker in lower_name for marker in _XLSX_MACRO_MARKERS):
                    return (
                        IngestionErrorCode.SUSPICIOUS_ACTIVE_CONTENT,
                        f"XLSX contains embedded macro/VBA content: '{entry_name}'.",
                    )

                total_uncompressed += max(0, info.file_size)
                if total_uncompressed > max_uncompressed_bytes:
                    return (
                        IngestionErrorCode.FILE_TOO_LARGE,
                        "XLSX uncompressed content exceeds maximum safe limit.",
                    )

                normalized_names.add(entry_name)

            missing = [
                required
                for required in _XLSX_REQUIRED_ENTRIES
                if required not in normalized_names
            ]
            if missing:
                return (
                    IngestionErrorCode.INVALID_XLSX_CONTAINER,
                    f"XLSX container is missing required entry: {', '.join(missing)}.",
                )

            corrupt_entry = archive.testzip()
            if corrupt_entry is not None:
                return (
                    IngestionErrorCode.INVALID_XLSX_CONTAINER,
                    f"XLSX archive failed integrity check at '{corrupt_entry}'.",
                )
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        return (
            IngestionErrorCode.INVALID_XLSX_CONTAINER,
            f"XLSX container could not be read: {exc}.",
        )

    return None


def validate_file(
    path: Path,
    *,
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
    max_xlsx_uncompressed_bytes: Optional[int] = None,
) -> FileValidationResult:
    """Validate extension, file size, SHA-256 digest, and real content signature."""
    if max_file_size_bytes <= 0:
        raise ValueError("max_file_size_bytes must be a positive integer.")

    xlsx_limit = (
        DEFAULT_MAX_XLSX_UNCOMPRESSED_BYTES
        if max_xlsx_uncompressed_bytes is None
        else max_xlsx_uncompressed_bytes
    )
    if xlsx_limit <= 0:
        raise ValueError("max_xlsx_uncompressed_bytes must be a positive integer.")

    target = Path(path)
    if not target.exists():
        return FileValidationResult(
            valid=False,
            detected_type=None,
            mime_type=None,
            file_size_bytes=0,
            sha256_hash=None,
            error_code=IngestionErrorCode.FILE_NOT_FOUND,
            error_detail=f"File does not exist: {target}",
        )

    if not target.is_file():
        return FileValidationResult(
            valid=False,
            detected_type=None,
            mime_type=None,
            file_size_bytes=0,
            sha256_hash=None,
            error_code=IngestionErrorCode.NOT_A_REGULAR_FILE,
            error_detail=f"Path is not a regular file: {target}",
        )

    safe_name = sanitize_filename(target.name)
    if safe_name is None:
        return FileValidationResult(
            valid=False,
            detected_type=None,
            mime_type=None,
            file_size_bytes=0,
            sha256_hash=None,
            error_code=IngestionErrorCode.INVALID_FILENAME,
            error_detail="Filename contains invalid characters or path separators.",
        )

    file_size = target.stat().st_size
    if file_size == 0:
        return FileValidationResult(
            valid=False,
            detected_type=None,
            mime_type=None,
            file_size_bytes=0,
            sha256_hash=None,
            error_code=IngestionErrorCode.EMPTY_FILE,
            error_detail="File is empty (0 bytes).",
        )

    if file_size > max_file_size_bytes:
        return FileValidationResult(
            valid=False,
            detected_type=None,
            mime_type=None,
            file_size_bytes=file_size,
            sha256_hash=None,
            error_code=IngestionErrorCode.FILE_TOO_LARGE,
            error_detail=(
                f"File size ({file_size} bytes) exceeds maximum allowed size "
                f"({max_file_size_bytes} bytes)."
            ),
        )

    # Hash valid-size files so even quarantined/unsupported files remain traceable.
    sha256_hash = compute_sha256(target)

    extension = target.suffix.lower()
    detected_type = SUPPORTED_EXTENSIONS.get(extension)
    if detected_type is None:
        return FileValidationResult(
            valid=False,
            detected_type=None,
            mime_type=None,
            file_size_bytes=file_size,
            sha256_hash=sha256_hash,
            error_code=IngestionErrorCode.UNSUPPORTED_EXTENSION,
            error_detail=(
                f"Unsupported extension '{extension or '(none)'}'. "
                f"Allowed extensions: {', '.join(SUPPORTED_EXTENSIONS)}."
            ),
        )

    mime_type = MIME_TYPES[detected_type]
    error: Optional[tuple[IngestionErrorCode, str]]
    if detected_type == "pdf":
        error = _validate_pdf(target, file_size)
    elif detected_type == "csv":
        error = _validate_csv(target)
    else:
        error = _validate_xlsx(target, xlsx_limit)

    if error is not None:
        error_code, error_detail = error
        return FileValidationResult(
            valid=False,
            detected_type=detected_type,
            mime_type=mime_type,
            file_size_bytes=file_size,
            sha256_hash=sha256_hash,
            error_code=error_code,
            error_detail=error_detail,
        )

    return FileValidationResult(
        valid=True,
        detected_type=detected_type,
        mime_type=mime_type,
        file_size_bytes=file_size,
        sha256_hash=sha256_hash,
    )
