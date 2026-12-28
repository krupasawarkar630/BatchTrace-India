"""Read-only Gold-view & evidence cache wrapper for resilient Databricks fallback.

Caches the last successfully retrieved read-only results from Databricks in
both process memory and a local JSON cache directory (compatible with Render's
ephemeral container filesystem).

Honesty & safety rules:
- Never invents records or fabricates successful queries.
- Never caches credentials, tokens, or connection settings.
- Never treats expired cache entries as valid fallback.
- Never caches `check_warehouse_connectivity()` or `check_gold_table_availability()`,
  so operational health checks remain strictly truthful.
- Tracks explicit connection states: Live, Connecting, Cached Data, Unavailable.
"""

from __future__ import annotations

import contextvars
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Callable, Optional, TypeVar

from backend.repositories.contracts import (
    AgencySummaryRow,
    AnalyticsSnapshot,
    BatchSearchItem,
    CategorySummaryRow,
    DocumentDetail,
    DocumentSummary,
    PageEvidence,
    PaginatedResult,
    PaginationParams,
    PipelineStatusRecord,
    SourceSummaryRow,
)
from backend.repositories.exceptions import (
    MalformedQueryError,
    RepositoryConfigError,
    RepositoryError,
)

logger = logging.getLogger("batchtrace.cache")

STATE_LIVE = "Live"
STATE_CONNECTING = "Connecting"
STATE_CACHED = "Cached Data"
STATE_UNAVAILABLE = "Unavailable"

DEFAULT_CACHE_TTL_SECONDS = 3600.0
DEFAULT_CACHE_DIR = Path(tempfile.gettempdir()) / "batchtrace_gold_cache"

T = TypeVar("T")

_FALLBACK_EXCLUDED_ERRORS = (RepositoryConfigError, MalformedQueryError)


def _utc_iso(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_cache_dir() -> Path:
    raw = os.environ.get("BATCHTRACE_CACHE_DIR", "").strip()
    return Path(raw) if raw else DEFAULT_CACHE_DIR


def default_cache_ttl_seconds() -> float:
    raw = os.environ.get("BATCHTRACE_CACHE_TTL_SECONDS", "").strip()
    if not raw:
        return DEFAULT_CACHE_TTL_SECONDS
    try:
        parsed = float(raw)
        if parsed > 0:
            return parsed
    except ValueError:
        pass
    return DEFAULT_CACHE_TTL_SECONDS


@dataclass(frozen=True)
class CacheStatusSnapshot:
    """Thread-safe, per-render snapshot of the current connection and cache state."""

    state: str  # Live | Connecting | Cached Data | Unavailable
    last_refresh_at: Optional[str] = None
    last_error_message: Optional[str] = None
    cached_entry_count: int = 0
    queries_executed: int = 0


@dataclass
class _RenderCycleState:
    live: bool = False
    cached: bool = False
    failed: bool = False
    health_failed: bool = False
    queries_executed: int = 0
    last_error_message: Optional[str] = None
    last_refresh_at: Optional[str] = None


_render_cycle_var: contextvars.ContextVar[Optional[_RenderCycleState]] = (
    contextvars.ContextVar("batchtrace_render_cycle", default=None)
)


def _serialize_paginated(res: PaginatedResult[Any]) -> dict[str, Any]:
    return {
        "items": [asdict(item) for item in res.items],
        "limit": res.limit,
        "offset": res.offset,
        "has_more": res.has_more,
        "total_count": res.total_count,
    }


def _deserialize_paginated(payload: dict[str, Any], item_cls: type[T]) -> PaginatedResult[T]:
    return PaginatedResult(
        items=tuple(item_cls(**row) for row in payload["items"]),
        limit=int(payload["limit"]),
        offset=int(payload["offset"]),
        has_more=bool(payload["has_more"]),
        total_count=payload.get("total_count"),
    )


def _serialize_doc_detail(detail: Optional[DocumentDetail]) -> Optional[dict[str, Any]]:
    if detail is None:
        return None
    return {"summary": asdict(detail.summary)}


def _deserialize_doc_detail(payload: Optional[dict[str, Any]]) -> Optional[DocumentDetail]:
    if payload is None:
        return None
    return DocumentDetail(summary=DocumentSummary(**payload["summary"]))


def _serialize_batch_item(item: Optional[BatchSearchItem]) -> Optional[dict[str, Any]]:
    return asdict(item) if item is not None else None


def _deserialize_batch_item(payload: Optional[dict[str, Any]]) -> Optional[BatchSearchItem]:
    return BatchSearchItem(**payload) if payload is not None else None


def _serialize_analytics(snap: AnalyticsSnapshot) -> dict[str, Any]:
    return {
        "agency_summary": [asdict(r) for r in snap.agency_summary],
        "category_summary": [asdict(r) for r in snap.category_summary],
        "source_summary": [asdict(r) for r in snap.source_summary],
    }


def _deserialize_analytics(payload: dict[str, Any]) -> AnalyticsSnapshot:
    return AnalyticsSnapshot(
        agency_summary=tuple(AgencySummaryRow(**r) for r in payload["agency_summary"]),
        category_summary=tuple(CategorySummaryRow(**r) for r in payload["category_summary"]),
        source_summary=tuple(SourceSummaryRow(**r) for r in payload["source_summary"]),
    )


def _serialize_distributions(
    dists: tuple[list[dict[str, Any]], list[dict[str, Any]]],
) -> dict[str, Any]:
    return {"doc_rows": dists[0], "batch_rows": dists[1]}


def _deserialize_distributions(
    payload: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    return list(payload["doc_rows"]), list(payload["batch_rows"])


def _serialize_pipeline_status(rec: PipelineStatusRecord) -> dict[str, Any]:
    return asdict(rec)


def _deserialize_pipeline_status(payload: dict[str, Any]) -> PipelineStatusRecord:
    return PipelineStatusRecord(**payload)


class CachedDatabricksRepository:
    """Thread-safe, disk-backed read-only cache wrapper around a Databricks repository."""

    def __init__(
        self,
        inner: Any,
        *,
        cache_dir: Optional[Path] = None,
        ttl_seconds: Optional[float] = None,
        now_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self._inner = inner
        self._cache_dir = Path(cache_dir) if cache_dir is not None else default_cache_dir()
        ttl = ttl_seconds if ttl_seconds is not None else default_cache_ttl_seconds()
        if ttl <= 0:
            raise RepositoryConfigError("ttl_seconds must be greater than zero.")
        self._ttl_seconds = float(ttl)
        self._now_fn = now_fn or time.time
        self._lock = threading.RLock()
        self._memory: dict[str, tuple[float, str, Any]] = {}
        self._last_refresh_at: Optional[str] = None
        self._default_cycle = _RenderCycleState()

    @property
    def inner(self) -> Any:
        return self._inner

    @property
    def settings(self) -> Any:
        return getattr(self._inner, "settings", None)

    def close(self) -> None:
        close_fn = getattr(self._inner, "close", None)
        if callable(close_fn):
            close_fn()

    def _current_cycle(self) -> _RenderCycleState:
        cycle = _render_cycle_var.get()
        if cycle is None:
            return self._default_cycle
        return cycle

    def begin_render_cycle(self) -> None:
        """Reset per-render-cycle status tracking in the current thread/context."""
        _render_cycle_var.set(_RenderCycleState())

    def get_status_snapshot(self) -> CacheStatusSnapshot:
        """Return the honest connection state for the current render cycle."""
        cycle = self._current_cycle()
        with self._lock:
            last_refresh = cycle.last_refresh_at or self._last_refresh_at
            cached_count = len(self._memory)

        if cycle.cached:
            state = STATE_CACHED
        elif cycle.health_failed or cycle.failed:
            state = STATE_UNAVAILABLE
        elif cycle.live:
            state = STATE_LIVE
        else:
            state = STATE_CONNECTING
        return CacheStatusSnapshot(
            state=state,
            last_refresh_at=last_refresh,
            last_error_message=cycle.last_error_message,
            cached_entry_count=cached_count,
            queries_executed=cycle.queries_executed,
        )

    def _cache_key(self, method: str, args_dict: dict[str, Any]) -> str:
        canonical = json.dumps({"m": method, "a": args_dict}, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _disk_path(self, key: str) -> Path:
        return self._cache_dir / f"{key}.json"

    def _write_entry(self, key: str, payload: Any, now_epoch: float) -> str:
        ts_iso = _utc_iso(now_epoch)
        with self._lock:
            self._memory[key] = (now_epoch, ts_iso, payload)
            self._last_refresh_at = ts_iso
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            target = self._disk_path(key)
            tmp = target.with_suffix(".tmp")
            envelope = {
                "cached_at_epoch": now_epoch,
                "cached_at_iso": ts_iso,
                "payload": payload,
            }
            tmp.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
        except OSError as exc:
            logger.debug("Unable to persist Gold cache entry to disk: %s", exc)
        return ts_iso

    def _read_entry(self, key: str) -> Optional[tuple[float, str, Any]]:
        now_epoch = self._now_fn()
        with self._lock:
            mem = self._memory.get(key)
            if mem is not None:
                cached_at, ts_iso, payload = mem
                if (now_epoch - cached_at) <= self._ttl_seconds:
                    return mem
                self._memory.pop(key, None)

        path = self._disk_path(key)
        if not path.is_file():
            return None
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
            cached_at = float(envelope["cached_at_epoch"])
            ts_iso = str(envelope["cached_at_iso"])
            payload = envelope["payload"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

        if (now_epoch - cached_at) > self._ttl_seconds:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return None

        entry = (cached_at, ts_iso, payload)
        with self._lock:
            self._memory[key] = entry
        return entry

    def _execute_cached(
        self,
        method: str,
        args_dict: dict[str, Any],
        live_fn: Callable[[], T],
        serialize_fn: Callable[[T], Any],
        deserialize_fn: Callable[[Any], T],
    ) -> T:
        key = self._cache_key(method, args_dict)
        cycle = self._current_cycle()
        cycle.queries_executed += 1
        try:
            result = live_fn()
        except _FALLBACK_EXCLUDED_ERRORS:
            cycle.failed = True
            raise
        except RepositoryError as exc:
            entry = self._read_entry(key)
            if entry is not None:
                _, ts_iso, payload = entry
                try:
                    restored = deserialize_fn(payload)
                except (KeyError, TypeError, ValueError):
                    restored = None
                if restored is not None:
                    cycle.cached = True
                    cycle.last_refresh_at = ts_iso
                    cycle.last_error_message = str(exc)
                    with self._lock:
                        self._last_refresh_at = ts_iso
                    logger.info(
                        "Serving cached Gold result for %s (last refresh: %s)",
                        method,
                        ts_iso,
                    )
                    return restored
            cycle.failed = True
            cycle.last_error_message = str(exc)
            raise

        now_epoch = self._now_fn()
        ts_iso = self._write_entry(key, serialize_fn(result), now_epoch)
        cycle.live = True
        cycle.last_refresh_at = ts_iso
        return result

    @staticmethod
    def _page_dict(pagination: Optional[PaginationParams]) -> dict[str, int]:
        p = pagination or PaginationParams()
        return {"limit": p.limit, "offset": p.offset}

    def list_documents(
        self,
        *,
        pagination: Optional[PaginationParams] = None,
        source_id: Optional[str] = None,
        agency: Optional[str] = None,
        category: Optional[str] = None,
    ) -> PaginatedResult[DocumentSummary]:
        return self._execute_cached(
            "list_documents",
            {
                "pagination": self._page_dict(pagination),
                "source_id": source_id,
                "agency": agency,
                "category": category,
            },
            lambda: self._inner.list_documents(
                pagination=pagination,
                source_id=source_id,
                agency=agency,
                category=category,
            ),
            _serialize_paginated,
            lambda p: _deserialize_paginated(p, DocumentSummary),
        )

    def search_documents_filtered(
        self,
        *,
        query: Optional[str] = None,
        agency: Optional[str] = None,
        category: Optional[str] = None,
        source_id: Optional[str] = None,
        extraction_status: Optional[str] = None,
        document_status: Optional[str] = None,
        published_from: Optional[str] = None,
        published_to: Optional[str] = None,
        sort_by: str = "document_id",
        pagination: Optional[PaginationParams] = None,
    ) -> PaginatedResult[DocumentSummary]:
        return self._execute_cached(
            "search_documents_filtered",
            {
                "query": query,
                "agency": agency,
                "category": category,
                "source_id": source_id,
                "extraction_status": extraction_status,
                "document_status": document_status,
                "published_from": published_from,
                "published_to": published_to,
                "sort_by": sort_by,
                "pagination": self._page_dict(pagination),
            },
            lambda: self._inner.search_documents_filtered(
                query=query,
                agency=agency,
                category=category,
                source_id=source_id,
                extraction_status=extraction_status,
                document_status=document_status,
                published_from=published_from,
                published_to=published_to,
                sort_by=sort_by,
                pagination=pagination,
            ),
            _serialize_paginated,
            lambda p: _deserialize_paginated(p, DocumentSummary),
        )

    def get_document_detail(self, document_id: str) -> Optional[DocumentDetail]:
        return self._execute_cached(
            "get_document_detail",
            {"document_id": document_id},
            lambda: self._inner.get_document_detail(document_id),
            _serialize_doc_detail,
            _deserialize_doc_detail,
        )

    def get_page_evidence(
        self,
        document_id: str,
        *,
        page_number: Optional[int] = None,
        pagination: Optional[PaginationParams] = None,
    ) -> PaginatedResult[PageEvidence]:
        return self._execute_cached(
            "get_page_evidence",
            {
                "document_id": document_id,
                "page_number": page_number,
                "pagination": self._page_dict(pagination),
            },
            lambda: self._inner.get_page_evidence(
                document_id,
                page_number=page_number,
                pagination=pagination,
            ),
            _serialize_paginated,
            lambda p: _deserialize_paginated(p, PageEvidence),
        )

    def search_batches(
        self,
        batch_query: str,
        *,
        pagination: Optional[PaginationParams] = None,
        manufacturer: Optional[str] = None,
        product_name: Optional[str] = None,
    ) -> PaginatedResult[BatchSearchItem]:
        return self._execute_cached(
            "search_batches",
            {
                "batch_query": batch_query,
                "pagination": self._page_dict(pagination),
                "manufacturer": manufacturer,
                "product_name": product_name,
            },
            lambda: self._inner.search_batches(
                batch_query,
                pagination=pagination,
                manufacturer=manufacturer,
                product_name=product_name,
            ),
            _serialize_paginated,
            lambda p: _deserialize_paginated(p, BatchSearchItem),
        )

    def search_batches_filtered(
        self,
        *,
        batch_query: Optional[str] = None,
        product_name: Optional[str] = None,
        manufacturer: Optional[str] = None,
        reporting_lab: Optional[str] = None,
        alert_month: Optional[str] = None,
        list_type: Optional[str] = None,
        document_id: Optional[str] = None,
        sort_by: str = "relevance",
        pagination: Optional[PaginationParams] = None,
    ) -> PaginatedResult[BatchSearchItem]:
        return self._execute_cached(
            "search_batches_filtered",
            {
                "batch_query": batch_query,
                "product_name": product_name,
                "manufacturer": manufacturer,
                "reporting_lab": reporting_lab,
                "alert_month": alert_month,
                "list_type": list_type,
                "document_id": document_id,
                "sort_by": sort_by,
                "pagination": self._page_dict(pagination),
            },
            lambda: self._inner.search_batches_filtered(
                batch_query=batch_query,
                product_name=product_name,
                manufacturer=manufacturer,
                reporting_lab=reporting_lab,
                alert_month=alert_month,
                list_type=list_type,
                document_id=document_id,
                sort_by=sort_by,
                pagination=pagination,
            ),
            _serialize_paginated,
            lambda p: _deserialize_paginated(p, BatchSearchItem),
        )

    def get_batch_record(self, batch_record_id: str) -> Optional[BatchSearchItem]:
        return self._execute_cached(
            "get_batch_record",
            {"batch_record_id": batch_record_id},
            lambda: self._inner.get_batch_record(batch_record_id),
            _serialize_batch_item,
            _deserialize_batch_item,
        )

    def get_analytics(self) -> AnalyticsSnapshot:
        return self._execute_cached(
            "get_analytics",
            {},
            self._inner.get_analytics,
            _serialize_analytics,
            _deserialize_analytics,
        )

    def get_extraction_status_distributions(
        self,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        return self._execute_cached(
            "get_extraction_status_distributions",
            {},
            self._inner.get_extraction_status_distributions,
            _serialize_distributions,
            _deserialize_distributions,
        )

    def get_pipeline_status(self) -> PipelineStatusRecord:
        return self._execute_cached(
            "get_pipeline_status",
            {},
            self._inner.get_pipeline_status,
            _serialize_pipeline_status,
            _deserialize_pipeline_status,
        )

    def check_warehouse_connectivity(self) -> bool:
        """Always probe the live warehouse (never cached)."""
        cycle = self._current_cycle()
        cycle.queries_executed += 1
        try:
            ok = self._inner.check_warehouse_connectivity()
        except RepositoryError as exc:
            cycle.health_failed = True
            cycle.failed = True
            cycle.last_error_message = str(exc)
            raise
        if ok:
            cycle.live = True
        else:
            cycle.health_failed = True
            cycle.failed = True
            cycle.last_error_message = "Warehouse diagnostic query did not return expected result."
        return bool(ok)

    def check_gold_table_availability(self, view_name: str) -> str:
        """Always probe live Gold view availability (never cached)."""
        cycle = self._current_cycle()
        cycle.queries_executed += 1
        try:
            status = self._inner.check_gold_table_availability(view_name)
        except RepositoryError as exc:
            cycle.health_failed = True
            cycle.failed = True
            cycle.last_error_message = str(exc)
            raise
        if status in ("MISSING", "ERROR"):
            cycle.health_failed = True
            cycle.failed = True
            cycle.last_error_message = f"Gold view '{view_name}' reported status '{status}'."
        else:
            cycle.live = True
        return status


__all__ = [
    "CacheStatusSnapshot",
    "CachedDatabricksRepository",
    "DEFAULT_CACHE_DIR",
    "DEFAULT_CACHE_TTL_SECONDS",
    "STATE_CACHED",
    "STATE_CONNECTING",
    "STATE_LIVE",
    "STATE_UNAVAILABLE",
]
