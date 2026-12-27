"""Local, pure-Python Gold analytics model builder for BatchTrace India.

Mirrors the Databricks SQL Gold views (`databricks/gold_views.sql`) so view grain,
deduplication safety, bounded text snippets, real-vs-synthetic separation,
reconciliation against Silver, batch-number lookup, and honest pipeline-health
metrics can be thoroughly unit-tested locally without requiring Spark or a live
Databricks workspace.

Safety & honesty rules:
- Derived strictly from validated Silver records (never invents counts, dates,
  agencies, categories, or healthy pipeline states when telemetry is absent).
- Keeps batch-level records strictly separate from document-level records.
- Keeps synthetic (`is_synthetic=True`) and real (`is_synthetic=False`) records
  explicitly separated in every summary grain.
- Bounds list-query text snippets to `max_snippet_chars`; full page text remains
  in `silver_pages`.
- Absence of a batch or document match never implies medicine safety or approval.
- Live Databricks execution remains NOT VERIFIED until run in a real workspace.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from backend.core.normalization import normalize_batch_number, normalize_whitespace
from ingestion.bronze import BronzeConfigError, validate_sql_identifier
from ingestion.silver import _parse_utc_timestamp

DEFAULT_MAX_SNIPPET_CHARS = 300
_MIN_FALLBACK_UTC = datetime.min.replace(tzinfo=timezone.utc)
_EXTRACTION_FAILURE_STATUSES = frozenset(
    {"FAILED", "CORRUPTED", "ENCRYPTED", "ERROR", "SKIPPED_LIMIT_EXCEEDED"}
)

DEFAULT_DOCUMENT_SEARCH_VIEW = "document_search"
DEFAULT_BATCH_SEARCH_VIEW = "batch_search"
DEFAULT_AGENCY_SUMMARY_VIEW = "agency_summary"
DEFAULT_CATEGORY_SUMMARY_VIEW = "category_summary"
DEFAULT_PIPELINE_HEALTH_VIEW = "pipeline_health"
DEFAULT_SOURCE_SUMMARY_VIEW = "source_summary"


@dataclass(frozen=True)
class GoldConfig:
    """Configurable Unity Catalog coordinates for Gold views (no invented IDs)."""

    catalog: str
    schema_bronze: str
    schema_silver: str
    schema_gold: str
    max_snippet_chars: int = DEFAULT_MAX_SNIPPET_CHARS
    document_search_view: str = DEFAULT_DOCUMENT_SEARCH_VIEW
    batch_search_view: str = DEFAULT_BATCH_SEARCH_VIEW
    agency_summary_view: str = DEFAULT_AGENCY_SUMMARY_VIEW
    category_summary_view: str = DEFAULT_CATEGORY_SUMMARY_VIEW
    pipeline_health_view: str = DEFAULT_PIPELINE_HEALTH_VIEW
    source_summary_view: str = DEFAULT_SOURCE_SUMMARY_VIEW

    def __post_init__(self) -> None:
        validate_sql_identifier(self.catalog, field_name="catalog")
        validate_sql_identifier(self.schema_bronze, field_name="schema_bronze")
        validate_sql_identifier(self.schema_silver, field_name="schema_silver")
        validate_sql_identifier(self.schema_gold, field_name="schema_gold")
        validate_sql_identifier(
            self.document_search_view, field_name="document_search_view"
        )
        validate_sql_identifier(
            self.batch_search_view, field_name="batch_search_view"
        )
        validate_sql_identifier(
            self.agency_summary_view, field_name="agency_summary_view"
        )
        validate_sql_identifier(
            self.category_summary_view, field_name="category_summary_view"
        )
        validate_sql_identifier(
            self.pipeline_health_view, field_name="pipeline_health_view"
        )
        validate_sql_identifier(
            self.source_summary_view, field_name="source_summary_view"
        )
        if (
            isinstance(self.max_snippet_chars, bool)
            or not isinstance(self.max_snippet_chars, int)
            or self.max_snippet_chars <= 0
        ):
            raise BronzeConfigError("max_snippet_chars must be a positive integer.")

    def _qualified(self, view_name: str) -> str:
        return f"`{self.catalog}`.`{self.schema_gold}`.`{view_name}`"

    @property
    def qualified_document_search_view(self) -> str:
        return self._qualified(self.document_search_view)

    @property
    def qualified_batch_search_view(self) -> str:
        return self._qualified(self.batch_search_view)

    @property
    def qualified_agency_summary_view(self) -> str:
        return self._qualified(self.agency_summary_view)

    @property
    def qualified_category_summary_view(self) -> str:
        return self._qualified(self.category_summary_view)

    @property
    def qualified_pipeline_health_view(self) -> str:
        return self._qualified(self.pipeline_health_view)

    @property
    def qualified_source_summary_view(self) -> str:
        return self._qualified(self.source_summary_view)


@dataclass(frozen=True)
class GoldReconciliation:
    """Reconciliation checks verifying Gold outputs agree with unique Silver records."""

    silver_unique_documents: int
    gold_document_search_count: int
    agency_summary_document_total: int
    category_summary_document_total: int
    source_summary_document_total: int
    silver_unique_pages: int
    gold_document_page_total: int
    silver_unique_batches: int
    gold_batch_search_count: int
    agency_summary_batch_total: int
    category_summary_batch_total: int
    source_summary_batch_total: int
    all_reconciled: bool


@dataclass(frozen=True)
class GoldBuildResult:
    """All six Gold views plus freshness metadata, build timestamp, and reconciliation."""

    document_search: tuple[dict[str, Any], ...]
    batch_search: tuple[dict[str, Any], ...]
    agency_summary: tuple[dict[str, Any], ...]
    category_summary: tuple[dict[str, Any], ...]
    pipeline_health: dict[str, Any]
    source_summary: tuple[dict[str, Any], ...]
    reconciliation: GoldReconciliation
    data_freshness_at: Optional[str]
    built_at: str


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean_opt(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return normalize_whitespace(value)
    return normalize_whitespace(str(value))


def _latest_timestamp(values: Iterable[Optional[str]]) -> Optional[str]:
    best_dt: Optional[datetime] = None
    best_raw: Optional[str] = None
    for raw in values:
        if not raw:
            continue
        parsed = _parse_utc_timestamp(raw)
        if parsed is None:
            if best_dt is None and (best_raw is None or raw > best_raw):
                best_raw = raw
            continue
        if best_dt is None or parsed > best_dt or (
            parsed == best_dt and (best_raw is None or raw > best_raw)
        ):
            best_dt = parsed
            best_raw = raw
    return best_raw


def _select_latest_run(
    runs: Iterable[Mapping[str, Any]],
    timestamp_key: str,
    id_key: str,
) -> Optional[Mapping[str, Any]]:
    rows = list(runs)
    if not rows:
        return None

    def _sort_key(row: Mapping[str, Any]) -> tuple[int, datetime, str, str]:
        raw_ts = _clean_opt(row.get(timestamp_key)) or ""
        parsed = _parse_utc_timestamp(raw_ts)
        run_id = _clean_opt(row.get(id_key)) or ""
        if parsed is None:
            return (0, _MIN_FALLBACK_UTC, run_id, raw_ts)
        return (1, parsed, run_id, raw_ts)

    return max(rows, key=_sort_key)


def _publication_period(publication_date: Optional[str]) -> str:
    if not publication_date or len(publication_date) < 7:
        return "UNKNOWN"
    return publication_date[:7]


def _build_snippet(
    pages: list[Mapping[str, Any]],
    max_snippet_chars: int,
) -> tuple[Optional[str], bool, Optional[int]]:
    """Return `(bounded_snippet, truncated, source_page_number)` from first non-empty page."""
    ordered = sorted(
        pages,
        key=lambda p: (
            p.get("page_number") if isinstance(p.get("page_number"), int) else 10**9,
            str(p.get("page_id") or ""),
        ),
    )
    for page in ordered:
        text = normalize_whitespace(page.get("extracted_text"))
        if not text:
            continue
        page_num = page.get("page_number") if isinstance(page.get("page_number"), int) else None
        if len(text) > max_snippet_chars:
            return text[:max_snippet_chars].rstrip(), True, page_num
        return text, False, page_num
    return None, False, None


def _deduplicate_documents(
    silver_documents: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Defensively ensure 1 row per unique document_id and file_hash."""
    candidates = [dict(r) for r in silver_documents if _clean_opt(r.get("document_id"))]

    def _sort_key(row: Mapping[str, Any]) -> tuple[int, datetime, str]:
        raw_ts = _clean_opt(row.get("retrieved_at")) or ""
        parsed = _parse_utc_timestamp(raw_ts)
        doc_id = _clean_opt(row.get("document_id")) or ""
        if parsed is None:
            return (1, datetime.max.replace(tzinfo=timezone.utc), doc_id)
        return (0, parsed, doc_id)

    candidates.sort(key=_sort_key)
    seen_ids: set[str] = set()
    seen_hashes: set[str] = set()
    unique: list[dict[str, Any]] = []
    for row in candidates:
        doc_id = str(row["document_id"]).strip()
        file_hash = (_clean_opt(row.get("file_hash")) or "").lower()
        if doc_id in seen_ids or (file_hash and file_hash in seen_hashes):
            continue
        seen_ids.add(doc_id)
        if file_hash:
            seen_hashes.add(file_hash)
        unique.append(row)
    return unique


def _deduplicate_batches(
    silver_batches: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Ensure 1 row per unique batch_record_id (never deduplicates by batch number alone)."""
    seen_ids: set[str] = set()
    unique: list[dict[str, Any]] = []
    for raw in silver_batches:
        row = dict(raw)
        batch_id = _clean_opt(row.get("batch_record_id"))
        if not batch_id or batch_id in seen_ids:
            continue
        seen_ids.add(batch_id)
        unique.append(row)
    return unique


def build_gold_layer(
    *,
    silver_documents: Iterable[Mapping[str, Any]],
    silver_pages: Optional[Iterable[Mapping[str, Any]]] = None,
    silver_batches: Optional[Iterable[Mapping[str, Any]]] = None,
    silver_quarantine: Optional[Iterable[Mapping[str, Any]]] = None,
    silver_quality_metrics: Optional[Iterable[Mapping[str, Any]]] = None,
    bronze_pipeline_runs: Optional[Iterable[Mapping[str, Any]]] = None,
    config: GoldConfig,
    built_at: Optional[str] = None,
) -> GoldBuildResult:
    """Build all six Gold analytics outputs from validated Silver tables."""
    docs = _deduplicate_documents(silver_documents)
    raw_pages_list = [dict(p) for p in (silver_pages or ())]
    seen_page_keys: set[tuple[str, Any]] = set()
    pages_list: list[dict[str, Any]] = []
    for p in raw_pages_list:
        pid = _clean_opt(p.get("page_id"))
        key: tuple[str, Any] = (
            ("id", pid)
            if pid
            else ("doc_page", (_clean_opt(p.get("document_id")), p.get("page_number")))
        )
        if key in seen_page_keys:
            continue
        seen_page_keys.add(key)
        pages_list.append(p)
    batches = _deduplicate_batches(silver_batches or ())
    quarantine_list = [dict(q) for q in (silver_quarantine or ())]

    latest_silver_run = _select_latest_run(
        silver_quality_metrics or (), "processed_at", "silver_run_id"
    )
    latest_bronze_run = _select_latest_run(
        bronze_pipeline_runs or (), "bronze_ingested_at", "bronze_ingestion_run_id"
    )

    build_timestamp = _clean_opt(built_at) or _utc_now_iso()
    # Data freshness strictly reflects actual data/run timestamps — NEVER fabricates now().
    freshness_at = _latest_timestamp(
        [
            _clean_opt(latest_silver_run.get("processed_at")) if latest_silver_run else None,
            _clean_opt(latest_bronze_run.get("bronze_ingested_at")) if latest_bronze_run else None,
            _latest_timestamp(_clean_opt(d.get("updated_at")) or _clean_opt(d.get("retrieved_at")) for d in docs),
            _latest_timestamp(_clean_opt(b.get("updated_at")) for b in batches),
        ]
    )

    pages_by_doc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for page in pages_list:
        doc_id = _clean_opt(page.get("document_id"))
        if doc_id:
            pages_by_doc[doc_id].append(page)

    batches_by_doc: dict[str, int] = defaultdict(int)
    for batch in batches:
        doc_id = _clean_opt(batch.get("document_id"))
        if doc_id:
            batches_by_doc[doc_id] += 1

    doc_index = {str(d["document_id"]).strip(): d for d in docs}

    # 1. document_search (1 row per unique canonical document)
    document_search_rows: list[dict[str, Any]] = []
    for doc in sorted(docs, key=lambda d: str(d["document_id"])):
        doc_id = str(doc["document_id"]).strip()
        doc_pages = pages_by_doc.get(doc_id, [])
        snippet, truncated, snippet_page = _build_snippet(
            doc_pages, config.max_snippet_chars
        )
        pub_date = _clean_opt(doc.get("publication_date"))
        document_search_rows.append(
            {
                "document_id": doc_id,
                "source_document_id": _clean_opt(doc.get("source_document_id")),
                "source_id": _clean_opt(doc.get("source_id")),
                "title": _clean_opt(doc.get("title")),
                "agency": _clean_opt(doc.get("agency")),
                "category": _clean_opt(doc.get("category")),
                "publication_date": pub_date,
                "publication_period": _publication_period(pub_date),
                "source_url": _clean_opt(doc.get("source_url")),
                "retrieved_at": _clean_opt(doc.get("retrieved_at")),
                "original_filename": _clean_opt(doc.get("original_filename")),
                "file_hash": _clean_opt(doc.get("file_hash")),
                "file_type": _clean_opt(doc.get("file_type")),
                "extraction_status": _clean_opt(doc.get("extraction_status")),
                "document_status": _clean_opt(doc.get("document_status")),
                "page_count": len(doc_pages),
                "batch_record_count": batches_by_doc.get(doc_id, 0),
                "text_snippet": snippet,
                "snippet_truncated": truncated,
                "snippet_source_page": snippet_page,
                "content_origin": "gold_search_projection",
                "is_synthetic": bool(doc.get("is_synthetic")),
                "data_freshness_at": freshness_at,
            }
        )

    # 2. batch_search (1 row per unique batch_record_id; kept separate from documents)
    batch_search_rows: list[dict[str, Any]] = []
    for batch in sorted(
        batches,
        key=lambda b: (
            (_clean_opt(b.get("manufacturer")) or "").lower(),
            (_clean_opt(b.get("product_name")) or "").lower(),
            _clean_opt(b.get("document_id")) or "",
            b.get("page_number") if isinstance(b.get("page_number"), int) else 0,
            str(b.get("batch_record_id")),
        ),
    ):
        doc_id = _clean_opt(batch.get("document_id"))
        parent_doc = doc_index.get(doc_id) if doc_id else None
        batch_search_rows.append(
            {
                "batch_record_id": str(batch["batch_record_id"]).strip(),
                "product_name": _clean_opt(batch.get("product_name")),
                "batch_number_original": batch.get("batch_number_original"),
                "batch_number_normalized": _clean_opt(batch.get("batch_number_normalized")),
                "manufacturer": _clean_opt(batch.get("manufacturer")),
                "manufacturing_date": _clean_opt(batch.get("manufacturing_date")),
                "expiry_date": _clean_opt(batch.get("expiry_date")),
                "failure_reason": _clean_opt(batch.get("failure_reason")),
                "reporting_lab": _clean_opt(batch.get("reporting_lab")),
                "alert_month": _clean_opt(batch.get("alert_month")),
                "list_type": _clean_opt(batch.get("list_type")),
                "document_id": doc_id,
                "original_document_id": _clean_opt(batch.get("original_document_id")) or doc_id,
                "source_id": _clean_opt(parent_doc.get("source_id")) if parent_doc else None,
                "source_url": _clean_opt(parent_doc.get("source_url")) if parent_doc else None,
                "original_filename": _clean_opt(parent_doc.get("original_filename")) if parent_doc else None,
                "document_title": _clean_opt(parent_doc.get("title")) if parent_doc else None,
                "document_agency": _clean_opt(parent_doc.get("agency")) if parent_doc else None,
                "page_number": batch.get("page_number"),
                "continued_on_pages": _clean_opt(batch.get("continued_on_pages")),
                "extraction_status": _clean_opt(batch.get("extraction_status")),
                "original_extracted_row": batch.get("original_extracted_row"),
                "content_origin": "gold_batch_projection",
                "is_synthetic": bool(batch.get("is_synthetic")),
                "data_freshness_at": freshness_at,
            }
        )

    # 3. agency_summary (grain: agency, time_period, is_synthetic)
    agency_acc: dict[tuple[str, str, bool], dict[str, int]] = defaultdict(
        lambda: {"doc": 0, "page": 0, "batch": 0, "missing_date": 0}
    )
    # 4. category_summary (grain: category, time_period, is_synthetic)
    category_acc: dict[tuple[str, str, bool], dict[str, int]] = defaultdict(
        lambda: {"doc": 0, "page": 0, "batch": 0, "missing_date": 0}
    )
    # 6. source_summary (grain: source_id, is_synthetic)
    source_acc: dict[tuple[str, bool], dict[str, Any]] = defaultdict(
        lambda: {
            "doc": 0,
            "page": 0,
            "batch": 0,
            "missing_date": 0,
            "extraction_failures": 0,
            "retrieved_values": [],
            "pub_dates": [],
            "verification_statuses": set(),
        }
    )

    for doc_row in document_search_rows:
        is_syn = bool(doc_row["is_synthetic"])
        period = str(doc_row["publication_period"])
        agency_key = doc_row["agency"] or "UNSPECIFIED"
        category_key = doc_row["category"] or "UNSPECIFIED"
        source_key = doc_row["source_id"] or "UNSPECIFIED"
        missing_date_inc = 1 if doc_row["publication_date"] is None else 0
        fail_inc = (
            1
            if (doc_row["extraction_status"] or "").upper() in _EXTRACTION_FAILURE_STATUSES
            else 0
        )

        a_bucket = agency_acc[(agency_key, period, is_syn)]
        a_bucket["doc"] += 1
        a_bucket["page"] += int(doc_row["page_count"])
        a_bucket["batch"] += int(doc_row["batch_record_count"])
        a_bucket["missing_date"] += missing_date_inc

        c_bucket = category_acc[(category_key, period, is_syn)]
        c_bucket["doc"] += 1
        c_bucket["page"] += int(doc_row["page_count"])
        c_bucket["batch"] += int(doc_row["batch_record_count"])
        c_bucket["missing_date"] += missing_date_inc

        s_bucket = source_acc[(source_key, is_syn)]
        s_bucket["doc"] += 1
        s_bucket["page"] += int(doc_row["page_count"])
        s_bucket["batch"] += int(doc_row["batch_record_count"])
        s_bucket["missing_date"] += missing_date_inc
        s_bucket["extraction_failures"] += fail_inc
        if doc_row["retrieved_at"]:
            s_bucket["retrieved_values"].append(doc_row["retrieved_at"])
        if doc_row["publication_date"]:
            s_bucket["pub_dates"].append(doc_row["publication_date"])

    for doc in docs:
        is_syn = bool(doc.get("is_synthetic"))
        source_key = _clean_opt(doc.get("source_id")) or "UNSPECIFIED"
        ver_status = _clean_opt(doc.get("source_verification_status"))
        if ver_status:
            source_acc[(source_key, is_syn)]["verification_statuses"].add(ver_status)

    agency_summary_rows = [
        {
            "agency": agency,
            "time_period": period,
            "is_synthetic": is_syn,
            "document_count": counts["doc"],
            "page_count": counts["page"],
            "batch_record_count": counts["batch"],
            "missing_date_count": counts["missing_date"],
            "content_origin": "aggregated_analytics",
            "data_freshness_at": freshness_at,
        }
        for (agency, period, is_syn), counts in sorted(agency_acc.items())
    ]

    category_summary_rows = [
        {
            "category": category,
            "time_period": period,
            "is_synthetic": is_syn,
            "document_count": counts["doc"],
            "page_count": counts["page"],
            "batch_record_count": counts["batch"],
            "missing_date_count": counts["missing_date"],
            "content_origin": "aggregated_analytics",
            "data_freshness_at": freshness_at,
        }
        for (category, period, is_syn), counts in sorted(category_acc.items())
    ]

    source_summary_rows = [
        {
            "source_id": source_id,
            "is_synthetic": is_syn,
            "document_count": stats["doc"],
            "page_count": stats["page"],
            "batch_record_count": stats["batch"],
            "missing_date_count": stats["missing_date"],
            "extraction_failure_count": stats["extraction_failures"],
            "latest_retrieved_at": _latest_timestamp(stats["retrieved_values"]),
            "latest_publication_date": (
                max(stats["pub_dates"]) if stats["pub_dates"] else None
            ),
            "source_verification_status": (
                sorted(stats["verification_statuses"])[0]
                if len(stats["verification_statuses"]) == 1
                else ("MIXED" if len(stats["verification_statuses"]) > 1 else None)
            ),
            "content_origin": "aggregated_analytics",
            "data_freshness_at": freshness_at,
        }
        for (source_id, is_syn), stats in sorted(source_acc.items())
    ]

    # 5. pipeline_health (honestly reports None / UNKNOWN when no run exists)
    pipeline_health_row: dict[str, Any] = {
        "bronze_latest_run_id": (
            _clean_opt(latest_bronze_run.get("bronze_ingestion_run_id"))
            if latest_bronze_run
            else None
        ),
        "bronze_latest_ingested_at": (
            _clean_opt(latest_bronze_run.get("bronze_ingested_at"))
            if latest_bronze_run
            else None
        ),
        "bronze_latest_status": (
            _clean_opt(latest_bronze_run.get("execution_status"))
            if latest_bronze_run
            else "UNKNOWN"
        ),
        "bronze_discovered": latest_bronze_run.get("discovered") if latest_bronze_run else None,
        "bronze_accepted": latest_bronze_run.get("accepted") if latest_bronze_run else None,
        "bronze_duplicates": latest_bronze_run.get("duplicates") if latest_bronze_run else None,
        "bronze_rejected": latest_bronze_run.get("rejected") if latest_bronze_run else None,
        "silver_latest_run_id": (
            _clean_opt(latest_silver_run.get("silver_run_id")) if latest_silver_run else None
        ),
        "silver_latest_processed_at": (
            _clean_opt(latest_silver_run.get("processed_at")) if latest_silver_run else None
        ),
        "silver_latest_status": (
            _clean_opt(latest_silver_run.get("execution_status"))
            if latest_silver_run
            else "UNKNOWN"
        ),
        "silver_total": latest_silver_run.get("total") if latest_silver_run else None,
        "silver_valid": latest_silver_run.get("valid") if latest_silver_run else None,
        "silver_invalid": latest_silver_run.get("invalid") if latest_silver_run else None,
        "silver_duplicates": latest_silver_run.get("duplicates") if latest_silver_run else None,
        "silver_missing_source_url": (
            latest_silver_run.get("missing_source_url") if latest_silver_run else None
        ),
        "silver_missing_date": (
            latest_silver_run.get("missing_date") if latest_silver_run else None
        ),
        "silver_missing_date_valid_docs": (
            latest_silver_run.get("missing_date_valid_docs") if latest_silver_run else None
        ),
        "silver_extraction_failures": (
            latest_silver_run.get("extraction_failures") if latest_silver_run else None
        ),
        "silver_document_extraction_failures": (
            latest_silver_run.get("document_extraction_failures") if latest_silver_run else None
        ),
        "silver_page_extraction_failures": (
            latest_silver_run.get("page_extraction_failures") if latest_silver_run else None
        ),
        "silver_batch_extraction_failures": (
            latest_silver_run.get("batch_extraction_failures") if latest_silver_run else None
        ),
        "silver_quarantine_count": len(quarantine_list),
        "silver_latest_run_quarantine_count": (
            sum(
                1
                for q in quarantine_list
                if _clean_opt(q.get("silver_run_id"))
                == _clean_opt(latest_silver_run.get("silver_run_id"))
            )
            if latest_silver_run and _clean_opt(latest_silver_run.get("silver_run_id"))
            else None
        ),
        "silver_submitted_documents": (
            latest_silver_run.get("submitted_documents") if latest_silver_run else None
        ),
        "silver_inserted_documents": (
            latest_silver_run.get("inserted_documents") if latest_silver_run else None
        ),
        "silver_submitted_batches": (
            latest_silver_run.get("submitted_batches") if latest_silver_run else None
        ),
        "silver_inserted_batches": (
            latest_silver_run.get("inserted_batches") if latest_silver_run else None
        ),
        "data_freshness_at": freshness_at,
    }

    agency_doc_total = sum(r["document_count"] for r in agency_summary_rows)
    category_doc_total = sum(r["document_count"] for r in category_summary_rows)
    source_doc_total = sum(r["document_count"] for r in source_summary_rows)
    gold_page_total = sum(int(r["page_count"]) for r in document_search_rows)
    agency_batch_total = sum(r["batch_record_count"] for r in agency_summary_rows)
    category_batch_total = sum(r["batch_record_count"] for r in category_summary_rows)
    source_batch_total = sum(r["batch_record_count"] for r in source_summary_rows)

    reconciliation = GoldReconciliation(
        silver_unique_documents=len(docs),
        gold_document_search_count=len(document_search_rows),
        agency_summary_document_total=agency_doc_total,
        category_summary_document_total=category_doc_total,
        source_summary_document_total=source_doc_total,
        silver_unique_pages=len(pages_list),
        gold_document_page_total=gold_page_total,
        silver_unique_batches=len(batches),
        gold_batch_search_count=len(batch_search_rows),
        agency_summary_batch_total=agency_batch_total,
        category_summary_batch_total=category_batch_total,
        source_summary_batch_total=source_batch_total,
        all_reconciled=(
            len(document_search_rows) == len(docs)
            and agency_doc_total == len(docs)
            and category_doc_total == len(docs)
            and source_doc_total == len(docs)
            and gold_page_total == len(pages_list)
            and len(batch_search_rows) == len(batches)
            and agency_batch_total == len(batches)
            and category_batch_total == len(batches)
            and source_batch_total == len(batches)
        ),
    )

    return GoldBuildResult(
        document_search=tuple(document_search_rows),
        batch_search=tuple(batch_search_rows),
        agency_summary=tuple(agency_summary_rows),
        category_summary=tuple(category_summary_rows),
        pipeline_health=pipeline_health_row,
        source_summary=tuple(source_summary_rows),
        reconciliation=reconciliation,
        data_freshness_at=freshness_at,
        built_at=build_timestamp,
    )


def lookup_batch_search(
    query: Optional[str],
    batch_search_rows: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Lookup batch records: exact normalized batch match first, then partial.

    Returns deterministic ordering across manufacturers, products, documents,
    and exact 1-based pages. Returns `[]` for blank or placeholder queries.
    """
    norm_query = normalize_batch_number(query)
    if norm_query is None:
        return []

    def _sort_key(row: Mapping[str, Any]) -> tuple[str, str, str, int, str]:
        return (
            (_clean_opt(row.get("manufacturer")) or "").lower(),
            (_clean_opt(row.get("product_name")) or "").lower(),
            _clean_opt(row.get("document_id")) or "",
            row.get("page_number") if isinstance(row.get("page_number"), int) else 0,
            str(row.get("batch_record_id") or ""),
        )

    exact: list[dict[str, Any]] = []
    partial: list[dict[str, Any]] = []
    for raw in batch_search_rows:
        norm_val = _clean_opt(raw.get("batch_number_normalized"))
        if not norm_val:
            continue
        if norm_val == norm_query:
            exact.append(dict(raw))
        elif norm_query in norm_val:
            partial.append(dict(raw))

    exact.sort(key=_sort_key)
    partial.sort(key=_sort_key)
    return exact + partial


__all__ = [
    "BronzeConfigError",
    "DEFAULT_AGENCY_SUMMARY_VIEW",
    "DEFAULT_BATCH_SEARCH_VIEW",
    "DEFAULT_CATEGORY_SUMMARY_VIEW",
    "DEFAULT_DOCUMENT_SEARCH_VIEW",
    "DEFAULT_MAX_SNIPPET_CHARS",
    "DEFAULT_PIPELINE_HEALTH_VIEW",
    "DEFAULT_SOURCE_SUMMARY_VIEW",
    "GoldBuildResult",
    "GoldConfig",
    "GoldReconciliation",
    "build_gold_layer",
    "lookup_batch_search",
]
