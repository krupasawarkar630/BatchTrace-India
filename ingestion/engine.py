"""Idempotent file ingestion engine with SHA-256 deduplication and quarantine.

Preserves all Prompt 5 source-register and auditable permission protections.
Accepted files are archived read-only with deterministic internal document IDs
and provenance sidecars. A file is considered a duplicate ONLY if an earlier copy
with the same SHA-256 hash was successfully ACCEPTED; previously QUARANTINED or
REJECTED attempts never block later valid re-ingestion.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
import shutil
import stat
from typing import Optional
import uuid

from ingestion.sources import (
    SourcePermissionError,
    SourceRecord,
    SourceRegister,
    SourceValidationError,
    validate_http_url,
)
from ingestion.validators import (
    DEFAULT_MAX_FILE_SIZE_BYTES,
    IngestionErrorCode,
    make_document_id,
    sanitize_filename,
    validate_file,
)

MANIFEST_FILENAME = "ingestion_manifest.jsonl"


class IngestionStatus(str, Enum):
    """Explicit outcome status for an ingestion attempt."""

    ACCEPTED = "ACCEPTED"
    DUPLICATE = "DUPLICATE"
    QUARANTINED = "QUARANTINED"
    REJECTED = "REJECTED"


@dataclass(frozen=True)
class IngestionConfig:
    """Configuration for the local file ingestion engine."""

    storage_root: Path
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES
    max_xlsx_uncompressed_bytes: Optional[int] = None
    is_synthetic: bool = False

    @property
    def accepted_dir(self) -> Path:
        return Path(self.storage_root) / "accepted"

    @property
    def quarantine_dir(self) -> Path:
        return Path(self.storage_root) / "quarantine"

    @property
    def manifest_path(self) -> Path:
        return Path(self.storage_root) / "manifests" / MANIFEST_FILENAME


@dataclass(frozen=True)
class IngestionRequest:
    """Input describing a permitted local file to ingest."""

    file_path: Path
    source_id: str
    source_url: str
    retrieved_at: Optional[str] = None
    publication_date: Optional[str] = None
    source_document_id: Optional[str] = None
    permission_confirmed: bool = False
    permission_reference: Optional[str] = None
    permission_confirmed_date: Optional[str] = None
    notes: Optional[str] = None
    ingestion_run_id: Optional[str] = None


@dataclass(frozen=True)
class IngestionRecord:
    """Structured audit record written to the manifest and provenance sidecars."""

    ingestion_run_id: str
    status: str
    document_id: Optional[str]
    source_id: str
    regulator: Optional[str]
    source_verification_status: Optional[str]
    source_document_id: Optional[str]
    original_filename: str
    source_url: Optional[str]
    retrieved_at: str
    publication_date: Optional[str]
    ingested_at: str
    sha256_hash: Optional[str]
    file_size_bytes: int
    detected_type: Optional[str]
    mime_type: Optional[str]
    stored_path: Optional[str]
    metadata_path: Optional[str]
    duplicate_of_document_id: Optional[str]
    error_code: Optional[str]
    error_detail: Optional[str]
    permission_confirmed: bool
    permission_reference: Optional[str]
    permission_confirmed_date: Optional[str]
    is_synthetic: bool
    notes: Optional[str]


@dataclass(frozen=True)
class IngestionBatchResult:
    """Aggregated results and reconciled counts for a batch ingestion run."""

    ingestion_run_id: str
    records: tuple[IngestionRecord, ...]
    discovered: int
    accepted: int
    duplicates: int
    quarantined: int
    rejected: int


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean_optional(value: Optional[str]) -> Optional[str]:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"run_{stamp}_{uuid.uuid4().hex[:8]}"


def _set_read_only(path: Path) -> None:
    """Make an archived or quarantined copy read-only to prevent accidental edits."""
    if os.name == "nt":
        os.chmod(path, stat.S_IREAD)
    else:
        os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def _append_manifest(manifest_path: Path, record: IngestionRecord) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")


def _write_sidecar(metadata_path: Path, record: IngestionRecord) -> None:
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.write_text(
        json.dumps(asdict(record), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def load_accepted_hashes(manifest_path: Path) -> dict[str, str]:
    """Return {sha256_hash: document_id} for previously ACCEPTED files ONLY.

    QUARANTINED and REJECTED records are intentionally excluded so failed
    attempts never prevent a later valid re-ingestion.
    """
    if not manifest_path.is_file():
        return {}

    accepted: dict[str, str] = {}
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        entry = json.loads(raw)
        if entry.get("status") == IngestionStatus.ACCEPTED.value:
            file_hash = entry.get("sha256_hash")
            doc_id = entry.get("document_id")
            if isinstance(file_hash, str) and isinstance(doc_id, str):
                accepted.setdefault(file_hash, doc_id)
    return accepted


def ingest_file(
    request: IngestionRequest,
    register: SourceRegister,
    config: IngestionConfig,
    *,
    accepted_hashes: Optional[dict[str, str]] = None,
) -> IngestionRecord:
    """Validate, deduplicate, archive (read-only), or quarantine a single file.

    Preserves caller's original file untouched and never executes uploaded content.
    Every outcome (ACCEPTED, DUPLICATE, QUARANTINED, REJECTED) is recorded in the
    append-only ingestion manifest for full traceability.
    """
    run_id = _clean_optional(request.ingestion_run_id) or _new_run_id()
    ingested_at = _utc_now_iso()
    retrieved_at = _clean_optional(request.retrieved_at) or ingested_at
    publication_date = _clean_optional(request.publication_date)
    source_document_id = _clean_optional(request.source_document_id)
    permission_ref = _clean_optional(request.permission_reference)
    permission_date = _clean_optional(request.permission_confirmed_date)
    notes = _clean_optional(request.notes)
    original_filename = Path(request.file_path).name

    def _finish_rejected(
        *,
        error_code: IngestionErrorCode,
        error_detail: str,
        source: Optional[SourceRecord] = None,
        validated_url: Optional[str] = None,
    ) -> IngestionRecord:
        record = IngestionRecord(
            ingestion_run_id=run_id,
            status=IngestionStatus.REJECTED.value,
            document_id=None,
            source_id=request.source_id,
            regulator=source.regulator if source else None,
            source_verification_status=(
                source.verification_status.value if source else None
            ),
            source_document_id=source_document_id,
            original_filename=original_filename,
            source_url=validated_url,
            retrieved_at=retrieved_at,
            publication_date=publication_date,
            ingested_at=ingested_at,
            sha256_hash=None,
            file_size_bytes=0,
            detected_type=None,
            mime_type=None,
            stored_path=None,
            metadata_path=None,
            duplicate_of_document_id=None,
            error_code=error_code.value,
            error_detail=error_detail,
            permission_confirmed=request.permission_confirmed is True,
            permission_reference=permission_ref,
            permission_confirmed_date=permission_date,
            is_synthetic=config.is_synthetic,
            notes=notes,
        )
        _append_manifest(config.manifest_path, record)
        return record

    # 1. Source registration & permission checks (preserves all Prompt 5 safeguards).
    try:
        source = register.get_source(request.source_id)
    except SourceValidationError as exc:
        return _finish_rejected(
            error_code=IngestionErrorCode.SOURCE_INVALID,
            error_detail=str(exc),
        )

    try:
        source.ensure_manual_import_allowed(
            permission_confirmed=request.permission_confirmed,
            permission_reference=request.permission_reference,
            permission_confirmed_date=request.permission_confirmed_date,
        )
    except SourcePermissionError as exc:
        return _finish_rejected(
            error_code=IngestionErrorCode.PERMISSION_DENIED,
            error_detail=str(exc),
            source=source,
        )
    except SourceValidationError as exc:
        return _finish_rejected(
            error_code=IngestionErrorCode.SOURCE_INVALID,
            error_detail=str(exc),
            source=source,
        )

    try:
        validated_url = validate_http_url(request.source_url, field_name="source_url")
    except SourceValidationError as exc:
        return _finish_rejected(
            error_code=IngestionErrorCode.SOURCE_INVALID,
            error_detail=str(exc),
            source=source,
        )

    # 2. Content, size, signature, and safety validation.
    validation = validate_file(
        Path(request.file_path),
        max_file_size_bytes=config.max_file_size_bytes,
        max_xlsx_uncompressed_bytes=config.max_xlsx_uncompressed_bytes,
    )

    if not validation.valid:
        if validation.error_code in (
            IngestionErrorCode.FILE_NOT_FOUND,
            IngestionErrorCode.NOT_A_REGULAR_FILE,
        ):
            return _finish_rejected(
                error_code=validation.error_code,
                error_detail=validation.error_detail or "File unavailable.",
                source=source,
                validated_url=validated_url,
            )

        # Route unsupported, empty, oversized, malformed, or suspicious files to quarantine.
        safe_name = sanitize_filename(original_filename) or "invalid_filename"
        quarantine_dir = config.quarantine_dir / source.source_id
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        unique_prefix = f"{run_id}_{uuid.uuid4().hex[:6]}"
        stored_path: Optional[Path] = None
        metadata_path = quarantine_dir / f"{unique_prefix}_{safe_name}.provenance.json"

        # Avoid duplicating oversized files onto disk while still keeping full traceability.
        if (
            validation.error_code is not IngestionErrorCode.FILE_TOO_LARGE
            and validation.error_code is not IngestionErrorCode.INVALID_FILENAME
            and Path(request.file_path).is_file()
        ):
            candidate = quarantine_dir / f"{unique_prefix}_{safe_name}"
            shutil.copy2(request.file_path, candidate)
            _set_read_only(candidate)
            stored_path = candidate

        record = IngestionRecord(
            ingestion_run_id=run_id,
            status=IngestionStatus.QUARANTINED.value,
            document_id=None,
            source_id=source.source_id,
            regulator=source.regulator,
            source_verification_status=source.verification_status.value,
            source_document_id=source_document_id,
            original_filename=original_filename,
            source_url=validated_url,
            retrieved_at=retrieved_at,
            publication_date=publication_date,
            ingested_at=ingested_at,
            sha256_hash=validation.sha256_hash,
            file_size_bytes=validation.file_size_bytes,
            detected_type=validation.detected_type,
            mime_type=validation.mime_type,
            stored_path=str(stored_path) if stored_path is not None else None,
            metadata_path=str(metadata_path),
            duplicate_of_document_id=None,
            error_code=validation.error_code.value if validation.error_code else None,
            error_detail=validation.error_detail,
            permission_confirmed=request.permission_confirmed is True,
            permission_reference=permission_ref,
            permission_confirmed_date=permission_date,
            is_synthetic=config.is_synthetic,
            notes=notes,
        )
        _write_sidecar(metadata_path, record)
        _append_manifest(config.manifest_path, record)
        return record

    assert validation.sha256_hash is not None
    known_accepted = (
        load_accepted_hashes(config.manifest_path)
        if accepted_hashes is None
        else accepted_hashes
    )

    # 3. Duplicate check (strictly against previously ACCEPTED hashes only).
    existing_doc_id = known_accepted.get(validation.sha256_hash)
    if existing_doc_id is not None:
        record = IngestionRecord(
            ingestion_run_id=run_id,
            status=IngestionStatus.DUPLICATE.value,
            document_id=existing_doc_id,
            source_id=source.source_id,
            regulator=source.regulator,
            source_verification_status=source.verification_status.value,
            source_document_id=source_document_id,
            original_filename=original_filename,
            source_url=validated_url,
            retrieved_at=retrieved_at,
            publication_date=publication_date,
            ingested_at=ingested_at,
            sha256_hash=validation.sha256_hash,
            file_size_bytes=validation.file_size_bytes,
            detected_type=validation.detected_type,
            mime_type=validation.mime_type,
            stored_path=None,
            metadata_path=None,
            duplicate_of_document_id=existing_doc_id,
            error_code=None,
            error_detail=(
                f"Content hash matches previously accepted document '{existing_doc_id}'."
            ),
            permission_confirmed=request.permission_confirmed is True,
            permission_reference=permission_ref,
            permission_confirmed_date=permission_date,
            is_synthetic=config.is_synthetic,
            notes=notes,
        )
        _append_manifest(config.manifest_path, record)
        return record

    # 4. Archive accepted original file read-only with deterministic document ID.
    document_id = make_document_id(source.source_id, validation.sha256_hash)
    safe_name = sanitize_filename(original_filename)
    assert safe_name is not None

    archive_dir = config.accepted_dir / source.source_id / document_id
    target_path = archive_dir / safe_name
    metadata_path = archive_dir / f"{safe_name}.provenance.json"

    if target_path.exists() or metadata_path.exists():
        # Never overwrite an existing accepted file silently.
        return _finish_rejected(
            error_code=IngestionErrorCode.ARCHIVE_ERROR,
            error_detail=(
                f"Accepted archive path already exists for '{document_id}'. "
                "Refusing to overwrite silently."
            ),
            source=source,
            validated_url=validated_url,
        )

    archive_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(request.file_path, target_path)
    _set_read_only(target_path)

    record = IngestionRecord(
        ingestion_run_id=run_id,
        status=IngestionStatus.ACCEPTED.value,
        document_id=document_id,
        source_id=source.source_id,
        regulator=source.regulator,
        source_verification_status=source.verification_status.value,
        source_document_id=source_document_id,
        original_filename=safe_name,
        source_url=validated_url,
        retrieved_at=retrieved_at,
        publication_date=publication_date,
        ingested_at=ingested_at,
        sha256_hash=validation.sha256_hash,
        file_size_bytes=validation.file_size_bytes,
        detected_type=validation.detected_type,
        mime_type=validation.mime_type,
        stored_path=str(target_path),
        metadata_path=str(metadata_path),
        duplicate_of_document_id=None,
        error_code=None,
        error_detail=None,
        permission_confirmed=request.permission_confirmed is True,
        permission_reference=permission_ref,
        permission_confirmed_date=permission_date,
        is_synthetic=config.is_synthetic,
        notes=notes,
    )
    _write_sidecar(metadata_path, record)
    _append_manifest(config.manifest_path, record)
    known_accepted[validation.sha256_hash] = document_id
    return record


def ingest_files(
    requests: list[IngestionRequest] | tuple[IngestionRequest, ...],
    register: SourceRegister,
    config: IngestionConfig,
    *,
    ingestion_run_id: Optional[str] = None,
) -> IngestionBatchResult:
    """Ingest a batch of permitted local files idempotently and reconcile counts."""
    run_id = _clean_optional(ingestion_run_id) or _new_run_id()
    accepted_hashes = load_accepted_hashes(config.manifest_path)

    records: list[IngestionRecord] = []
    counts = {
        IngestionStatus.ACCEPTED.value: 0,
        IngestionStatus.DUPLICATE.value: 0,
        IngestionStatus.QUARANTINED.value: 0,
        IngestionStatus.REJECTED.value: 0,
    }

    for req in requests:
        scoped_req = (
            req
            if req.ingestion_run_id is not None
            else IngestionRequest(
                file_path=req.file_path,
                source_id=req.source_id,
                source_url=req.source_url,
                retrieved_at=req.retrieved_at,
                publication_date=req.publication_date,
                source_document_id=req.source_document_id,
                permission_confirmed=req.permission_confirmed,
                permission_reference=req.permission_reference,
                permission_confirmed_date=req.permission_confirmed_date,
                notes=req.notes,
                ingestion_run_id=run_id,
            )
        )
        record = ingest_file(
            scoped_req,
            register,
            config,
            accepted_hashes=accepted_hashes,
        )
        records.append(record)
        counts[record.status] += 1

    return IngestionBatchResult(
        ingestion_run_id=run_id,
        records=tuple(records),
        discovered=len(requests),
        accepted=counts[IngestionStatus.ACCEPTED.value],
        duplicates=counts[IngestionStatus.DUPLICATE.value],
        quarantined=counts[IngestionStatus.QUARANTINED.value],
        rejected=counts[IngestionStatus.REJECTED.value],
    )
