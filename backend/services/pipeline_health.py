"""Operational pipeline health service for BatchTrace India.

Strictly separates three independent health dimensions:
1. Application health (local Streamlit/services operational)
2. Warehouse connectivity (actual diagnostic query succeeded — never inferred from config)
3. Data freshness (valid source/table timestamps — never inferred from connectivity)

Returns partial health reports safely when an individual query fails, never
labels missing/empty telemetry as healthy, and never invents uptime or runs.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import threading
import time
from typing import Any, Callable, Mapping, Optional

from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import PipelineStatusRecord, SourceSummaryRow
from backend.repositories.databricks import DatabricksRepository, settings_from_env
from backend.repositories.demo import DEMO_DATA_NOTICE, DemoBatchTraceRepository
from backend.repositories.exceptions import (
    ConnectionTimeoutError,
    PermissionDeniedError,
    QueryTimeoutError,
    RepositoryConfigError,
    RepositoryError,
    WarehouseUnavailableError,
)
from ingestion.silver import _parse_utc_timestamp

GOLD_VIEWS: tuple[str, ...] = (
    "document_search",
    "batch_search",
    "agency_summary",
    "category_summary",
    "pipeline_health",
    "source_summary",
)

# Fields genuinely absent from the current Bronze/Silver/Gold schemas.
UNAVAILABLE_TELEMETRY_FIELDS: tuple[str, ...] = (
    "run_started_at",
    "uptime_percentage",
    "success_rate_percentage",
)

DEFAULT_OVERVIEW_HEALTH_TTL_SECONDS = 120.0


@dataclass(frozen=True)
class HealthDimension:
    """Status of one independent operational health dimension."""

    name: str
    status: str  # e.g., HEALTHY, CONNECTED, AVAILABLE, EMPTY, UNKNOWN, UNAVAILABLE, DEMO_ONLY
    detail: str


@dataclass(frozen=True)
class GoldTableStatus:
    """Availability status for one Gold view."""

    view_name: str
    status: str  # POPULATED | EMPTY | MISSING | ERROR | UNKNOWN
    detail: Optional[str] = None


@dataclass(frozen=True)
class CheckOutcome:
    """Explicit pass/fail record for each independent health check."""

    check_name: str
    succeeded: bool
    status: str
    detail: str


@dataclass(frozen=True)
class SourceFreshnessItem:
    source_id: str
    latest_retrieved_at: Optional[str]
    is_synthetic: bool
    status: str  # AVAILABLE | UNKNOWN


@dataclass(frozen=True)
class PipelineHealthReport:
    """Truthful operational snapshot separating app, warehouse, and freshness."""

    application_health: HealthDimension
    warehouse_connectivity: HealthDimension
    data_freshness: HealthDimension
    latest_run_id: Optional[str]
    run_started_at: Optional[str]
    run_completed_at: Optional[str]
    run_status: str
    input_count: Optional[int]
    accepted_count: Optional[int]
    rejected_count: Optional[int]
    duplicate_count: Optional[int]
    latest_successful_update: Optional[str]
    source_freshness: tuple[SourceFreshnessItem, ...]
    gold_tables: tuple[GoldTableStatus, ...]
    checks: tuple[CheckOutcome, ...]
    unavailable_fields: tuple[str, ...]
    data_mode: str
    is_synthetic: bool
    demo_notice: Optional[str] = None
    last_checked_at: Optional[str] = None
    is_cached_summary: bool = False


def _classify_connectivity_status(exc: RepositoryError) -> str:
    if isinstance(exc, PermissionDeniedError):
        return "PERMISSION_DENIED"
    if isinstance(exc, (ConnectionTimeoutError, QueryTimeoutError)):
        return "TIMEOUT"
    if isinstance(exc, WarehouseUnavailableError):
        return "UNAVAILABLE"
    return "ERROR"


class PipelineHealthService:
    """Reports honest, partial-failure-resilient operational health."""

    def __init__(
        self,
        repository: Any,
        *,
        data_mode: AppMode,
        now_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        if not isinstance(data_mode, AppMode):
            raise RepositoryConfigError("data_mode must be an AppMode value.")
        self._repository = repository
        self._data_mode = data_mode
        self._now_fn = now_fn or time.monotonic
        self._overview_lock = threading.Lock()
        self._overview_cache: Optional[tuple[float, PipelineHealthReport]] = None

    @property
    def data_mode(self) -> AppMode:
        return self._data_mode

    def get_health_report(self) -> PipelineHealthReport:
        mode_str = self._data_mode.value
        is_demo = self._data_mode is AppMode.DEMO
        checks: list[CheckOutcome] = []

        # 1. Application health (local only — independent of Databricks & data freshness).
        app_dim = HealthDimension(
            name="Application Health",
            status="HEALTHY",
            detail=f"Local BatchTrace services are operational in {mode_str} mode.",
        )
        checks.append(
            CheckOutcome(
                check_name="application_health",
                succeeded=True,
                status="HEALTHY",
                detail="Local service layer initialized.",
            )
        )

        # 2. Warehouse connectivity (never inferred from credentials or app health).
        if is_demo:
            wh_dim = HealthDimension(
                name="Warehouse Connectivity",
                status="DEMO_ONLY",
                detail="Databricks warehouse is not contacted in local DEMO mode.",
            )
            checks.append(
                CheckOutcome(
                    check_name="warehouse_connectivity",
                    succeeded=True,
                    status="DEMO_ONLY",
                    detail="Skipped in local DEMO mode.",
                )
            )
        else:
            try:
                ok = self._repository.check_warehouse_connectivity()
                if ok:
                    wh_dim = HealthDimension(
                        name="Warehouse Connectivity",
                        status="CONNECTED",
                        detail="Read-only diagnostic query (SELECT 1) succeeded.",
                    )
                    checks.append(
                        CheckOutcome(
                            check_name="warehouse_connectivity",
                            succeeded=True,
                            status="CONNECTED",
                            detail="SELECT 1 succeeded.",
                        )
                    )
                else:
                    wh_dim = HealthDimension(
                        name="Warehouse Connectivity",
                        status="UNKNOWN",
                        detail="Diagnostic query did not return the expected result.",
                    )
                    checks.append(
                        CheckOutcome(
                            check_name="warehouse_connectivity",
                            succeeded=False,
                            status="UNKNOWN",
                            detail="Unexpected SELECT 1 result.",
                        )
                    )
            except RepositoryError as exc:
                st = _classify_connectivity_status(exc)
                wh_dim = HealthDimension(
                    name="Warehouse Connectivity",
                    status=st,
                    detail=str(exc),
                )
                checks.append(
                    CheckOutcome(
                        check_name="warehouse_connectivity",
                        succeeded=False,
                        status=st,
                        detail=str(exc),
                    )
                )

        # 3. Pipeline status query (partial-failure safe).
        pipeline: Optional[PipelineStatusRecord] = None
        try:
            pipeline = self._repository.get_pipeline_status()
            checks.append(
                CheckOutcome(
                    check_name="pipeline_status",
                    succeeded=True,
                    status=pipeline.silver_latest_status,
                    detail="Pipeline status view queried.",
                )
            )
        except RepositoryError as exc:
            checks.append(
                CheckOutcome(
                    check_name="pipeline_status",
                    succeeded=False,
                    status="UNAVAILABLE",
                    detail=str(exc),
                )
            )

        # 4. Source freshness (partial-failure safe).
        source_freshness_items: list[SourceFreshnessItem] = []
        try:
            analytics = self._repository.get_analytics()
            for row in analytics.source_summary:
                parsed = _parse_utc_timestamp(row.latest_retrieved_at)
                source_freshness_items.append(
                    SourceFreshnessItem(
                        source_id=row.source_id,
                        latest_retrieved_at=row.latest_retrieved_at,
                        is_synthetic=row.is_synthetic,
                        status="AVAILABLE" if parsed is not None else "UNKNOWN",
                    )
                )
            checks.append(
                CheckOutcome(
                    check_name="source_freshness",
                    succeeded=True,
                    status="AVAILABLE" if source_freshness_items else "EMPTY",
                    detail=f"Inspected {len(source_freshness_items)} source summary row(s).",
                )
            )
        except RepositoryError as exc:
            checks.append(
                CheckOutcome(
                    check_name="source_freshness",
                    succeeded=False,
                    status="UNAVAILABLE",
                    detail=str(exc),
                )
            )

        # 5. Individual Gold view availability (empty table != healthy pipeline).
        gold_statuses: list[GoldTableStatus] = []
        for view_name in GOLD_VIEWS:
            try:
                v_status = self._repository.check_gold_table_availability(view_name)
                detail = (
                    "View exists and contains rows."
                    if v_status == "POPULATED"
                    else (
                        "View exists but contains 0 rows (not proof of healthy pipeline)."
                        if v_status == "EMPTY"
                        else "View was not found in the configured Gold schema."
                    )
                )
                gold_statuses.append(GoldTableStatus(view_name=view_name, status=v_status, detail=detail))
                checks.append(
                    CheckOutcome(
                        check_name=f"gold_table:{view_name}",
                        succeeded=(v_status in ("POPULATED", "EMPTY")),
                        status=v_status,
                        detail=detail,
                    )
                )
            except RepositoryError as exc:
                gold_statuses.append(
                    GoldTableStatus(view_name=view_name, status="ERROR", detail=str(exc))
                )
                checks.append(
                    CheckOutcome(
                        check_name=f"gold_table:{view_name}",
                        succeeded=False,
                        status="ERROR",
                        detail=str(exc),
                    )
                )

        # 6. Derive data freshness honestly (never inferred from warehouse connectivity).
        freshness_ts = pipeline.data_freshness_at if pipeline else None
        parsed_freshness = _parse_utc_timestamp(freshness_ts)
        if parsed_freshness is not None:
            fresh_dim = HealthDimension(
                name="Data Freshness",
                status="AVAILABLE_SYNTHETIC" if is_demo else "AVAILABLE",
                detail=f"Latest recorded timestamp: {freshness_ts}.",
            )
        else:
            fresh_dim = HealthDimension(
                name="Data Freshness",
                status="UNKNOWN",
                detail="No valid data or pipeline run timestamp is available.",
            )

        # Latest successful update is only known if the latest run itself succeeded;
        # otherwise report None honestly (current Gold view tracks latest run only).
        latest_success: Optional[str] = None
        if pipeline and pipeline.silver_latest_status in ("COMPLETED", "DEMO_SYNTHETIC"):
            if _parse_utc_timestamp(pipeline.silver_latest_processed_at) is not None:
                latest_success = pipeline.silver_latest_processed_at

        has_run = bool(
            pipeline
            and (pipeline.silver_latest_run_id or pipeline.bronze_latest_run_id)
        )
        run_status = (
            pipeline.silver_latest_status
            if (pipeline and pipeline.silver_latest_run_id)
            else (
                pipeline.bronze_latest_status
                if (pipeline and pipeline.bronze_latest_run_id)
                else "UNKNOWN"
            )
        )

        # Prefer Silver metrics when Silver ran; otherwise Bronze counts if available.
        input_count = (
            pipeline.silver_total
            if (pipeline and pipeline.silver_total is not None)
            else (pipeline.bronze_discovered if pipeline else None)
        )
        accepted_count = (
            pipeline.silver_valid
            if (pipeline and pipeline.silver_valid is not None)
            else (pipeline.bronze_accepted if pipeline else None)
        )
        rejected_count = (
            pipeline.silver_invalid
            if (pipeline and pipeline.silver_invalid is not None)
            else (pipeline.bronze_rejected if pipeline else None)
        )
        duplicate_count = (
            pipeline.silver_duplicates
            if (pipeline and pipeline.silver_duplicates is not None)
            else (pipeline.bronze_duplicates if pipeline else None)
        )

        return PipelineHealthReport(
            application_health=app_dim,
            warehouse_connectivity=wh_dim,
            data_freshness=fresh_dim,
            latest_run_id=(
                (pipeline.silver_latest_run_id or pipeline.bronze_latest_run_id)
                if has_run and pipeline
                else None
            ),
            run_started_at=None,  # Not recorded in current Bronze/Silver schemas.
            run_completed_at=(
                (pipeline.silver_latest_processed_at or pipeline.bronze_latest_ingested_at)
                if has_run and pipeline
                else None
            ),
            run_status=run_status,
            input_count=input_count,
            accepted_count=accepted_count,
            rejected_count=rejected_count,
            duplicate_count=duplicate_count,
            latest_successful_update=latest_success,
            source_freshness=tuple(source_freshness_items),
            gold_tables=tuple(gold_statuses),
            checks=tuple(checks),
            unavailable_fields=UNAVAILABLE_TELEMETRY_FIELDS,
            data_mode=mode_str,
            is_synthetic=is_demo,
            demo_notice=DEMO_DATA_NOTICE if is_demo else None,
            last_checked_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            is_cached_summary=False,
        )

    def get_overview_health_summary(
        self,
        *,
        ttl_seconds: float = DEFAULT_OVERVIEW_HEALTH_TTL_SECONDS,
        force_refresh: bool = False,
    ) -> PipelineHealthReport:
        """Return a TTL-cached health summary for Overview to avoid repeated live Gold probes."""
        now = float(self._now_fn())
        if not force_refresh and ttl_seconds > 0:
            with self._overview_lock:
                cached = self._overview_cache
                if cached is not None:
                    cached_at, report = cached
                    if (now - cached_at) <= ttl_seconds:
                        return replace(report, is_cached_summary=True)

        fresh = self.get_health_report()
        if ttl_seconds > 0:
            with self._overview_lock:
                self._overview_cache = (float(self._now_fn()), fresh)
        return fresh


def create_pipeline_health_service(
    config: AppConfig,
    *,
    env: Optional[Mapping[str, str]] = None,
    load_dotenv: bool = True,
    connect_fn: Optional[Callable[..., Any]] = None,
) -> PipelineHealthService:
    """Create a PipelineHealthService strictly bound to `config.mode` (no fallback)."""
    if config.mode is AppMode.DEMO:
        return PipelineHealthService(DemoBatchTraceRepository(), data_mode=AppMode.DEMO)

    if config.mode is AppMode.DATABRICKS:
        settings = settings_from_env(env, load_dotenv=load_dotenv)
        repo = DatabricksRepository(
            settings,
            env=env,
            load_dotenv=load_dotenv,
            connect_fn=connect_fn,
        )
        return PipelineHealthService(repo, data_mode=AppMode.DATABRICKS)

    raise RepositoryConfigError(f"Unsupported runtime mode: {config.mode!r}.")


__all__ = [
    "CheckOutcome",
    "GOLD_VIEWS",
    "GoldTableStatus",
    "HealthDimension",
    "PipelineHealthReport",
    "PipelineHealthService",
    "SourceFreshnessItem",
    "UNAVAILABLE_TELEMETRY_FIELDS",
    "create_pipeline_health_service",
]
