"""Local, pure-Python Silver transformation and data-quality module for BatchTrace India.

Mirrors the idempotent Silver contract executed in Databricks PySpark/Delta
(`databricks/silver_transformation.py`) so normalization, required-vs-optional
validation, safe date parsing, batch-number normalization, relationship checks,
deduplication, quarantine routing, and quality-metric reconciliation can be
thoroughly unit-tested locally without requiring Spark or paid services.

Rules enforced:
- Missing optional metadata (title, agency, category, publication_date,
  source_document_id, manufacturing_date, expiry_date, failure_reason,
  reporting_lab, alert_month, list_type) NEVER causes record rejection.
- Original values are preserved whenever normalization changes formatting or fails.
- Ambiguous numeric dates (e.g., 03/04/2026) stay null with an explicit parse error.
- Different manufacturers can share the same batch number — batch number alone is
  never treated as a globally unique key.
- Alternate-source documents sharing a `file_hash` with an earlier winner are
  recorded in `document_alias_rows` (never silently erased), and child pages/batches
  referencing the losing `document_id` resolve deterministically to the canonical
  `document_id` while retaining `original_document_id`.
- Invalid records are routed to `silver_quarantine` with explicit rejection
  reason, `silver_run_id`, and preserved raw JSON (never silently discarded).
- Duplicates are tracked separately from invalid records and every entity grain
  satisfies `total == valid + invalid + duplicates`.
- Actual Delta Lake / PySpark execution runs in Databricks only. Live Databricks
  execution remains NOT VERIFIED until executed in a real workspace.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Iterable, Mapping, Optional
from urllib.parse import urlparse
import uuid

from backend.core.models import make_page_id
from backend.core.normalization import (
    normalize_alert_month,
    normalize_batch_number,
    normalize_date,
    normalize_whitespace,
)
from ingestion.bronze import (
    BronzeConfigError,
    validate_sql_identifier,
    validate_volume_path,
)

DEFAULT_SILVER_DOCUMENTS_TABLE = "silver_documents"
DEFAULT_SILVER_DOCUMENT_ALIASES_TABLE = "silver_document_aliases"
DEFAULT_SILVER_PAGES_TABLE = "silver_pages"
DEFAULT_SILVER_BATCHES_TABLE = "silver_batches"
DEFAULT_SILVER_QUARANTINE_TABLE = "silver_quarantine"
DEFAULT_SILVER_QUALITY_METRICS_TABLE = "silver_quality_metrics"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_ALLOWED_FILE_TYPES = frozenset({"pdf", "csv", "xlsx"})
_FALLBACK_MAX_UTC = datetime.max.replace(tzinfo=timezone.utc)

_EXTRACTION_FAILURE_STATUSES = frozenset(
    {"FAILED", "CORRUPTED", "ENCRYPTED", "ERROR", "SKIPPED_LIMIT_EXCEEDED"}
)
_BATCH_UPSTREAM_FAILURE_STATUSES = frozenset(
    {"QUARANTINED", "REJECTED", "FAILED", "ERROR"}
)


@dataclass(frozen=True)
class SilverConfig:
    """Configurable Bronze/Silver Unity Catalog coordinates (no invented IDs)."""

    catalog: str
    schema_bronze: str
    schema_silver: str
    bronze_documents_table: str = "bronze_documents"
    bronze_batch_records_table: str = "bronze_raw_batch_records"
    silver_documents_table: str = DEFAULT_SILVER_DOCUMENTS_TABLE
    silver_document_aliases_table: str = DEFAULT_SILVER_DOCUMENT_ALIASES_TABLE
    silver_pages_table: str = DEFAULT_SILVER_PAGES_TABLE
    silver_batches_table: str = DEFAULT_SILVER_BATCHES_TABLE
    silver_quarantine_table: str = DEFAULT_SILVER_QUARANTINE_TABLE
    silver_quality_metrics_table: str = DEFAULT_SILVER_QUALITY_METRICS_TABLE
    pages_volume_path: Optional[str] = None

    def __post_init__(self) -> None:
        validate_sql_identifier(self.catalog, field_name="catalog")
        validate_sql_identifier(self.schema_bronze, field_name="schema_bronze")
        validate_sql_identifier(self.schema_silver, field_name="schema_silver")
        validate_sql_identifier(
            self.bronze_documents_table, field_name="bronze_documents_table"
        )
        validate_sql_identifier(
            self.bronze_batch_records_table, field_name="bronze_batch_records_table"
        )
        validate_sql_identifier(
            self.silver_documents_table, field_name="silver_documents_table"
        )
        validate_sql_identifier(
            self.silver_document_aliases_table,
            field_name="silver_document_aliases_table",
        )
        validate_sql_identifier(
            self.silver_pages_table, field_name="silver_pages_table"
        )
        validate_sql_identifier(
            self.silver_batches_table, field_name="silver_batches_table"
        )
        validate_sql_identifier(
            self.silver_quarantine_table, field_name="silver_quarantine_table"
        )
        validate_sql_identifier(
            self.silver_quality_metrics_table,
            field_name="silver_quality_metrics_table",
        )
        if self.pages_volume_path is not None:
            validate_volume_path(self.pages_volume_path)

    def _qualified(self, schema: str, table: str) -> str:
        return f"`{self.catalog}`.`{schema}`.`{table}`"

    def _unquoted(self, schema: str, table: str) -> str:
        return f"{self.catalog}.{schema}.{table}"

    @property
    def qualified_bronze_documents_table(self) -> str:
        return self._qualified(self.schema_bronze, self.bronze_documents_table)

    @property
    def unquoted_bronze_documents_table(self) -> str:
        return self._unquoted(self.schema_bronze, self.bronze_documents_table)

    @property
    def qualified_bronze_batch_records_table(self) -> str:
        return self._qualified(self.schema_bronze, self.bronze_batch_records_table)

    @property
    def unquoted_bronze_batch_records_table(self) -> str:
        return self._unquoted(self.schema_bronze, self.bronze_batch_records_table)

    @property
    def qualified_silver_documents_table(self) -> str:
        return self._qualified(self.schema_silver, self.silver_documents_table)

    @property
    def unquoted_silver_documents_table(self) -> str:
        return self._unquoted(self.schema_silver, self.silver_documents_table)

    @property
    def qualified_silver_document_aliases_table(self) -> str:
        return self._qualified(self.schema_silver, self.silver_document_aliases_table)

    @property
    def unquoted_silver_document_aliases_table(self) -> str:
        return self._unquoted(self.schema_silver, self.silver_document_aliases_table)

    @property
    def qualified_silver_pages_table(self) -> str:
        return self._qualified(self.schema_silver, self.silver_pages_table)

    @property
    def unquoted_silver_pages_table(self) -> str:
        return self._unquoted(self.schema_silver, self.silver_pages_table)

    @property
    def qualified_silver_batches_table(self) -> str:
        return self._qualified(self.schema_silver, self.silver_batches_table)

    @property
    def unquoted_silver_batches_table(self) -> str:
        return self._unquoted(self.schema_silver, self.silver_batches_table)

    @property
    def qualified_silver_quarantine_table(self) -> str:
        return self._qualified(self.schema_silver, self.silver_quarantine_table)

    @property
    def unquoted_silver_quarantine_table(self) -> str:
        return self._unquoted(self.schema_silver, self.silver_quarantine_table)

    @property
    def qualified_silver_quality_metrics_table(self) -> str:
        return self._qualified(self.schema_silver, self.silver_quality_metrics_table)

    @property
    def unquoted_silver_quality_metrics_table(self) -> str:
        return self._unquoted(self.schema_silver, self.silver_quality_metrics_table)


@dataclass(frozen=True)
class SilverQualityMetrics:
    """Reconciled data-quality metrics for a Silver processing run."""

    silver_run_id: str
    processed_at: str
    total: int
    valid: int
    invalid: int
    duplicates: int
    missing_source_url: int
    missing_date: int
    missing_date_valid_docs: int
    extraction_failures: int
    document_extraction_failures: int
    page_extraction_failures: int
    batch_extraction_failures: int
    documents_total: int
    documents_valid: int
    documents_invalid: int
    documents_duplicates: int
    pages_total: int
    pages_valid: int
    pages_invalid: int
    pages_duplicates: int
    batches_total: int
    batches_valid: int
    batches_invalid: int
    batches_duplicates: int
    already_persisted: int = 0
    within_batch_duplicates: int = 0


@dataclass(frozen=True)
class SilverTransformationResult:
    """Output rows ready for idempotent Delta writes plus reconciled metrics."""

    document_rows: tuple[dict[str, Any], ...]
    document_alias_rows: tuple[dict[str, Any], ...]
    page_rows: tuple[dict[str, Any], ...]
    batch_rows: tuple[dict[str, Any], ...]
    quarantine_rows: tuple[dict[str, Any], ...]
    metrics_row: dict[str, Any]
    metrics: SilverQualityMetrics


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _new_silver_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"silver_{stamp}_{uuid.uuid4().hex[:8]}"


def _opt_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _clean_str(value: Any) -> Optional[str]:
    return normalize_whitespace(_opt_str(value))


def _opt_int(value: Any) -> Optional[int]:
    """Parse ASCII integer strings or ints safely; reject bools, Unicode digits, floats."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            try:
                return int(stripped)
            except ValueError:
                return None
    return None


def _opt_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    return None


def _parse_utc_timestamp(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp to timezone-aware UTC datetime, or None.

    Naive ISO timestamps are interpreted as UTC; unparseable strings return None
    so callers apply an explicit deterministic fallback without claiming order.
    """
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.endswith(("Z", "z")):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _safe_json(obj: Any) -> str:
    try:
        return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(obj)


def _is_valid_http_url(url: Optional[str]) -> bool:
    if not url:
        return False
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    parsed = urlparse(cleaned)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _quarantine_id(entity_type: str, source_record_id: Optional[str], raw_json: str) -> str:
    key = f"{entity_type}|{source_record_id or ''}|{raw_json}"
    return f"quar_{hashlib.sha256(key.encode('utf-8')).hexdigest()[:24]}"


def _alias_record_id(
    alias_document_id: str,
    canonical_document_id: str,
    file_hash: str,
) -> str:
    key = f"{alias_document_id}|{canonical_document_id}|{file_hash}"
    return f"alias_{hashlib.sha256(key.encode('utf-8')).hexdigest()[:24]}"


def _derive_batch_record_id(
    document_id: str,
    page_number: int,
    product_name: str,
    batch_number_normalized: str,
    manufacturer: str,
    raw_row_text: str,
) -> str:
    key = "|".join(
        [
            document_id,
            str(page_number),
            product_name,
            batch_number_normalized,
            manufacturer,
            raw_row_text,
        ]
    )
    return f"batch_{hashlib.sha256(key.encode('utf-8')).hexdigest()[:24]}"


def _make_quarantine_row(
    *,
    silver_run_id: str,
    quarantined_at: str,
    entity_type: str,
    source_record_id: Optional[str],
    document_id: Optional[str],
    source_id: Optional[str],
    page_number: Optional[int],
    rejection_code: str,
    rejection_reason: str,
    raw_record_json: str,
    is_synthetic: Optional[bool],
) -> dict[str, Any]:
    return {
        "quarantine_id": _quarantine_id(entity_type, source_record_id, raw_record_json),
        "silver_run_id": silver_run_id,
        "quarantined_at": quarantined_at,
        "entity_type": entity_type,
        "source_record_id": source_record_id,
        "document_id": document_id,
        "source_id": source_id,
        "page_number": page_number,
        "rejection_code": rejection_code,
        "rejection_reason": rejection_reason,
        "raw_record_json": raw_record_json,
        "is_synthetic": is_synthetic,
    }


def _parse_embedded_batch_payload(
    row: Mapping[str, Any],
) -> tuple[Optional[dict[str, Any]], Optional[str], str]:
    """Extract a batch record dict from either a Bronze wrapper row or direct dict.

    Returns `(payload_dict_or_none, parse_error_or_none, raw_record_json)`.
    """
    if "raw_record_json" in row and "batch_number_original" not in row:
        raw_text = _opt_str(row.get("raw_record_json")) or ""
        upstream_status = (_clean_str(row.get("parse_status")) or "OK").upper()
        if upstream_status == "MALFORMED":
            err = _clean_str(row.get("parse_error")) or "Upstream Bronze record marked MALFORMED."
            return None, err, raw_text
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return None, f"Invalid embedded batch JSON: {exc.msg} (pos {exc.pos}).", raw_text
        if not isinstance(parsed, dict):
            return None, f"Embedded batch JSON must be an object, got {type(parsed).__name__}.", raw_text
        merged = dict(parsed)
        for key in (
            "document_id",
            "source_id",
            "source_filename",
            "content_hash",
            "page_number",
            "is_synthetic",
        ):
            if merged.get(key) is None and row.get(key) is not None:
                merged[key] = row[key]
        return merged, None, raw_text

    return dict(row), None, _safe_json(dict(row))


def _resolve_canonical_document_id(
    document_id: str,
    alias_to_canonical: Mapping[str, str],
) -> tuple[Optional[str], Optional[str]]:
    """Iteratively resolve an alias chain to its terminal canonical document ID.

    Uses a visited set to detect cycles and prevent infinite loops.
    Returns `(terminal_document_id, None)` or `(None, "ALIAS_CYCLE")`.
    """
    current = document_id
    visited: set[str] = {current}
    while current in alias_to_canonical:
        nxt = alias_to_canonical[current]
        if nxt == current or nxt in visited:
            return None, "ALIAS_CYCLE"
        visited.add(nxt)
        current = nxt
    return current, None


def transform_to_silver(
    bronze_documents: Iterable[Mapping[str, Any]],
    *,
    config: SilverConfig,
    bronze_pages: Optional[Iterable[Mapping[str, Any]]] = None,
    bronze_batches: Optional[Iterable[Mapping[str, Any]]] = None,
    existing_document_ids: Optional[Iterable[str]] = None,
    existing_content_hashes: Optional[Iterable[str]] = None,
    existing_hash_to_document_id: Optional[Mapping[str, str]] = None,
    existing_alias_to_canonical: Optional[Mapping[str, str]] = None,
    existing_alias_ids: Optional[Iterable[str]] = None,
    existing_page_ids: Optional[Iterable[str]] = None,
    existing_doc_pages: Optional[Iterable[tuple[str, int]]] = None,
    existing_page_id_to_doc_page: Optional[Mapping[str, tuple[str, int]]] = None,
    existing_batch_record_ids: Optional[Iterable[str]] = None,
    pages_is_synthetic: Optional[bool] = None,
    silver_run_id: Optional[str] = None,
    processed_at: Optional[str] = None,
) -> SilverTransformationResult:
    """Transform Bronze document, page, and batch records into validated Silver rows.

    Deduplication rules (documented and deterministic):
    - Documents: sorted by `(is_unparseable_timestamp, utc_datetime, raw_retrieved_at,
      document_id)`. Valid ISO-8601 timestamps always precede unparseable ones;
      unparseable strings fall back deterministically to raw string + `document_id`.
      First valid record per `document_id` and per `file_hash` wins. Later valid
      records sharing `file_hash` under a different `document_id` are recorded in
      `document_alias_rows` so alternate-source provenance is preserved and child
      pages/batches resolve to the canonical winner instead of becoming orphaned.
    - Pages: unique by `page_id` and `(document_id, page_number)` across the run
      and across reruns (`existing_page_ids` + `existing_doc_pages`). An exact
      existing `page_id` rerun counts as a duplicate; a *different* `page_id`
      colliding on an existing `(document_id, page_number)` is quarantined as
      `PAGE_KEY_CONFLICT` so conflicting page evidence is never silently lost.
    - Batches: unique `batch_record_id` only; distinct records sharing the same
      `batch_number_normalized` across different manufacturers are BOTH kept.
    """
    run_id = _clean_str(silver_run_id) or _new_silver_run_id()
    stamp = _clean_str(processed_at) or _utc_now_iso()

    seen_doc_ids = {
        d.strip() for d in (existing_document_ids or ()) if isinstance(d, str) and d.strip()
    }
    hash_to_doc_id: dict[str, str] = {}
    for raw_hash, raw_doc_id in (existing_hash_to_document_id or {}).items():
        if isinstance(raw_hash, str) and isinstance(raw_doc_id, str):
            h_clean = raw_hash.strip().lower()
            d_clean = raw_doc_id.strip()
            if h_clean and d_clean:
                hash_to_doc_id[h_clean] = d_clean
                seen_doc_ids.add(d_clean)

    seen_hashes = {
        h.strip().lower()
        for h in (existing_content_hashes or ())
        if isinstance(h, str) and h.strip()
    }
    seen_hashes.update(hash_to_doc_id.keys())

    alias_to_canonical: dict[str, str] = {}
    for alias_id, canonical_id in (existing_alias_to_canonical or {}).items():
        if isinstance(alias_id, str) and isinstance(canonical_id, str):
            a_clean = alias_id.strip()
            c_clean = canonical_id.strip()
            if a_clean and c_clean:
                alias_to_canonical[a_clean] = c_clean

    seen_page_ids = {
        p.strip() for p in (existing_page_ids or ()) if isinstance(p, str) and p.strip()
    }
    seen_doc_pages: set[tuple[str, int]] = set()
    for pair in (existing_doc_pages or ()):
        if isinstance(pair, (tuple, list)) and len(pair) == 2:
            d_id = _clean_str(pair[0])
            p_num = _opt_int(pair[1])
            if d_id and p_num is not None and p_num >= 1:
                seen_doc_pages.add((d_id, p_num))

    page_id_to_doc_page: dict[str, tuple[str, int]] = {}
    for raw_pid, raw_pair in (existing_page_id_to_doc_page or {}).items():
        if isinstance(raw_pid, str) and isinstance(raw_pair, (tuple, list)) and len(raw_pair) == 2:
            pid = raw_pid.strip()
            d_id = _clean_str(raw_pair[0])
            p_num = _opt_int(raw_pair[1])
            if pid and d_id and p_num is not None and p_num >= 1:
                page_id_to_doc_page[pid] = (d_id, p_num)
                seen_page_ids.add(pid)
                seen_doc_pages.add((d_id, p_num))

    seen_batch_ids = {
        b.strip() for b in (existing_batch_record_ids or ()) if isinstance(b, str) and b.strip()
    }
    seen_alias_ids = {
        a.strip() for a in (existing_alias_ids or ()) if isinstance(a, str) and a.strip()
    }

    run_seen_doc_ids: set[str] = set()
    run_seen_hashes: set[str] = set()
    run_seen_page_ids: set[str] = set()
    run_seen_batch_ids: set[str] = set()

    valid_doc_ids = set(seen_doc_ids)

    document_rows: list[dict[str, Any]] = []
    document_alias_rows: list[dict[str, Any]] = []
    page_rows: list[dict[str, Any]] = []
    batch_rows: list[dict[str, Any]] = []
    quarantine_rows: list[dict[str, Any]] = []

    docs_total = docs_valid = docs_invalid = docs_dups = 0
    pages_total = pages_valid = pages_invalid = pages_dups = 0
    batches_total = batches_valid = batches_invalid = batches_dups = 0
    already_persisted = 0
    within_batch_duplicates = 0

    missing_source_url = 0
    missing_date = 0
    missing_date_valid_docs = 0
    document_extraction_failures = 0
    page_extraction_failures = 0
    batch_extraction_failures = 0

    # 1. Documents — validate first, then deterministically deduplicate valid candidates.
    doc_candidates: list[dict[str, Any]] = []
    for raw_doc in bronze_documents:
        docs_total += 1
        doc = dict(raw_doc)
        raw_json = _opt_str(doc.get("raw_manifest_json")) or _safe_json(doc)
        is_synthetic = bool(_opt_bool(doc.get("is_synthetic")))

        document_id = _clean_str(doc.get("document_id"))
        source_id = _clean_str(doc.get("source_id"))
        source_url_raw = _opt_str(doc.get("source_url"))
        source_url = source_url_raw.strip() if source_url_raw else None
        retrieved_at = _clean_str(doc.get("retrieved_at"))
        original_filename = _clean_str(
            doc.get("original_filename") or doc.get("source_filename")
        )
        file_hash_raw = _clean_str(doc.get("file_hash") or doc.get("content_hash"))
        file_hash = file_hash_raw.lower() if file_hash_raw else None
        file_type_raw = _clean_str(doc.get("file_type") or doc.get("detected_type"))
        file_type = file_type_raw.lower() if file_type_raw else None

        # Optional metadata — never causes rejection when absent.
        source_document_id = _clean_str(doc.get("source_document_id"))
        title = _clean_str(doc.get("title"))
        agency = _clean_str(doc.get("agency") or doc.get("regulator"))
        category = _clean_str(doc.get("category"))
        pub_date_res = normalize_date(_opt_str(doc.get("publication_date")))
        extraction_status = (_clean_str(doc.get("extraction_status")) or "PENDING").upper()
        document_status = (_clean_str(doc.get("document_status")) or "ACCEPTED").upper()

        if not source_url:
            missing_source_url += 1
        if pub_date_res.normalized is None:
            missing_date += 1
        if extraction_status in _EXTRACTION_FAILURE_STATUSES:
            document_extraction_failures += 1

        errors: list[tuple[str, str]] = []
        if not document_id:
            errors.append(("MISSING_DOCUMENT_ID", "Required field 'document_id' is missing."))
        if not source_id:
            errors.append(("MISSING_SOURCE_ID", "Required field 'source_id' is missing."))
        elif not _SOURCE_ID_RE.fullmatch(source_id):
            errors.append(
                ("INVALID_SOURCE_ID", f"Field 'source_id' has invalid format: '{source_id}'.")
            )
        if not source_url:
            errors.append(("MISSING_SOURCE_URL", "Required field 'source_url' is missing."))
        elif not _is_valid_http_url(source_url):
            errors.append(
                ("INVALID_SOURCE_URL", f"Field 'source_url' is not a valid http(s) URL: '{source_url}'.")
            )
        if not retrieved_at:
            errors.append(("MISSING_RETRIEVED_AT", "Required field 'retrieved_at' is missing."))
        if not original_filename:
            errors.append(
                ("MISSING_ORIGINAL_FILENAME", "Required field 'original_filename' is missing.")
            )
        if not file_hash or not _SHA256_RE.fullmatch(file_hash):
            errors.append(
                ("INVALID_FILE_HASH", "Required field 'file_hash' must be a 64-char SHA-256 hex digest.")
            )
        if not file_type or file_type not in _ALLOWED_FILE_TYPES:
            errors.append(
                ("INVALID_FILE_TYPE", f"Required field 'file_type' must be one of {sorted(_ALLOWED_FILE_TYPES)}.")
            )

        if errors:
            docs_invalid += 1
            quarantine_rows.append(
                _make_quarantine_row(
                    silver_run_id=run_id,
                    quarantined_at=stamp,
                    entity_type="DOCUMENT",
                    source_record_id=document_id,
                    document_id=document_id,
                    source_id=source_id,
                    page_number=None,
                    rejection_code=errors[0][0],
                    rejection_reason="; ".join(msg for _, msg in errors),
                    raw_record_json=raw_json,
                    is_synthetic=is_synthetic,
                )
            )
            continue

        assert document_id is not None
        assert source_id is not None
        assert source_url is not None
        assert retrieved_at is not None
        assert original_filename is not None
        assert file_hash is not None
        assert file_type is not None

        doc_candidates.append(
            {
                "document_id": document_id,
                "source_document_id": source_document_id,
                "source_id": source_id,
                "title": title,
                "agency": agency,
                "category": category,
                "publication_date": pub_date_res.normalized,
                "publication_date_original": pub_date_res.original,
                "publication_date_parse_error": pub_date_res.parse_error,
                "source_url": source_url,
                "retrieved_at": retrieved_at,
                "original_filename": original_filename,
                "file_hash": file_hash,
                "file_type": file_type,
                "extraction_status": extraction_status,
                "document_status": document_status,
                "source_verification_status": _clean_str(doc.get("source_verification_status")),
                "permission_confirmed": _opt_bool(doc.get("permission_confirmed")),
                "permission_reference": _clean_str(doc.get("permission_reference")),
                "permission_confirmed_date": _clean_str(doc.get("permission_confirmed_date")),
                "bronze_ingestion_run_id": _clean_str(doc.get("bronze_ingestion_run_id")),
                "silver_run_id": run_id,
                "content_origin": "normalized_metadata",
                "is_synthetic": is_synthetic,
                "created_at": _clean_str(doc.get("created_at")) or stamp,
                "updated_at": stamp,
            }
        )

    def _doc_sort_key(cand: dict[str, Any]) -> tuple[int, datetime, str, str]:
        parsed = _parse_utc_timestamp(cand["retrieved_at"])
        if parsed is None:
            return (1, _FALLBACK_MAX_UTC, cand["document_id"], cand["retrieved_at"])
        return (0, parsed, cand["document_id"], cand["retrieved_at"])

    doc_candidates.sort(key=_doc_sort_key)
    for cand in doc_candidates:
        doc_id = cand["document_id"]
        file_hash = cand["file_hash"]
        if doc_id in seen_doc_ids:
            docs_dups += 1
            if doc_id in run_seen_doc_ids:
                within_batch_duplicates += 1
            else:
                already_persisted += 1
                run_seen_doc_ids.add(doc_id)
            continue
        if file_hash in seen_hashes:
            docs_dups += 1
            if file_hash in run_seen_hashes:
                within_batch_duplicates += 1
            else:
                already_persisted += 1
                run_seen_hashes.add(file_hash)
            canonical_doc_id = hash_to_doc_id.get(file_hash)
            if canonical_doc_id and canonical_doc_id != doc_id:
                alias_to_canonical[doc_id] = canonical_doc_id
                alias_id = _alias_record_id(doc_id, canonical_doc_id, file_hash)
                if alias_id not in seen_alias_ids:
                    seen_alias_ids.add(alias_id)
                    document_alias_rows.append(
                        {
                            "alias_id": alias_id,
                            "alias_document_id": doc_id,
                            "canonical_document_id": canonical_doc_id,
                            "file_hash": file_hash,
                            "alias_source_id": cand["source_id"],
                            "alias_source_url": cand["source_url"],
                            "alias_source_document_id": cand["source_document_id"],
                            "alias_retrieved_at": cand["retrieved_at"],
                            "alias_original_filename": cand["original_filename"],
                            "bronze_ingestion_run_id": cand["bronze_ingestion_run_id"],
                            "silver_run_id": run_id,
                            "is_synthetic": cand["is_synthetic"],
                        }
                    )
            continue

        seen_doc_ids.add(doc_id)
        seen_hashes.add(file_hash)
        run_seen_doc_ids.add(doc_id)
        run_seen_hashes.add(file_hash)
        hash_to_doc_id[file_hash] = doc_id
        valid_doc_ids.add(doc_id)
        docs_valid += 1
        if cand["publication_date"] is None:
            missing_date_valid_docs += 1
        document_rows.append(cand)

    # 2. Pages — preserve exact page evidence, resolve deduplicated doc aliases, detect conflicts.
    for raw_page in (bronze_pages or ()):
        pages_total += 1
        page = dict(raw_page)
        raw_is_synthetic = _opt_bool(page.get("is_synthetic"))
        is_synthetic_opt = (
            raw_is_synthetic if raw_is_synthetic is not None else pages_is_synthetic
        )
        raw_json = _opt_str(page.get("raw_record_json")) or _safe_json(page)

        if (_clean_str(page.get("parse_status")) or "OK").upper() == "MALFORMED":
            pages_invalid += 1
            page_extraction_failures += 1
            quarantine_rows.append(
                _make_quarantine_row(
                    silver_run_id=run_id,
                    quarantined_at=stamp,
                    entity_type="PAGE",
                    source_record_id=_clean_str(page.get("page_id")),
                    document_id=_clean_str(page.get("document_id")),
                    source_id=_clean_str(page.get("source_id")),
                    page_number=_opt_int(page.get("page_number")),
                    rejection_code="MALFORMED_PAGE_JSON",
                    rejection_reason=(
                        _clean_str(page.get("parse_error"))
                        or "Malformed page extraction JSONL record."
                    ),
                    raw_record_json=raw_json,
                    is_synthetic=is_synthetic_opt,
                )
            )
            continue

        original_document_id = _clean_str(page.get("document_id"))
        alias_error: Optional[str] = None
        if original_document_id:
            resolved_document_id, alias_error = _resolve_canonical_document_id(
                original_document_id, alias_to_canonical
            )
        else:
            resolved_document_id = None
        page_number = _opt_int(page.get("page_number"))
        extracted_text = page.get("extracted_text")
        extraction_status = (_clean_str(page.get("extraction_status")) or "UNKNOWN").upper()
        parser_version = _clean_str(page.get("parser_version"))
        extracted_at = _clean_str(page.get("extracted_at"))

        if extraction_status in _EXTRACTION_FAILURE_STATUSES:
            page_extraction_failures += 1

        errors = []
        if not original_document_id:
            errors.append(("MISSING_DOCUMENT_ID", "Required field 'document_id' is missing."))
        elif alias_error == "ALIAS_CYCLE":
            errors.append(
                (
                    "ALIAS_CYCLE",
                    f"Document alias chain for '{original_document_id}' contains a cycle.",
                )
            )
        elif resolved_document_id not in valid_doc_ids:
            errors.append(
                (
                    "ORPHAN_PAGE_DOCUMENT",
                    f"Page references unknown or quarantined document_id '{original_document_id}'.",
                )
            )
        if page_number is None or page_number < 1:
            errors.append(
                ("INVALID_PAGE_NUMBER", "Required field 'page_number' must be an integer >= 1.")
            )
        if not isinstance(extracted_text, str):
            errors.append(
                ("INVALID_EXTRACTED_TEXT", "Required field 'extracted_text' must be a string.")
            )
        if not parser_version:
            errors.append(("MISSING_PARSER_VERSION", "Required field 'parser_version' is missing."))
        if not extracted_at:
            errors.append(("MISSING_EXTRACTED_AT", "Required field 'extracted_at' is missing."))

        if errors:
            pages_invalid += 1
            quarantine_rows.append(
                _make_quarantine_row(
                    silver_run_id=run_id,
                    quarantined_at=stamp,
                    entity_type="PAGE",
                    source_record_id=_clean_str(page.get("page_id")),
                    document_id=original_document_id,
                    source_id=_clean_str(page.get("source_id")),
                    page_number=page_number,
                    rejection_code=errors[0][0],
                    rejection_reason="; ".join(msg for _, msg in errors),
                    raw_record_json=raw_json,
                    is_synthetic=is_synthetic_opt,
                )
            )
            continue

        assert original_document_id is not None
        assert resolved_document_id is not None
        assert page_number is not None
        assert isinstance(extracted_text, str)
        assert parser_version is not None
        assert extracted_at is not None

        page_id = _clean_str(page.get("page_id")) or make_page_id(
            resolved_document_id, page_number
        )
        doc_page_key = (resolved_document_id, page_number)

        if page_id in page_id_to_doc_page:
            if page_id_to_doc_page[page_id] == doc_page_key:
                pages_dups += 1
                if page_id in run_seen_page_ids:
                    within_batch_duplicates += 1
                else:
                    already_persisted += 1
                    run_seen_page_ids.add(page_id)
                continue
            existing_owner = page_id_to_doc_page[page_id]
            pages_invalid += 1
            quarantine_rows.append(
                _make_quarantine_row(
                    silver_run_id=run_id,
                    quarantined_at=stamp,
                    entity_type="PAGE",
                    source_record_id=page_id,
                    document_id=original_document_id,
                    source_id=_clean_str(page.get("source_id")),
                    page_number=page_number,
                    rejection_code="PAGE_KEY_CONFLICT",
                    rejection_reason=(
                        f"Page ID '{page_id}' already belongs to ({existing_owner[0]}, "
                        f"page {existing_owner[1]}), conflicts with "
                        f"({resolved_document_id}, page {page_number})."
                    ),
                    raw_record_json=raw_json,
                    is_synthetic=is_synthetic_opt,
                )
            )
            continue
        if page_id in seen_page_ids:
            pages_dups += 1
            if page_id in run_seen_page_ids:
                within_batch_duplicates += 1
            else:
                already_persisted += 1
                run_seen_page_ids.add(page_id)
            continue
        if doc_page_key in seen_doc_pages:
            pages_invalid += 1
            quarantine_rows.append(
                _make_quarantine_row(
                    silver_run_id=run_id,
                    quarantined_at=stamp,
                    entity_type="PAGE",
                    source_record_id=page_id,
                    document_id=original_document_id,
                    source_id=_clean_str(page.get("source_id")),
                    page_number=page_number,
                    rejection_code="PAGE_KEY_CONFLICT",
                    rejection_reason=(
                        f"Page '{page_id}' conflicts with an existing page for "
                        f"({resolved_document_id}, page {page_number})."
                    ),
                    raw_record_json=raw_json,
                    is_synthetic=is_synthetic_opt,
                )
            )
            continue

        is_synthetic = bool(is_synthetic_opt)

        seen_page_ids.add(page_id)
        run_seen_page_ids.add(page_id)
        seen_doc_pages.add(doc_page_key)
        page_id_to_doc_page[page_id] = doc_page_key
        pages_valid += 1
        page_rows.append(
            {
                "page_id": page_id,
                "document_id": resolved_document_id,
                "original_document_id": original_document_id,
                "page_number": page_number,
                "extracted_text": extracted_text,
                "char_count": len(extracted_text),
                "extraction_status": extraction_status,
                "parser_version": parser_version,
                "extracted_at": extracted_at,
                "silver_run_id": run_id,
                "content_origin": _clean_str(page.get("content_origin")) or "machine_extracted_text",
                "is_synthetic": is_synthetic,
            }
        )

    # 3. Batches — preserve originals, resolve doc aliases, validate continued_on_pages, allow shared batches.
    for raw_batch_row in (bronze_batches or ()):
        batches_total += 1
        wrapper = dict(raw_batch_row)
        payload, parse_error, raw_json = _parse_embedded_batch_payload(wrapper)
        wrapper_is_synthetic = bool(_opt_bool(wrapper.get("is_synthetic")))

        if payload is None:
            batches_invalid += 1
            batch_extraction_failures += 1
            quarantine_rows.append(
                _make_quarantine_row(
                    silver_run_id=run_id,
                    quarantined_at=stamp,
                    entity_type="BATCH",
                    source_record_id=_clean_str(wrapper.get("raw_batch_record_id")),
                    document_id=_clean_str(wrapper.get("document_id")),
                    source_id=_clean_str(wrapper.get("source_id")),
                    page_number=_opt_int(wrapper.get("page_number")),
                    rejection_code="MALFORMED_BATCH_JSON",
                    rejection_reason=parse_error or "Could not parse raw batch JSON payload.",
                    raw_record_json=raw_json,
                    is_synthetic=wrapper_is_synthetic,
                )
            )
            continue

        is_synthetic = bool(_opt_bool(payload.get("is_synthetic"))) or wrapper_is_synthetic
        upstream_status = (_clean_str(payload.get("extraction_status")) or "ACCEPTED").upper()
        upstream_quarantine_reason = _clean_str(payload.get("quarantine_reason"))
        original_document_id = _clean_str(payload.get("document_id"))
        batch_alias_error: Optional[str] = None
        if original_document_id:
            resolved_document_id, batch_alias_error = _resolve_canonical_document_id(
                original_document_id, alias_to_canonical
            )
        else:
            resolved_document_id = None
        source_id = _clean_str(payload.get("source_id") or wrapper.get("source_id"))
        page_number = _opt_int(payload.get("page_number"))
        batch_record_id = _clean_str(payload.get("batch_record_id"))

        if upstream_status in _BATCH_UPSTREAM_FAILURE_STATUSES:
            batches_invalid += 1
            batch_extraction_failures += 1
            quarantine_rows.append(
                _make_quarantine_row(
                    silver_run_id=run_id,
                    quarantined_at=stamp,
                    entity_type="BATCH",
                    source_record_id=batch_record_id or _clean_str(wrapper.get("raw_batch_record_id")),
                    document_id=original_document_id,
                    source_id=source_id,
                    page_number=page_number,
                    rejection_code=f"UPSTREAM_{upstream_status}",
                    rejection_reason=(
                        upstream_quarantine_reason
                        or f"Upstream extraction marked batch record as {upstream_status}."
                    ),
                    raw_record_json=raw_json,
                    is_synthetic=is_synthetic,
                )
            )
            continue

        product_name = _clean_str(payload.get("product_name"))
        batch_orig = _opt_str(payload.get("batch_number_original"))
        batch_norm = normalize_batch_number(batch_orig)
        manufacturer = _clean_str(payload.get("manufacturer"))
        raw_row_text = _opt_str(
            payload.get("original_extracted_row")
            if payload.get("original_extracted_row") is not None
            else payload.get("raw_row_text")
        )
        raw_row_text = raw_row_text if raw_row_text is not None else raw_json

        mfg_res = normalize_date(_opt_str(payload.get("manufacturing_date")))
        exp_res = normalize_date(_opt_str(payload.get("expiry_date")))
        alert_res = normalize_alert_month(_opt_str(payload.get("alert_month")))

        errors = []
        continued_raw = payload.get("continued_on_pages")
        continued_pages: list[int] = []
        if continued_raw is not None:
            if not isinstance(continued_raw, (list, tuple)):
                errors.append(
                    (
                        "INVALID_CONTINUED_ON_PAGES",
                        "Field 'continued_on_pages' must be a list or tuple of integers >= 1.",
                    )
                )
            else:
                invalid_entries: list[Any] = []
                for item in continued_raw:
                    parsed_p = _opt_int(item)
                    if parsed_p is None or parsed_p < 1:
                        invalid_entries.append(item)
                    else:
                        continued_pages.append(parsed_p)
                if invalid_entries:
                    errors.append(
                        (
                            "INVALID_CONTINUED_ON_PAGES",
                            f"Field 'continued_on_pages' contains invalid page reference(s): {invalid_entries}.",
                        )
                    )
        continued_csv = ",".join(str(p) for p in continued_pages) if continued_pages else None

        if not product_name:
            errors.append(("MISSING_PRODUCT_NAME", "Required batch field 'product_name' is missing."))
        if batch_norm is None:
            errors.append(
                (
                    "MISSING_OR_PLACEHOLDER_BATCH_NUMBER",
                    "Required batch field 'batch_number_original' is missing or a placeholder.",
                )
            )
        if not manufacturer:
            errors.append(("MISSING_MANUFACTURER", "Required batch field 'manufacturer' is missing."))
        if not original_document_id:
            errors.append(("MISSING_DOCUMENT_ID", "Required batch field 'document_id' is missing."))
        elif batch_alias_error == "ALIAS_CYCLE":
            errors.append(
                (
                    "ALIAS_CYCLE",
                    f"Document alias chain for '{original_document_id}' contains a cycle.",
                )
            )
        elif resolved_document_id not in valid_doc_ids:
            errors.append(
                (
                    "ORPHAN_BATCH_DOCUMENT",
                    f"Batch record references unknown or quarantined document_id '{original_document_id}'.",
                )
            )
        if page_number is None or page_number < 1:
            errors.append(
                ("INVALID_PAGE_NUMBER", "Required batch field 'page_number' must be an integer >= 1.")
            )

        if errors:
            batches_invalid += 1
            batch_extraction_failures += 1
            quarantine_rows.append(
                _make_quarantine_row(
                    silver_run_id=run_id,
                    quarantined_at=stamp,
                    entity_type="BATCH",
                    source_record_id=batch_record_id or _clean_str(wrapper.get("raw_batch_record_id")),
                    document_id=original_document_id,
                    source_id=source_id,
                    page_number=page_number,
                    rejection_code=errors[0][0],
                    rejection_reason="; ".join(msg for _, msg in errors),
                    raw_record_json=raw_json,
                    is_synthetic=is_synthetic,
                )
            )
            continue

        assert product_name is not None
        assert batch_orig is not None
        assert batch_norm is not None
        assert manufacturer is not None
        assert original_document_id is not None
        assert resolved_document_id is not None
        assert page_number is not None

        resolved_batch_id = batch_record_id or _derive_batch_record_id(
            resolved_document_id,
            page_number,
            product_name,
            batch_norm,
            manufacturer,
            raw_row_text,
        )
        if resolved_batch_id in seen_batch_ids:
            batches_dups += 1
            if resolved_batch_id in run_seen_batch_ids:
                within_batch_duplicates += 1
            else:
                already_persisted += 1
                run_seen_batch_ids.add(resolved_batch_id)
            continue

        seen_batch_ids.add(resolved_batch_id)
        run_seen_batch_ids.add(resolved_batch_id)
        batches_valid += 1
        batch_rows.append(
            {
                "batch_record_id": resolved_batch_id,
                "product_name": product_name,
                "batch_number_original": batch_orig,
                "batch_number_normalized": batch_norm,
                "manufacturer": manufacturer,
                "manufacturing_date": mfg_res.normalized,
                "manufacturing_date_original": mfg_res.original,
                "manufacturing_date_parse_error": mfg_res.parse_error,
                "expiry_date": exp_res.normalized,
                "expiry_date_original": exp_res.original,
                "expiry_date_parse_error": exp_res.parse_error,
                "failure_reason": _clean_str(payload.get("failure_reason")),
                "reporting_lab": _clean_str(payload.get("reporting_lab")),
                "alert_month": alert_res.normalized,
                "alert_month_original": alert_res.original,
                "alert_month_parse_error": alert_res.parse_error,
                "list_type": _clean_str(payload.get("list_type")),
                "document_id": resolved_document_id,
                "original_document_id": original_document_id,
                "page_number": page_number,
                "continued_on_pages": continued_csv,
                "extraction_status": "ACCEPTED",
                "original_extracted_row": raw_row_text,
                "bronze_ingestion_run_id": _clean_str(wrapper.get("bronze_ingestion_run_id")),
                "silver_run_id": run_id,
                "content_origin": _clean_str(payload.get("content_origin")) or "machine_extracted_table",
                "is_synthetic": is_synthetic,
                "created_at": _clean_str(payload.get("created_at")) or stamp,
                "updated_at": stamp,
            }
        )

    total = docs_total + pages_total + batches_total
    valid = docs_valid + pages_valid + batches_valid
    invalid = docs_invalid + pages_invalid + batches_invalid
    duplicates = docs_dups + pages_dups + batches_dups
    extraction_failures = document_extraction_failures + page_extraction_failures

    metrics = SilverQualityMetrics(
        silver_run_id=run_id,
        processed_at=stamp,
        total=total,
        valid=valid,
        invalid=invalid,
        duplicates=duplicates,
        missing_source_url=missing_source_url,
        missing_date=missing_date,
        missing_date_valid_docs=missing_date_valid_docs,
        extraction_failures=extraction_failures,
        document_extraction_failures=document_extraction_failures,
        page_extraction_failures=page_extraction_failures,
        batch_extraction_failures=batch_extraction_failures,
        documents_total=docs_total,
        documents_valid=docs_valid,
        documents_invalid=docs_invalid,
        documents_duplicates=docs_dups,
        pages_total=pages_total,
        pages_valid=pages_valid,
        pages_invalid=pages_invalid,
        pages_duplicates=pages_dups,
        batches_total=batches_total,
        batches_valid=batches_valid,
        batches_invalid=batches_invalid,
        batches_duplicates=batches_dups,
        already_persisted=already_persisted,
        within_batch_duplicates=within_batch_duplicates,
    )
    metrics_row = {
        "silver_run_id": metrics.silver_run_id,
        "processed_at": metrics.processed_at,
        "target_catalog": config.catalog,
        "target_schema": config.schema_silver,
        "total": metrics.total,
        "valid": metrics.valid,
        "invalid": metrics.invalid,
        "duplicates": metrics.duplicates,
        "missing_source_url": metrics.missing_source_url,
        "missing_date": metrics.missing_date,
        "missing_date_valid_docs": metrics.missing_date_valid_docs,
        "extraction_failures": metrics.extraction_failures,
        "document_extraction_failures": metrics.document_extraction_failures,
        "page_extraction_failures": metrics.page_extraction_failures,
        "batch_extraction_failures": metrics.batch_extraction_failures,
        "documents_total": metrics.documents_total,
        "documents_valid": metrics.documents_valid,
        "documents_invalid": metrics.documents_invalid,
        "documents_duplicates": metrics.documents_duplicates,
        "pages_total": metrics.pages_total,
        "pages_valid": metrics.pages_valid,
        "pages_invalid": metrics.pages_invalid,
        "pages_duplicates": metrics.pages_duplicates,
        "batches_total": metrics.batches_total,
        "batches_valid": metrics.batches_valid,
        "batches_invalid": metrics.batches_invalid,
        "batches_duplicates": metrics.batches_duplicates,
        "submitted_documents": 0,
        "submitted_document_aliases": 0,
        "submitted_pages": 0,
        "submitted_batches": 0,
        "submitted_quarantine": 0,
        "inserted_documents": None,
        "inserted_document_aliases": None,
        "inserted_pages": None,
        "inserted_batches": None,
        "inserted_quarantine": None,
        "execution_status": "PREPARED",
    }

    return SilverTransformationResult(
        document_rows=tuple(document_rows),
        document_alias_rows=tuple(document_alias_rows),
        page_rows=tuple(page_rows),
        batch_rows=tuple(batch_rows),
        quarantine_rows=tuple(quarantine_rows),
        metrics_row=metrics_row,
        metrics=metrics,
    )


__all__ = [
    "BronzeConfigError",
    "DEFAULT_SILVER_BATCHES_TABLE",
    "DEFAULT_SILVER_DOCUMENT_ALIASES_TABLE",
    "DEFAULT_SILVER_DOCUMENTS_TABLE",
    "DEFAULT_SILVER_PAGES_TABLE",
    "DEFAULT_SILVER_QUALITY_METRICS_TABLE",
    "DEFAULT_SILVER_QUARANTINE_TABLE",
    "SilverConfig",
    "SilverQualityMetrics",
    "SilverTransformationResult",
    "transform_to_silver",
]
