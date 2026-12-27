"""Local, pure-Python Bronze layer transformation module for BatchTrace India.

Mirrors the append-only Bronze contract executed in Databricks PySpark/Delta
(`databricks/bronze_ingestion.py`) so transformation rules, provenance
preservation, malformed-record capture, duplicate identification, and run
metrics can be thoroughly unit-tested without requiring Spark or paid services.

Actual Delta Lake / PySpark execution runs in Databricks only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Iterable, Optional
import uuid

IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

DEFAULT_MANIFEST_TABLE = "bronze_ingestion_manifest"
DEFAULT_DOCUMENTS_TABLE = "bronze_documents"
DEFAULT_BATCH_RECORDS_TABLE = "bronze_raw_batch_records"
DEFAULT_RUNS_TABLE = "bronze_pipeline_runs"


class BronzeConfigError(ValueError):
    """Raised when Bronze catalog, schema, table, or volume configuration is invalid."""


def validate_sql_identifier(value: str, *, field_name: str) -> str:
    """Validate a strict SQL identifier without placeholders or injection characters."""
    if not isinstance(value, str) or not value.strip():
        raise BronzeConfigError(f"'{field_name}' must be a non-empty SQL identifier.")
    cleaned = value.strip()
    if "<" in cleaned or ">" in cleaned:
        raise BronzeConfigError(
            f"'{field_name}' still contains placeholder syntax: '{cleaned}'."
        )
    if not IDENTIFIER_RE.fullmatch(cleaned):
        raise BronzeConfigError(
            f"Invalid SQL identifier for '{field_name}': '{cleaned}'. "
            "Must match ^[A-Za-z_][A-Za-z0-9_]*$."
        )
    return cleaned


def validate_volume_path(value: str) -> str:
    """Validate an explicitly configured Unity Catalog Volume or storage path."""
    if not isinstance(value, str) or not value.strip():
        raise BronzeConfigError("'volume_path' must be explicitly configured.")
    cleaned = value.strip()
    if "<" in cleaned or ">" in cleaned:
        raise BronzeConfigError(
            f"'volume_path' still contains placeholder syntax: '{cleaned}'."
        )
    if any(ch.isspace() for ch in cleaned):
        raise BronzeConfigError("'volume_path' must not contain whitespace.")
    if "\\" in cleaned:
        raise BronzeConfigError("'volume_path' must not contain backslashes ('\\').")
    if not cleaned.startswith("/"):
        raise BronzeConfigError(
            "'volume_path' must be an absolute workspace/Volume path starting with '/'."
        )
    if ".." in cleaned.split("/"):
        raise BronzeConfigError("'volume_path' must not contain path traversal ('..').")
    return cleaned.rstrip("/") or "/"


def resolve_volume_file(base_volume: str, relative_path: str) -> str:
    """Safely join a validated Volume base path and a relative file path.

    Rejects empty paths, placeholders, backslashes, internal whitespace, and
    parent-directory traversal ('..').
    """
    base = validate_volume_path(base_volume)
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise BronzeConfigError("'relative_path' must be a non-empty path.")
    cleaned = relative_path.strip()
    if "<" in cleaned or ">" in cleaned:
        raise BronzeConfigError(
            f"'relative_path' still contains placeholder syntax: '{cleaned}'."
        )
    if any(ch.isspace() for ch in cleaned):
        raise BronzeConfigError("'relative_path' must not contain whitespace.")
    if "\\" in cleaned:
        raise BronzeConfigError("'relative_path' must not contain backslashes ('\\').")
    rel = cleaned.lstrip("/")
    if not rel or ".." in rel.split("/"):
        raise BronzeConfigError(f"Unsafe or empty relative path: '{relative_path}'.")
    return f"{base.rstrip('/')}/{rel}"


@dataclass(frozen=True)
class BronzeConfig:
    """Configurable Bronze target coordinates (no invented workspace identifiers)."""

    catalog: str
    schema_bronze: str
    volume_path: str
    manifest_table: str = DEFAULT_MANIFEST_TABLE
    documents_table: str = DEFAULT_DOCUMENTS_TABLE
    batch_records_table: str = DEFAULT_BATCH_RECORDS_TABLE
    runs_table: str = DEFAULT_RUNS_TABLE

    def __post_init__(self) -> None:
        validate_sql_identifier(self.catalog, field_name="catalog")
        validate_sql_identifier(self.schema_bronze, field_name="schema_bronze")
        validate_volume_path(self.volume_path)
        validate_sql_identifier(self.manifest_table, field_name="manifest_table")
        validate_sql_identifier(self.documents_table, field_name="documents_table")
        validate_sql_identifier(
            self.batch_records_table, field_name="batch_records_table"
        )
        validate_sql_identifier(self.runs_table, field_name="runs_table")

    @property
    def qualified_manifest_table(self) -> str:
        return f"`{self.catalog}`.`{self.schema_bronze}`.`{self.manifest_table}`"

    @property
    def qualified_documents_table(self) -> str:
        return f"`{self.catalog}`.`{self.schema_bronze}`.`{self.documents_table}`"

    @property
    def qualified_batch_records_table(self) -> str:
        return f"`{self.catalog}`.`{self.schema_bronze}`.`{self.batch_records_table}`"

    @property
    def qualified_runs_table(self) -> str:
        return f"`{self.catalog}`.`{self.schema_bronze}`.`{self.runs_table}`"

    @property
    def unquoted_manifest_table(self) -> str:
        return f"{self.catalog}.{self.schema_bronze}.{self.manifest_table}"

    @property
    def unquoted_documents_table(self) -> str:
        return f"{self.catalog}.{self.schema_bronze}.{self.documents_table}"

    @property
    def unquoted_batch_records_table(self) -> str:
        return f"{self.catalog}.{self.schema_bronze}.{self.batch_records_table}"

    @property
    def unquoted_runs_table(self) -> str:
        return f"{self.catalog}.{self.schema_bronze}.{self.runs_table}"


@dataclass(frozen=True)
class BronzeRunMetrics:
    """Reconciled metrics for a single Bronze ingestion run."""

    ingestion_run_id: str
    discovered: int
    accepted: int
    duplicates: int
    rejected: int
    written: int
    manifest_rows_written: int
    document_rows_written: int
    batch_rows_written: int
    malformed_manifest_lines: int
    malformed_batch_lines: int


@dataclass(frozen=True)
class BronzePreparationResult:
    """Append-only Bronze row payloads ready for Delta writes in Databricks."""

    manifest_rows: tuple[dict[str, Any], ...]
    document_rows: tuple[dict[str, Any], ...]
    batch_rows: tuple[dict[str, Any], ...]
    run_summary: dict[str, Any]
    metrics: BronzeRunMetrics


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"bronze_{stamp}_{uuid.uuid4().hex[:8]}"


def _opt_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return str(value)


def _opt_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    return None


def _opt_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    return None


def _raw_batch_record_id(
    document_id: Optional[str],
    page_number: Optional[int],
    raw_line: str,
) -> str:
    key = f"{document_id or ''}|{page_number if page_number is not None else ''}|{raw_line}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return f"rawbatch_{digest[:24]}"


def _parse_json_object(raw_line: str) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    try:
        parsed = json.loads(raw_line)
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON: {exc.msg} (pos {exc.pos})"
    if not isinstance(parsed, dict):
        return None, f"Expected JSON object, got {type(parsed).__name__}."
    return parsed, None


def prepare_bronze_batch(
    manifest_lines: Iterable[str],
    *,
    config: BronzeConfig,
    raw_batch_lines: Optional[Iterable[str]] = None,
    existing_accepted_hashes: Optional[Iterable[str]] = None,
    existing_batch_record_ids: Optional[Iterable[str]] = None,
    ingestion_run_id: Optional[str] = None,
    bronze_ingested_at: Optional[str] = None,
) -> BronzePreparationResult:
    """Transform validated ingestion manifest JSONL (and optional raw batch JSONL)
    into append-only Bronze row payloads without dropping malformed records.

    Safe re-run semantics:
    - Every manifest event (including duplicates and malformed lines) is appended
      to `bronze_ingestion_manifest` with `is_duplicate_in_bronze` and
      `parse_status` preserved.
    - Only NEW accepted content hashes (not in `existing_accepted_hashes` and not
      already seen in this batch) are appended to `bronze_documents`.
    - Only NEW raw batch record IDs (not in `existing_batch_record_ids` and not
      already seen in this batch) are appended to `bronze_raw_batch_records`.
    - Malformed lines are NEVER silently dropped; they are preserved verbatim in
      `raw_record_json` with `parse_status='MALFORMED'` and counted in `rejected`.
    """
    run_id = _opt_str(ingestion_run_id) or _new_run_id()
    ingested_at = _opt_str(bronze_ingested_at) or _utc_now_iso()

    seen_accepted_hashes = {
        h.strip() for h in (existing_accepted_hashes or ()) if isinstance(h, str) and h.strip()
    }
    seen_batch_ids = {
        b.strip() for b in (existing_batch_record_ids or ()) if isinstance(b, str) and b.strip()
    }

    manifest_rows: list[dict[str, Any]] = []
    document_rows: list[dict[str, Any]] = []
    batch_rows: list[dict[str, Any]] = []

    discovered = 0
    accepted = 0
    duplicates = 0
    rejected = 0
    malformed_manifest_lines = 0
    malformed_batch_lines = 0

    for line_index, raw_line in enumerate(manifest_lines, start=1):
        stripped = raw_line.rstrip("\r\n")
        if not stripped.strip():
            continue
        discovered += 1

        parsed, parse_error = _parse_json_object(stripped)
        if parsed is None:
            malformed_manifest_lines += 1
            rejected += 1
            manifest_rows.append(
                {
                    "bronze_ingestion_run_id": run_id,
                    "bronze_ingested_at": ingested_at,
                    "manifest_line_number": line_index,
                    "parse_status": "MALFORMED",
                    "parse_error": parse_error,
                    "source_ingestion_run_id": None,
                    "manifest_status": "MALFORMED",
                    "document_id": None,
                    "source_id": None,
                    "regulator": None,
                    "source_verification_status": None,
                    "source_document_id": None,
                    "source_filename": None,
                    "source_url": None,
                    "retrieved_at": None,
                    "publication_date": None,
                    "content_hash": None,
                    "file_size_bytes": None,
                    "detected_type": None,
                    "mime_type": None,
                    "stored_path": None,
                    "metadata_path": None,
                    "duplicate_of_document_id": None,
                    "error_code": "MALFORMED_MANIFEST_LINE",
                    "error_detail": parse_error,
                    "permission_confirmed": None,
                    "permission_reference": None,
                    "permission_confirmed_date": None,
                    "is_synthetic": None,
                    "is_duplicate_in_bronze": False,
                    "notes": None,
                    "raw_record_json": stripped,
                }
            )
            continue

        manifest_status = (_opt_str(parsed.get("status")) or "UNKNOWN").upper()
        content_hash = _opt_str(parsed.get("sha256_hash"))
        document_id = _opt_str(parsed.get("document_id"))
        source_id = _opt_str(parsed.get("source_id"))
        source_filename = _opt_str(parsed.get("original_filename"))
        is_duplicate = False

        if manifest_status == "ACCEPTED":
            if not content_hash or not document_id or not source_id:
                malformed_manifest_lines += 1
                rejected += 1
                parse_status = "MALFORMED"
                parse_error = (
                    "ACCEPTED manifest record missing required field(s): "
                    "sha256_hash, document_id, or source_id."
                )
            elif content_hash in seen_accepted_hashes:
                is_duplicate = True
                duplicates += 1
                parse_status = "OK"
            else:
                accepted += 1
                parse_status = "OK"
                seen_accepted_hashes.add(content_hash)
                document_rows.append(
                    {
                        "bronze_ingestion_run_id": run_id,
                        "bronze_ingested_at": ingested_at,
                        "document_id": document_id,
                        "source_id": source_id,
                        "regulator": _opt_str(parsed.get("regulator")),
                        "source_verification_status": _opt_str(
                            parsed.get("source_verification_status")
                        ),
                        "source_document_id": _opt_str(parsed.get("source_document_id")),
                        "source_filename": source_filename,
                        "source_url": _opt_str(parsed.get("source_url")),
                        "retrieved_at": _opt_str(parsed.get("retrieved_at")),
                        "publication_date": _opt_str(parsed.get("publication_date")),
                        "content_hash": content_hash,
                        "file_size_bytes": _opt_int(parsed.get("file_size_bytes")),
                        "detected_type": _opt_str(parsed.get("detected_type")),
                        "mime_type": _opt_str(parsed.get("mime_type")),
                        "stored_path": _opt_str(parsed.get("stored_path")),
                        "metadata_path": _opt_str(parsed.get("metadata_path")),
                        "permission_confirmed": _opt_bool(
                            parsed.get("permission_confirmed")
                        ),
                        "permission_reference": _opt_str(
                            parsed.get("permission_reference")
                        ),
                        "permission_confirmed_date": _opt_str(
                            parsed.get("permission_confirmed_date")
                        ),
                        "is_synthetic": _opt_bool(parsed.get("is_synthetic")),
                        "notes": _opt_str(parsed.get("notes")),
                        "raw_manifest_json": stripped,
                    }
                )
        elif manifest_status == "DUPLICATE":
            is_duplicate = True
            duplicates += 1
            parse_status = "OK"
        elif manifest_status in ("QUARANTINED", "REJECTED"):
            rejected += 1
            parse_status = "OK"
        else:
            malformed_manifest_lines += 1
            rejected += 1
            parse_status = "MALFORMED"
            parse_error = f"Unrecognized manifest status '{manifest_status}'."

        manifest_error_code = _opt_str(parsed.get("error_code"))
        manifest_error_detail = _opt_str(parsed.get("error_detail"))
        if parse_status == "MALFORMED":
            manifest_error_code = manifest_error_code or "MALFORMED_MANIFEST_RECORD"
            manifest_error_detail = manifest_error_detail or parse_error

        manifest_rows.append(
            {
                "bronze_ingestion_run_id": run_id,
                "bronze_ingested_at": ingested_at,
                "manifest_line_number": line_index,
                "parse_status": parse_status,
                "parse_error": parse_error,
                "source_ingestion_run_id": _opt_str(parsed.get("ingestion_run_id")),
                "manifest_status": manifest_status,
                "document_id": document_id,
                "source_id": source_id,
                "regulator": _opt_str(parsed.get("regulator")),
                "source_verification_status": _opt_str(
                    parsed.get("source_verification_status")
                ),
                "source_document_id": _opt_str(parsed.get("source_document_id")),
                "source_filename": source_filename,
                "source_url": _opt_str(parsed.get("source_url")),
                "retrieved_at": _opt_str(parsed.get("retrieved_at")),
                "publication_date": _opt_str(parsed.get("publication_date")),
                "content_hash": content_hash,
                "file_size_bytes": _opt_int(parsed.get("file_size_bytes")),
                "detected_type": _opt_str(parsed.get("detected_type")),
                "mime_type": _opt_str(parsed.get("mime_type")),
                "stored_path": _opt_str(parsed.get("stored_path")),
                "metadata_path": _opt_str(parsed.get("metadata_path")),
                "duplicate_of_document_id": _opt_str(
                    parsed.get("duplicate_of_document_id")
                ),
                "error_code": manifest_error_code,
                "error_detail": manifest_error_detail,
                "permission_confirmed": _opt_bool(parsed.get("permission_confirmed")),
                "permission_reference": _opt_str(parsed.get("permission_reference")),
                "permission_confirmed_date": _opt_str(
                    parsed.get("permission_confirmed_date")
                ),
                "is_synthetic": _opt_bool(parsed.get("is_synthetic")),
                "is_duplicate_in_bronze": is_duplicate,
                "notes": _opt_str(parsed.get("notes")),
                "raw_record_json": stripped,
            }
        )

    if raw_batch_lines is not None:
        for line_index, raw_line in enumerate(raw_batch_lines, start=1):
            stripped = raw_line.rstrip("\r\n")
            if not stripped.strip():
                continue
            discovered += 1

            parsed, parse_error = _parse_json_object(stripped)
            if parsed is None:
                raw_id = _raw_batch_record_id(None, line_index, stripped)
                if raw_id in seen_batch_ids:
                    duplicates += 1
                    continue
                seen_batch_ids.add(raw_id)
                malformed_batch_lines += 1
                rejected += 1
                batch_rows.append(
                    {
                        "bronze_ingestion_run_id": run_id,
                        "bronze_ingested_at": ingested_at,
                        "raw_batch_record_id": raw_id,
                        "batch_line_number": line_index,
                        "parse_status": "MALFORMED",
                        "parse_error": parse_error,
                        "document_id": None,
                        "source_id": None,
                        "source_filename": None,
                        "content_hash": None,
                        "page_number": None,
                        "is_synthetic": None,
                        "raw_record_json": stripped,
                    }
                )
                continue

            document_id = _opt_str(parsed.get("document_id"))
            page_number = _opt_int(parsed.get("page_number"))
            raw_id = _raw_batch_record_id(document_id, page_number, stripped)
            if raw_id in seen_batch_ids:
                duplicates += 1
                continue
            seen_batch_ids.add(raw_id)
            accepted += 1
            batch_rows.append(
                {
                    "bronze_ingestion_run_id": run_id,
                    "bronze_ingested_at": ingested_at,
                    "raw_batch_record_id": raw_id,
                    "batch_line_number": line_index,
                    "parse_status": "OK",
                    "parse_error": None,
                    "document_id": document_id,
                    "source_id": _opt_str(parsed.get("source_id")),
                    "source_filename": _opt_str(parsed.get("source_filename")),
                    "content_hash": _opt_str(parsed.get("content_hash")),
                    "page_number": page_number,
                    "is_synthetic": _opt_bool(parsed.get("is_synthetic")),
                    "raw_record_json": stripped,
                }
            )

    written = len(manifest_rows) + len(document_rows) + len(batch_rows)
    metrics = BronzeRunMetrics(
        ingestion_run_id=run_id,
        discovered=discovered,
        accepted=accepted,
        duplicates=duplicates,
        rejected=rejected,
        written=written,
        manifest_rows_written=len(manifest_rows),
        document_rows_written=len(document_rows),
        batch_rows_written=len(batch_rows),
        malformed_manifest_lines=malformed_manifest_lines,
        malformed_batch_lines=malformed_batch_lines,
    )
    run_summary = {
        "bronze_ingestion_run_id": run_id,
        "bronze_ingested_at": ingested_at,
        "target_catalog": config.catalog,
        "target_schema": config.schema_bronze,
        "volume_path": config.volume_path,
        "discovered": metrics.discovered,
        "accepted": metrics.accepted,
        "duplicates": metrics.duplicates,
        "rejected": metrics.rejected,
        "written": metrics.written,
        "manifest_rows_written": metrics.manifest_rows_written,
        "document_rows_written": metrics.document_rows_written,
        "batch_rows_written": metrics.batch_rows_written,
        "malformed_manifest_lines": metrics.malformed_manifest_lines,
        "malformed_batch_lines": metrics.malformed_batch_lines,
        "execution_status": "PREPARED",
    }
    return BronzePreparationResult(
        manifest_rows=tuple(manifest_rows),
        document_rows=tuple(document_rows),
        batch_rows=tuple(batch_rows),
        run_summary=run_summary,
        metrics=metrics,
    )
