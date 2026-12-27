"""Manual permitted file-import path preserving full source provenance.

This module provides the reliable initial acquisition route for BatchTrace India
(Prompt 5). Content hashing (SHA-256), MIME/content-signature checks, duplicate
hash detection, read-only archival, and quarantine routing belong to Prompt 6.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from typing import Optional

from ingestion.sources import (
    SourceRegister,
    SourceValidationError,
    validate_http_url,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sanitize_filename(filename: str) -> str:
    """Ensure the filename is a single safe basename with no path traversal."""
    if not filename or filename in (".", ".."):
        raise SourceValidationError("Invalid filename for manual import.")
    if Path(filename).name != filename or "/" in filename or "\\" in filename:
        raise SourceValidationError(
            f"Filename '{filename}' must not contain directory separators."
        )
    return filename


@dataclass(frozen=True)
class ManualImportRequest:
    """Input metadata for importing an already-downloaded permitted source file."""

    source_path: Path
    source_id: str
    source_url: str
    retrieved_at: Optional[str] = None
    publication_date: Optional[str] = None
    source_document_id: Optional[str] = None
    permission_confirmed: bool = False
    permission_reference: Optional[str] = None
    permission_confirmed_date: Optional[str] = None
    notes: Optional[str] = None


@dataclass(frozen=True)
class ManualImportResult:
    """Structured provenance record produced for each manually imported file."""

    source_id: str
    regulator: str
    source_verification_status: str
    source_url: str
    retrieved_at: str
    publication_date: Optional[str]
    source_document_id: Optional[str]
    original_filename: str
    imported_path: str
    metadata_path: str
    acquisition_method: str
    is_synthetic: bool
    permission_confirmed: bool
    permission_reference: Optional[str]
    permission_confirmed_date: Optional[str]
    notes: Optional[str]
    imported_at: str


def import_manual_file(
    request: ManualImportRequest,
    register: SourceRegister,
    destination_dir: Path,
) -> ManualImportResult:
    """Copy a permitted local file into destination_dir with a provenance sidecar.

    Original source files are never modified or executed. Missing optional fields
    (such as publication_date or source_document_id) stay None rather than being
    invented. Existing destination files are not silently overwritten.
    """
    source = register.get_source(request.source_id)
    source.ensure_manual_import_allowed(
        permission_confirmed=request.permission_confirmed,
        permission_reference=request.permission_reference,
        permission_confirmed_date=request.permission_confirmed_date,
    )

    validated_url = validate_http_url(request.source_url, field_name="source_url")

    src_path = Path(request.source_path)
    if not src_path.exists() or not src_path.is_file():
        raise SourceValidationError(
            f"Manual import source file does not exist or is not a file: {src_path}"
        )

    safe_name = _sanitize_filename(src_path.name)
    retrieved_at = request.retrieved_at.strip() if request.retrieved_at else _utc_now_iso()
    if not retrieved_at:
        retrieved_at = _utc_now_iso()

    imported_at = _utc_now_iso()
    target_dir = Path(destination_dir) / source.source_id
    target_path = target_dir / safe_name
    metadata_path = target_dir / f"{safe_name}.provenance.json"

    if target_path.exists() or metadata_path.exists():
        raise FileExistsError(
            f"Destination already contains '{safe_name}' or its provenance sidecar "
            f"under '{target_dir}'. Refusing to overwrite silently."
        )

    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_path, target_path)

    result = ManualImportResult(
        source_id=source.source_id,
        regulator=source.regulator,
        source_verification_status=source.verification_status.value,
        source_url=validated_url,
        retrieved_at=retrieved_at,
        publication_date=(
            request.publication_date.strip()
            if request.publication_date and request.publication_date.strip()
            else None
        ),
        source_document_id=(
            request.source_document_id.strip()
            if request.source_document_id and request.source_document_id.strip()
            else None
        ),
        original_filename=safe_name,
        imported_path=str(target_path),
        metadata_path=str(metadata_path),
        acquisition_method="manual_import",
        is_synthetic=False,
        permission_confirmed=request.permission_confirmed,
        permission_reference=(
            request.permission_reference.strip()
            if isinstance(request.permission_reference, str)
            and request.permission_reference.strip()
            else None
        ),
        permission_confirmed_date=(
            request.permission_confirmed_date.strip()
            if isinstance(request.permission_confirmed_date, str)
            and request.permission_confirmed_date.strip()
            else None
        ),
        notes=(
            request.notes.strip()
            if request.notes and request.notes.strip()
            else None
        ),
        imported_at=imported_at,
    )

    metadata_path.write_text(
        json.dumps(asdict(result), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return result
