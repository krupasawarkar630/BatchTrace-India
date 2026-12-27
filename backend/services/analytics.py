"""Analytics service for BatchTrace India built on Gold summary views.

Produces reconciled distributions for agencies, categories, publication
month/year (excluding unavailable dates explicitly), source coverage, document
and batch extraction statuses, and data-quality summaries.

Safety & honesty rules:
- Never mixes synthetic (`is_synthetic=True`) and real (`is_synthetic=False`)
  counts inside the same percentage denominator.
- Returns `percentage=None` when denominator is 0 (never divides by zero).
- Never replaces unavailable telemetry with fabricated zeros or healthy labels.
- Never silently falls back from DATABRICKS to DEMO.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import SourceSummaryRow
from backend.repositories.databricks import DatabricksRepository, settings_from_env
from backend.repositories.demo import DEMO_DATA_NOTICE, DemoBatchTraceRepository
from backend.repositories.exceptions import RepositoryConfigError
from backend.services.search import INDEXED_SOURCE_NOTICE
from ingestion.silver import _parse_utc_timestamp


def _safe_pct(count: int, denominator: int) -> Optional[float]:
    if denominator <= 0:
        return None
    return round((count / denominator) * 100.0, 2)


def _latest_ts(values: list[Optional[str]]) -> Optional[str]:
    best_dt = None
    best_raw: Optional[str] = None
    for raw in values:
        if not raw or not str(raw).strip():
            continue
        cleaned = str(raw).strip()
        parsed = _parse_utc_timestamp(cleaned)
        if parsed is None:
            if best_dt is None and (best_raw is None or cleaned > best_raw):
                best_raw = cleaned
            continue
        if best_dt is None or parsed > best_dt:
            best_dt = parsed
            best_raw = cleaned
    return best_raw


@dataclass(frozen=True)
class MetricItem:
    """Single reconciled count/percentage metric entry."""

    label: str
    count: int
    denominator: int
    percentage: Optional[float]
    is_synthetic: bool
    data_mode: str
    time_period: Optional[str] = None
    availability: str = "AVAILABLE"


@dataclass(frozen=True)
class DataQualitySummary:
    """Truthful data-quality summary reconciled against Gold and pipeline health."""

    total_documents: int
    missing_publication_date_count: int
    missing_date_percentage: Optional[float]
    extraction_failure_count: int
    extraction_failure_percentage: Optional[float]
    latest_silver_total: Optional[int]
    latest_silver_valid: Optional[int]
    latest_silver_invalid: Optional[int]
    latest_silver_duplicates: Optional[int]
    latest_silver_missing_source_url: Optional[int]
    latest_silver_batch_extraction_failures: Optional[int]
    silver_quarantine_count: int
    silver_latest_run_quarantine_count: Optional[int]
    data_mode: str
    contains_synthetic: bool
    availability: str


@dataclass(frozen=True)
class AnalyticsReport:
    """Complete reconciled analytics snapshot for the active runtime mode."""

    documents_by_agency: tuple[MetricItem, ...]
    documents_by_category: tuple[MetricItem, ...]
    documents_by_month: tuple[MetricItem, ...]
    dated_document_count: int
    excluded_missing_date_count: int
    source_coverage: tuple[SourceSummaryRow, ...]
    document_extraction_status: tuple[MetricItem, ...]
    batch_extraction_status: tuple[MetricItem, ...]
    total_documents: int
    total_batches: int
    data_quality: DataQualitySummary
    data_mode: str
    contains_synthetic: bool
    data_freshness_at: Optional[str]
    indexed_scope_notice: str
    demo_notice: Optional[str] = None


class AnalyticsService:
    """Computes reconciled analytics strictly from the configured repository."""

    def __init__(self, repository: Any, *, data_mode: AppMode) -> None:
        if not isinstance(data_mode, AppMode):
            raise RepositoryConfigError("data_mode must be an AppMode value.")
        self._repository = repository
        self._data_mode = data_mode

    @property
    def data_mode(self) -> AppMode:
        return self._data_mode

    def get_analytics_report(self) -> AnalyticsReport:
        snapshot = self._repository.get_analytics()
        doc_status_rows, batch_status_rows = (
            self._repository.get_extraction_status_distributions()
        )
        pipeline = self._repository.get_pipeline_status()
        mode_str = self._data_mode.value

        # Aggregate agency counts separated by is_synthetic.
        agency_totals: dict[tuple[str, bool], int] = defaultdict(int)
        month_totals: dict[tuple[str, bool], int] = defaultdict(int)
        missing_dates_total = 0
        excluded_missing_date = 0
        dated_count = 0
        syn_doc_totals: dict[bool, int] = defaultdict(int)
        freshness_candidates: list[Optional[str]] = [pipeline.data_freshness_at]

        for row in snapshot.agency_summary:
            is_syn = bool(row.is_synthetic)
            agency_totals[(row.agency, is_syn)] += int(row.document_count)
            syn_doc_totals[is_syn] += int(row.document_count)
            missing_dates_total += int(row.missing_date_count)
            freshness_candidates.append(row.data_freshness_at)
            if row.time_period and row.time_period != "UNKNOWN":
                month_totals[(row.time_period, is_syn)] += int(row.document_count)
                dated_count += int(row.document_count)
            else:
                excluded_missing_date += int(row.document_count)

        # Category counts separated by is_synthetic.
        cat_totals: dict[tuple[str, bool], int] = defaultdict(int)
        for row in snapshot.category_summary:
            cat_totals[(row.category, bool(row.is_synthetic))] += int(row.document_count)
            freshness_candidates.append(row.data_freshness_at)

        # Source coverage & extraction failures.
        extraction_failures_total = 0
        for row in snapshot.source_summary:
            extraction_failures_total += int(row.extraction_failure_count)
            freshness_candidates.append(row.data_freshness_at)

        # Denominators kept separate for real vs synthetic rows so data is never blended.
        doc_by_agency = tuple(
            MetricItem(
                label=agency,
                count=count,
                denominator=syn_doc_totals[is_syn],
                percentage=_safe_pct(count, syn_doc_totals[is_syn]),
                is_synthetic=is_syn,
                data_mode=mode_str,
            )
            for (agency, is_syn), count in sorted(agency_totals.items())
        )

        doc_by_category = tuple(
            MetricItem(
                label=category,
                count=count,
                denominator=syn_doc_totals[is_syn],
                percentage=_safe_pct(count, syn_doc_totals[is_syn]),
                is_synthetic=is_syn,
                data_mode=mode_str,
            )
            for (category, is_syn), count in sorted(cat_totals.items())
        )

        dated_by_syn: dict[bool, int] = defaultdict(int)
        for (_, is_syn), count in month_totals.items():
            dated_by_syn[is_syn] += count

        doc_by_month = tuple(
            MetricItem(
                label=period,
                count=count,
                denominator=dated_by_syn[is_syn],
                percentage=_safe_pct(count, dated_by_syn[is_syn]),
                is_synthetic=is_syn,
                data_mode=mode_str,
                time_period=period,
            )
            for (period, is_syn), count in sorted(month_totals.items())
        )

        doc_status_by_syn: dict[bool, int] = defaultdict(int)
        for r in doc_status_rows:
            doc_status_by_syn[bool(r["is_synthetic"])] += int(r["record_count"])
        doc_extraction_dist = tuple(
            MetricItem(
                label=str(r["status"]),
                count=int(r["record_count"]),
                denominator=doc_status_by_syn[bool(r["is_synthetic"])],
                percentage=_safe_pct(
                    int(r["record_count"]), doc_status_by_syn[bool(r["is_synthetic"])]
                ),
                is_synthetic=bool(r["is_synthetic"]),
                data_mode=mode_str,
            )
            for r in sorted(
                doc_status_rows, key=lambda x: (str(x["status"]), bool(x["is_synthetic"]))
            )
        )

        batch_status_by_syn: dict[bool, int] = defaultdict(int)
        for r in batch_status_rows:
            batch_status_by_syn[bool(r["is_synthetic"])] += int(r["record_count"])
        batch_extraction_dist = tuple(
            MetricItem(
                label=str(r["status"]),
                count=int(r["record_count"]),
                denominator=batch_status_by_syn[bool(r["is_synthetic"])],
                percentage=_safe_pct(
                    int(r["record_count"]), batch_status_by_syn[bool(r["is_synthetic"])]
                ),
                is_synthetic=bool(r["is_synthetic"]),
                data_mode=mode_str,
            )
            for r in sorted(
                batch_status_rows, key=lambda x: (str(x["status"]), bool(x["is_synthetic"]))
            )
        )

        total_docs = sum(syn_doc_totals.values())
        total_batches = sum(batch_status_by_syn.values())
        contains_syn = (
            self._data_mode is AppMode.DEMO
            or any(is_syn for is_syn, cnt in syn_doc_totals.items() if cnt > 0)
            or any(is_syn for is_syn, cnt in batch_status_by_syn.items() if cnt > 0)
        )

        data_quality = DataQualitySummary(
            total_documents=total_docs,
            missing_publication_date_count=missing_dates_total,
            missing_date_percentage=_safe_pct(missing_dates_total, total_docs),
            extraction_failure_count=extraction_failures_total,
            extraction_failure_percentage=_safe_pct(extraction_failures_total, total_docs),
            latest_silver_total=pipeline.silver_total,
            latest_silver_valid=pipeline.silver_valid,
            latest_silver_invalid=pipeline.silver_invalid,
            latest_silver_duplicates=pipeline.silver_duplicates,
            latest_silver_missing_source_url=pipeline.silver_missing_source_url,
            latest_silver_batch_extraction_failures=pipeline.silver_batch_extraction_failures,
            silver_quarantine_count=pipeline.silver_quarantine_count,
            silver_latest_run_quarantine_count=pipeline.silver_latest_run_quarantine_count,
            data_mode=mode_str,
            contains_synthetic=contains_syn,
            availability="AVAILABLE" if total_docs > 0 else "EMPTY",
        )

        return AnalyticsReport(
            documents_by_agency=doc_by_agency,
            documents_by_category=doc_by_category,
            documents_by_month=doc_by_month,
            dated_document_count=dated_count,
            excluded_missing_date_count=excluded_missing_date,
            source_coverage=snapshot.source_summary,
            document_extraction_status=doc_extraction_dist,
            batch_extraction_status=batch_extraction_dist,
            total_documents=total_docs,
            total_batches=total_batches,
            data_quality=data_quality,
            data_mode=mode_str,
            contains_synthetic=contains_syn,
            data_freshness_at=_latest_ts(freshness_candidates),
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            demo_notice=DEMO_DATA_NOTICE if contains_syn else None,
        )


def create_analytics_service(
    config: AppConfig,
    *,
    env: Optional[Mapping[str, str]] = None,
    load_dotenv: bool = True,
    connect_fn: Optional[Callable[..., Any]] = None,
) -> AnalyticsService:
    """Create an AnalyticsService strictly bound to `config.mode` (no fallback)."""
    if config.mode is AppMode.DEMO:
        return AnalyticsService(DemoBatchTraceRepository(), data_mode=AppMode.DEMO)

    if config.mode is AppMode.DATABRICKS:
        settings = settings_from_env(env, load_dotenv=load_dotenv)
        repo = DatabricksRepository(
            settings,
            env=env,
            load_dotenv=load_dotenv,
            connect_fn=connect_fn,
        )
        return AnalyticsService(repo, data_mode=AppMode.DATABRICKS)

    raise RepositoryConfigError(f"Unsupported runtime mode: {config.mode!r}.")


__all__ = [
    "AnalyticsReport",
    "AnalyticsService",
    "DataQualitySummary",
    "MetricItem",
    "create_analytics_service",
]
