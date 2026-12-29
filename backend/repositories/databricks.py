"""Official Databricks SQL Connector repository adapter for BatchTrace India.

Reads host, HTTP path, catalog/schemas, and authentication from secure runtime
environment variables (never hardcodes credentials and never logs or echoes
secrets). Uses native Databricks named SQL parameter binding (`:param`) for all
user-controlled values and validates all Unity Catalog identifiers strictly.

Never silently falls back to DEMO data when BATCHTRACE_MODE=DATABRICKS.
Live Databricks connectivity remains NOT VERIFIED until a real diagnostic query
succeeds against a real workspace.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Iterator, Mapping, Optional
from urllib.parse import urlsplit
import weakref

from backend.core.config import AppMode, DEFAULT_DOTENV_PATH, load_config, parse_dotenv_file
from backend.core.normalization import normalize_batch_number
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
    ConnectionTimeoutError,
    RepositoryConfigError,
    RepositoryError,
    WarehouseUnavailableError,
    classify_connector_error,
)
from ingestion.bronze import BronzeConfigError, validate_sql_identifier

SUPPORTED_AUTH_TYPES: tuple[str, ...] = ("oauth-u2m", "oauth-m2m", "pat")
DEFAULT_AUTH_TYPE = "oauth-u2m"
OAUTH_M2M_SQL_SCOPE = "sql:restricted-query"
DEFAULT_CONNECT_TIMEOUT_SECONDS = 20.0
DEFAULT_QUERY_TIMEOUT_SECONDS = 30.0
MAX_TIMEOUT_SECONDS = 300.0
MAX_ANALYTICS_ROWS = 500
DEFAULT_READ_MAX_ATTEMPTS = 3
MAX_READ_ATTEMPTS = 5
DEFAULT_RETRY_BACKOFF_SECONDS = 1.0
MAX_RETRY_BACKOFF_SECONDS = 30.0
MAX_TRACKED_IDLE_CONNECTIONS = 16
_TRANSIENT_READ_ERRORS = (WarehouseUnavailableError, ConnectionTimeoutError)


class _ThreadConnectionSlot:
    """Per-thread reusable connection holder tracked via weakref for lifecycle cleanup."""

    __slots__ = ("connection", "in_use", "close_requested", "__weakref__")

    def __init__(self, connection: Any, *, in_use: bool = False) -> None:
        self.connection = connection
        self.in_use = in_use
        self.close_requested = False


def _safe_close_connection(connection: Any) -> None:
    if connection is not None:
        try:
            connection.close()
        except Exception:
            pass


def _looks_like_placeholder(value: str) -> bool:
    return value.startswith("<") and value.endswith(">")


def _validate_host(value: Optional[str]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RepositoryConfigError(
            "DATABRICKS_HOST is required in DATABRICKS mode. "
            "Set it to your workspace hostname (with or without 'https://')."
        )
    cleaned = value.strip()
    if _looks_like_placeholder(cleaned) or any(ch.isspace() for ch in cleaned):
        raise RepositoryConfigError(
            "DATABRICKS_HOST contains a placeholder or whitespace value."
        )

    if "://" in cleaned:
        parsed = urlsplit(cleaned)
        if parsed.scheme.lower() != "https":
            raise RepositoryConfigError(
                "DATABRICKS_HOST must use 'https://' when a URL scheme is provided."
            )
        if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
            raise RepositoryConfigError(
                "DATABRICKS_HOST must not contain embedded credentials."
            )
        if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
            raise RepositoryConfigError(
                "DATABRICKS_HOST must not contain a path, query, or fragment."
            )
        hostname = (parsed.hostname or "").strip().rstrip(".")
    else:
        if "@" in cleaned or "?" in cleaned or "#" in cleaned:
            raise RepositoryConfigError(
                "DATABRICKS_HOST contains invalid URL components or credentials."
            )
        stripped = cleaned.rstrip("/")
        if "/" in stripped or ":" in stripped:
            raise RepositoryConfigError(
                "DATABRICKS_HOST must be a bare workspace hostname without path or port."
            )
        hostname = stripped.rstrip(".")

    if not hostname or _looks_like_placeholder(hostname) or "/" in hostname:
        raise RepositoryConfigError(
            "DATABRICKS_HOST must be a valid workspace hostname."
        )
    return hostname


def _validate_http_path(value: Optional[str]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RepositoryConfigError(
            "DATABRICKS_HTTP_PATH is required in DATABRICKS mode."
        )
    cleaned = value.strip()
    if _looks_like_placeholder(cleaned) or any(ch.isspace() for ch in cleaned):
        raise RepositoryConfigError(
            "DATABRICKS_HTTP_PATH contains a placeholder or whitespace value."
        )
    if not cleaned.startswith("/"):
        raise RepositoryConfigError(
            "DATABRICKS_HTTP_PATH must start with '/'."
        )
    return cleaned


def _validate_identifier(value: Optional[str], field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RepositoryConfigError(f"Required setting '{field_name}' is missing.")
    try:
        return validate_sql_identifier(value, field_name=field_name)
    except BronzeConfigError as exc:
        raise RepositoryConfigError(str(exc)) from exc


def _validate_timeout(value: float, field_name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
        or value > MAX_TIMEOUT_SECONDS
    ):
        raise RepositoryConfigError(
            f"'{field_name}' must be a finite number in (0, {MAX_TIMEOUT_SECONDS}]."
        )
    return float(value)


def _require_non_empty_param(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RepositoryConfigError(f"'{field_name}' must be a non-empty string.")
    return value.strip()


@dataclass(frozen=True)
class DatabricksConnectionSettings:
    """Validated non-secret Databricks SQL connection settings.

    Tokens and client secrets are intentionally excluded so they can never appear
    in repr output, logs, or UI state.
    """

    host: str
    http_path: str
    catalog: str
    schema_silver: str
    schema_gold: str
    auth_type: str = DEFAULT_AUTH_TYPE
    connect_timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SECONDS
    query_timeout_seconds: float = DEFAULT_QUERY_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        normalized_host = _validate_host(self.host)
        object.__setattr__(self, "host", normalized_host)
        _validate_http_path(self.http_path)
        _validate_identifier(self.catalog, "DATABRICKS_CATALOG")
        _validate_identifier(self.schema_silver, "DATABRICKS_SCHEMA_SILVER")
        _validate_identifier(self.schema_gold, "DATABRICKS_SCHEMA_GOLD")
        if self.auth_type not in SUPPORTED_AUTH_TYPES:
            raise RepositoryConfigError(
                f"Unsupported DATABRICKS_AUTH_TYPE '{self.auth_type}'. "
                f"Allowed values: {', '.join(SUPPORTED_AUTH_TYPES)}."
            )
        _validate_timeout(self.connect_timeout_seconds, "connect_timeout_seconds")
        _validate_timeout(self.query_timeout_seconds, "query_timeout_seconds")

    def __repr__(self) -> str:
        return (
            "DatabricksConnectionSettings("
            f"auth_type={self.auth_type!r}, "
            f"catalog={self.catalog!r}, "
            f"schema_silver={self.schema_silver!r}, "
            f"schema_gold={self.schema_gold!r}, "
            f"connect_timeout_seconds={self.connect_timeout_seconds!r}, "
            f"query_timeout_seconds={self.query_timeout_seconds!r}"
            ")"
        )

    def qualified_gold_view(self, view_name: str) -> str:
        safe_view = _validate_identifier(view_name, "view_name")
        return f"`{self.catalog}`.`{self.schema_gold}`.`{safe_view}`"

    def qualified_silver_table(self, table_name: str) -> str:
        safe_table = _validate_identifier(table_name, "table_name")
        return f"`{self.catalog}`.`{self.schema_silver}`.`{safe_table}`"


@dataclass(frozen=True)
class _AuthMaterial:
    """Ephemeral auth values excluded from repr and never retained on repository state."""

    auth_type: str
    access_token: Optional[str] = field(default=None, repr=False)
    client_id: Optional[str] = field(default=None, repr=False)
    client_secret: Optional[str] = field(default=None, repr=False)

    def secret_values(self) -> tuple[Optional[str], ...]:
        return (self.access_token, self.client_secret)


def _effective_env(
    env: Optional[Mapping[str, str]],
    *,
    load_dotenv: bool,
    dotenv_path: Optional[Path] = None,
) -> Mapping[str, str]:
    if not load_dotenv:
        return os.environ if env is None else env
    if env is not None:
        if dotenv_path is None:
            return env
        merged = dict(parse_dotenv_file(Path(dotenv_path)))
        merged.update(env)
        return merged
    target = DEFAULT_DOTENV_PATH if dotenv_path is None else Path(dotenv_path)
    merged = dict(parse_dotenv_file(target))
    merged.update(os.environ)
    return merged


def _read_stripped(env: Mapping[str, str], key: str) -> Optional[str]:
    val = env.get(key)
    if val is None:
        return None
    stripped = val.strip()
    return stripped if stripped else None


def settings_from_env(
    env: Optional[Mapping[str, str]] = None,
    *,
    load_dotenv: bool = True,
    dotenv_path: Optional[Path] = None,
) -> DatabricksConnectionSettings:
    """Load validated non-secret DatabricksConnectionSettings from env/dotenv."""
    source_env = _effective_env(env, load_dotenv=load_dotenv, dotenv_path=dotenv_path)
    try:
        app_cfg = load_config(source_env, load_dotenv=False, validate=False)
    except ValueError as exc:
        raise RepositoryConfigError(str(exc)) from exc

    if app_cfg.mode is not AppMode.DATABRICKS:
        raise RepositoryConfigError(
            f"Databricks repository requires BATCHTRACE_MODE=DATABRICKS "
            f"(current mode: {app_cfg.mode.value}). "
            "Will not construct Databricks settings in DEMO mode or silently switch modes."
        )

    raw_auth = (_read_stripped(source_env, "DATABRICKS_AUTH_TYPE") or DEFAULT_AUTH_TYPE).lower()
    return DatabricksConnectionSettings(
        host=_validate_host(app_cfg.databricks_host),
        http_path=_validate_http_path(app_cfg.databricks_http_path),
        catalog=_validate_identifier(app_cfg.databricks_catalog, "DATABRICKS_CATALOG"),
        schema_silver=_validate_identifier(
            app_cfg.databricks_schema_silver, "DATABRICKS_SCHEMA_SILVER"
        ),
        schema_gold=_validate_identifier(
            app_cfg.databricks_schema_gold, "DATABRICKS_SCHEMA_GOLD"
        ),
        auth_type=raw_auth,
    )


def _resolve_auth_material(
    auth_type: str,
    env: Mapping[str, str],
) -> _AuthMaterial:
    if auth_type == "oauth-u2m":
        return _AuthMaterial(auth_type=auth_type)

    if auth_type == "pat":
        raw_token = env.get("DATABRICKS_TOKEN")
        if raw_token is None or not raw_token.strip():
            raise RepositoryConfigError(
                "DATABRICKS_AUTH_TYPE=pat requires a valid DATABRICKS_TOKEN in your "
                "local environment or gitignored .env file. Prefer oauth-u2m where supported."
            )
        if any(ch.isspace() for ch in raw_token):
            raise RepositoryConfigError(
                "DATABRICKS_TOKEN must not contain whitespace or newline characters."
            )
        if _looks_like_placeholder(raw_token):
            raise RepositoryConfigError(
                "DATABRICKS_TOKEN contains a template placeholder value. "
                "Set a real token in your gitignored .env file or prefer oauth-u2m."
            )
        return _AuthMaterial(auth_type=auth_type, access_token=raw_token)

    if auth_type == "oauth-m2m":
        client_id = _read_stripped(env, "DATABRICKS_CLIENT_ID")
        client_secret = _read_stripped(env, "DATABRICKS_CLIENT_SECRET")
        if not client_id or not client_secret:
            raise RepositoryConfigError(
                "DATABRICKS_AUTH_TYPE=oauth-m2m requires both DATABRICKS_CLIENT_ID and "
                "DATABRICKS_CLIENT_SECRET (e.g., injected by Databricks Apps runtime)."
            )
        return _AuthMaterial(
            auth_type=auth_type,
            client_id=client_id,
            client_secret=client_secret,
        )

    raise RepositoryConfigError(
        f"Unsupported DATABRICKS_AUTH_TYPE '{auth_type}'. "
        f"Allowed values: {', '.join(SUPPORTED_AUTH_TYPES)}."
    )


def _build_connect_kwargs(
    settings: DatabricksConnectionSettings,
    auth: _AuthMaterial,
) -> dict[str, Any]:
    statement_timeout_seconds = max(1, int(math.ceil(settings.query_timeout_seconds)))
    kwargs: dict[str, Any] = {
        "server_hostname": settings.host,
        "http_path": settings.http_path,
        "_socket_timeout": settings.connect_timeout_seconds,
        "session_configuration": {
            "STATEMENT_TIMEOUT": str(statement_timeout_seconds),
        },
    }
    if auth.auth_type == "oauth-u2m":
        kwargs["auth_type"] = "databricks-oauth"
    elif auth.auth_type == "pat":
        kwargs["access_token"] = auth.access_token
    elif auth.auth_type == "oauth-m2m":
        try:
            from databricks.sdk.core import Config, oauth_service_principal
        except ImportError as exc:
            raise RepositoryConfigError(
                "OAuth M2M (service principal) authentication requires 'databricks-sdk'. "
                "Install it in your deployment environment before using DATABRICKS_AUTH_TYPE=oauth-m2m."
            ) from exc

        def _credentials_provider():
            sdk_cfg = Config(
                host=f"https://{settings.host}",
                client_id=auth.client_id,
                client_secret=auth.client_secret,
                scopes=[OAUTH_M2M_SQL_SCOPE],
            )
            return oauth_service_principal(sdk_cfg)

        kwargs["credentials_provider"] = _credentials_provider
    return kwargs


def _default_connect(**kwargs: Any) -> Any:
    try:
        from databricks import sql as databricks_sql
    except ImportError as exc:
        raise RepositoryConfigError(
            "The official 'databricks-sql-connector' package is not installed. "
            "Install dependencies from requirements.txt before using DATABRICKS mode."
        ) from exc
    return databricks_sql.connect(**kwargs)


def _rows_to_dicts(cursor: Any, rows: list[Any]) -> list[dict[str, Any]]:
    description = getattr(cursor, "description", None) or ()
    col_names = [col[0] for col in description]
    result: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, Mapping):
            result.append(dict(row))
        elif hasattr(row, "asDict"):
            result.append(dict(row.asDict()))
        else:
            result.append({col_names[idx]: row[idx] for idx in range(len(col_names))})
    return result


def _row_to_document_summary(row: Mapping[str, Any]) -> DocumentSummary:
    return DocumentSummary(
        document_id=str(row["document_id"]),
        source_document_id=row.get("source_document_id"),
        source_id=str(row["source_id"]),
        title=row.get("title"),
        agency=row.get("agency"),
        category=row.get("category"),
        publication_date=row.get("publication_date"),
        publication_period=str(row.get("publication_period") or "UNKNOWN"),
        source_url=str(row["source_url"]),
        retrieved_at=str(row["retrieved_at"]),
        original_filename=str(row["original_filename"]),
        file_hash=str(row["file_hash"]),
        file_type=str(row["file_type"]),
        extraction_status=str(row["extraction_status"]),
        document_status=str(row["document_status"]),
        page_count=int(row.get("page_count") or 0),
        batch_record_count=int(row.get("batch_record_count") or 0),
        text_snippet=row.get("text_snippet"),
        snippet_truncated=bool(row.get("snippet_truncated")),
        snippet_source_page=row.get("snippet_source_page"),
        content_origin=str(row.get("content_origin") or "gold_search_projection"),
        is_synthetic=bool(row.get("is_synthetic")),
        data_freshness_at=row.get("data_freshness_at"),
    )


def _row_to_page_evidence(row: Mapping[str, Any]) -> PageEvidence:
    return PageEvidence(
        page_id=str(row["page_id"]),
        document_id=str(row["document_id"]),
        original_document_id=str(row.get("original_document_id") or row["document_id"]),
        page_number=int(row["page_number"]),
        extracted_text=str(row.get("extracted_text") or ""),
        char_count=int(row.get("char_count") or 0),
        extraction_status=str(row.get("extraction_status") or "UNKNOWN"),
        parser_version=str(row.get("parser_version") or ""),
        extracted_at=str(row.get("extracted_at") or ""),
        content_origin=str(row.get("content_origin") or "machine_extracted_text"),
        is_synthetic=bool(row.get("is_synthetic")),
    )


def _row_to_batch_item(row: Mapping[str, Any]) -> BatchSearchItem:
    return BatchSearchItem(
        batch_record_id=str(row["batch_record_id"]),
        product_name=str(row["product_name"]),
        batch_number_original=str(row["batch_number_original"]),
        batch_number_normalized=str(row["batch_number_normalized"]),
        manufacturer=str(row["manufacturer"]),
        manufacturing_date=row.get("manufacturing_date"),
        expiry_date=row.get("expiry_date"),
        failure_reason=row.get("failure_reason"),
        reporting_lab=row.get("reporting_lab"),
        alert_month=row.get("alert_month"),
        list_type=row.get("list_type"),
        document_id=str(row["document_id"]),
        original_document_id=str(row.get("original_document_id") or row["document_id"]),
        source_id=row.get("source_id"),
        source_url=row.get("source_url"),
        original_filename=row.get("original_filename"),
        document_title=row.get("document_title"),
        document_agency=row.get("document_agency"),
        page_number=int(row["page_number"]),
        continued_on_pages=row.get("continued_on_pages"),
        extraction_status=str(row.get("extraction_status") or "ACCEPTED"),
        original_extracted_row=str(row.get("original_extracted_row") or ""),
        content_origin=str(row.get("content_origin") or "gold_batch_projection"),
        is_synthetic=bool(row.get("is_synthetic")),
        data_freshness_at=row.get("data_freshness_at"),
        match_rank=int(row["match_rank"]) if row.get("match_rank") is not None else None,
    )


class DatabricksRepository:
    """Databricks SQL repository reading validated Gold views and Silver page evidence."""

    def __init__(
        self,
        settings: DatabricksConnectionSettings,
        *,
        env: Optional[Mapping[str, str]] = None,
        load_dotenv: bool = True,
        connect_fn: Optional[Callable[..., Any]] = None,
        max_read_attempts: int = DEFAULT_READ_MAX_ATTEMPTS,
        retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
        sleep_fn: Optional[Callable[[float], None]] = None,
        reuse_connection: bool = False,
    ) -> None:
        if (
            isinstance(max_read_attempts, bool)
            or not isinstance(max_read_attempts, int)
            or not (1 <= max_read_attempts <= MAX_READ_ATTEMPTS)
        ):
            raise RepositoryConfigError(
                f"'max_read_attempts' must be an integer between 1 and {MAX_READ_ATTEMPTS}."
            )
        if (
            isinstance(retry_backoff_seconds, bool)
            or not isinstance(retry_backoff_seconds, (int, float))
            or not math.isfinite(retry_backoff_seconds)
            or not (0.0 <= float(retry_backoff_seconds) <= MAX_RETRY_BACKOFF_SECONDS)
        ):
            raise RepositoryConfigError(
                f"'retry_backoff_seconds' must be a finite number in [0, {MAX_RETRY_BACKOFF_SECONDS}]."
            )
        self._settings = settings
        self._env = env
        self._load_dotenv = load_dotenv
        self._connect_fn = connect_fn or _default_connect
        self._max_read_attempts = max_read_attempts
        self._retry_backoff_seconds = float(retry_backoff_seconds)
        self._sleep_fn = sleep_fn or time.sleep
        self._reuse_connection = bool(reuse_connection)
        # Metadata lock protects only _tracked_slots and slot flags; never held across network I/O.
        self._conn_lock = threading.Lock()
        self._thread_local = threading.local()
        self._tracked_slots: dict[
            int, tuple[weakref.ref[_ThreadConnectionSlot], Any, weakref.finalize]
        ] = {}

    @property
    def settings(self) -> DatabricksConnectionSettings:
        return self._settings

    def _on_slot_finalized(self, slot_id: int, connection: Any) -> None:
        """Deterministic weakref finalizer invoked when a worker thread's slot is collected."""
        removed = False
        with self._conn_lock:
            entry = self._tracked_slots.pop(slot_id, None)
            if entry is not None:
                removed = True
        if removed:
            _safe_close_connection(connection)

    def _close_slot(self, slot: Optional[_ThreadConnectionSlot]) -> None:
        if slot is None:
            return
        if getattr(self._thread_local, "slot", None) is slot:
            self._thread_local.slot = None
        conn_to_close: Any = None
        with self._conn_lock:
            slot.in_use = False
            slot.close_requested = True
            conn_to_close = slot.connection
            slot.connection = None
            entry = self._tracked_slots.pop(id(slot), None)
            if entry is not None:
                _, _, finalizer = entry
                finalizer.detach()
        _safe_close_connection(conn_to_close)

    def _register_slot(self, slot: _ThreadConnectionSlot) -> None:
        """Register a new slot, prune dead threads, and bound idle tracked connections."""
        to_close: list[Any] = []
        slot_id = id(slot)
        with self._conn_lock:
            # 1. Prune any slots whose owning thread has already exited.
            for existing_id, (ref, conn, finalizer) in list(self._tracked_slots.items()):
                if ref() is None:
                    self._tracked_slots.pop(existing_id, None)
                    finalizer.detach()
                    to_close.append(conn)

            # 2. Enforce an upper bound on tracked idle connections (oldest idle first).
            if len(self._tracked_slots) >= MAX_TRACKED_IDLE_CONNECTIONS:
                for existing_id, (ref, conn, finalizer) in list(self._tracked_slots.items()):
                    if len(self._tracked_slots) < MAX_TRACKED_IDLE_CONNECTIONS:
                        break
                    existing_slot = ref()
                    if existing_slot is None:
                        self._tracked_slots.pop(existing_id, None)
                        finalizer.detach()
                        to_close.append(conn)
                    elif not existing_slot.in_use:
                        self._tracked_slots.pop(existing_id, None)
                        finalizer.detach()
                        existing_slot.close_requested = True
                        existing_slot.connection = None
                        to_close.append(conn)

            # 3. Register the new active slot with a weakref finalizer.
            ref = weakref.ref(slot)
            finalizer = weakref.finalize(
                slot, self._on_slot_finalized, slot_id, slot.connection
            )
            self._tracked_slots[slot_id] = (ref, slot.connection, finalizer)

        for conn in to_close:
            _safe_close_connection(conn)

    def close(self) -> None:
        """Close all idle/dead connections immediately; defer active ones until query finish."""
        self._thread_local.slot = None
        to_close: list[Any] = []
        with self._conn_lock:
            for slot_id, (ref, conn, finalizer) in list(self._tracked_slots.items()):
                slot = ref()
                if slot is not None and slot.in_use:
                    # Active query in progress: mark for deterministic cleanup on completion.
                    slot.close_requested = True
                    continue
                self._tracked_slots.pop(slot_id, None)
                finalizer.detach()
                if slot is not None:
                    slot.close_requested = True
                    slot.connection = None
                to_close.append(conn)
        for conn in to_close:
            _safe_close_connection(conn)

    @contextmanager
    def _open_cursor(self) -> Iterator[tuple[Any, tuple[Optional[str], ...]]]:
        effective = _effective_env(self._env, load_dotenv=self._load_dotenv)
        auth = _resolve_auth_material(self._settings.auth_type, effective)
        secrets = auth.secret_values()
        kwargs = _build_connect_kwargs(self._settings, auth)

        if not self._reuse_connection:
            connection = None
            cursor = None
            try:
                connection = self._connect_fn(**kwargs)
            except Exception as exc:
                raise classify_connector_error(exc, phase="connect", secret_values=secrets) from None

            try:
                cursor = connection.cursor()
                yield cursor, secrets
            except RepositoryError:
                raise
            except Exception as exc:
                raise classify_connector_error(exc, phase="query", secret_values=secrets) from None
            finally:
                if cursor is not None:
                    try:
                        cursor.close()
                    except Exception:
                        pass
                _safe_close_connection(connection)
            return

        # Each thread owns an isolated reusable connection slot tracked via weakref so
        # terminated threads' connections are finalized and never block concurrent requests.
        slot: Optional[_ThreadConnectionSlot] = getattr(self._thread_local, "slot", None)
        connection: Any = None
        if slot is not None:
            with self._conn_lock:
                if slot.connection is None or slot.close_requested:
                    self._thread_local.slot = None
                    slot = None
                else:
                    slot.in_use = True
                    connection = slot.connection

        if slot is None:
            try:
                connection = self._connect_fn(**kwargs)
            except Exception as exc:
                self._thread_local.slot = None
                raise classify_connector_error(
                    exc, phase="connect", secret_values=secrets
                ) from None
            slot = _ThreadConnectionSlot(connection, in_use=True)
            self._thread_local.slot = slot
            self._register_slot(slot)

        cursor = None
        errored = False
        try:
            cursor = connection.cursor()
            yield cursor, secrets
        except RepositoryError:
            errored = True
            self._close_slot(slot)
            raise
        except Exception as exc:
            errored = True
            self._close_slot(slot)
            raise classify_connector_error(exc, phase="query", secret_values=secrets) from None
        finally:
            if cursor is not None:
                try:
                    cursor.close()
                except Exception:
                    pass
            if not errored:
                deferred_conn: Any = None
                with self._conn_lock:
                    slot.in_use = False
                    if slot.close_requested:
                        if getattr(self._thread_local, "slot", None) is slot:
                            self._thread_local.slot = None
                        deferred_conn = slot.connection
                        slot.connection = None
                        entry = self._tracked_slots.pop(id(slot), None)
                        if entry is not None:
                            _, _, finalizer = entry
                            finalizer.detach()
                _safe_close_connection(deferred_conn)

    def _fetch_all_once(
        self,
        query: str,
        parameters: Optional[Mapping[str, Any]] = None,
        *,
        max_rows: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        with self._open_cursor() as (cursor, secrets):
            try:
                if parameters:
                    cursor.execute(query, dict(parameters))
                else:
                    cursor.execute(query)
                if max_rows is not None:
                    rows = cursor.fetchmany(max_rows)
                else:
                    rows = cursor.fetchall()
                return _rows_to_dicts(cursor, rows)
            except RepositoryError:
                raise
            except Exception as exc:
                raise classify_connector_error(
                    exc, phase="query", secret_values=secrets
                ) from None

    def _fetch_all(
        self,
        query: str,
        parameters: Optional[Mapping[str, Any]] = None,
        *,
        max_rows: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """Execute an idempotent read query with bounded exponential-backoff retry."""
        for attempt in range(1, self._max_read_attempts + 1):
            try:
                return self._fetch_all_once(query, parameters, max_rows=max_rows)
            except _TRANSIENT_READ_ERRORS:
                if attempt >= self._max_read_attempts:
                    raise
                delay = min(
                    MAX_RETRY_BACKOFF_SECONDS,
                    self._retry_backoff_seconds * (2 ** (attempt - 1)),
                )
                if delay > 0:
                    self._sleep_fn(delay)
        return []  # pragma: no cover

    def list_documents(
        self,
        *,
        pagination: Optional[PaginationParams] = None,
        source_id: Optional[str] = None,
        agency: Optional[str] = None,
        category: Optional[str] = None,
    ) -> PaginatedResult[DocumentSummary]:
        page = pagination or PaginationParams()
        view = self._settings.qualified_gold_view("document_search")

        clauses: list[str] = []
        params: dict[str, Any] = {
            "limit_plus_one": page.limit + 1,
            "offset": page.offset,
        }
        if source_id and source_id.strip():
            clauses.append("source_id = :source_id")
            params["source_id"] = source_id.strip()
        if agency and agency.strip():
            clauses.append("agency = :agency")
            params["agency"] = agency.strip()
        if category and category.strip():
            clauses.append("category = :category")
            params["category"] = category.strip()

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = (
            f"SELECT * FROM {view} "
            f"{where_sql} "
            "ORDER BY document_id "
            "LIMIT :limit_plus_one OFFSET :offset"
        )
        rows = self._fetch_all(query, params, max_rows=page.limit + 1)
        has_more = len(rows) > page.limit
        items = tuple(_row_to_document_summary(r) for r in rows[: page.limit])
        return PaginatedResult(
            items=items,
            limit=page.limit,
            offset=page.offset,
            has_more=has_more,
        )

    def get_document_detail(self, document_id: str) -> Optional[DocumentDetail]:
        doc_id = _require_non_empty_param(document_id, "document_id")
        view = self._settings.qualified_gold_view("document_search")
        query = f"SELECT * FROM {view} WHERE document_id = :document_id LIMIT 1"
        rows = self._fetch_all(query, {"document_id": doc_id}, max_rows=1)
        if not rows:
            return None
        return DocumentDetail(summary=_row_to_document_summary(rows[0]))

    def get_batch_record(self, batch_record_id: str) -> Optional[BatchSearchItem]:
        """Fetch a single medicine batch record by its unique `batch_record_id`."""
        record_id = _require_non_empty_param(batch_record_id, "batch_record_id")
        view = self._settings.qualified_gold_view("batch_search")
        query = f"SELECT * FROM {view} WHERE batch_record_id = :batch_record_id LIMIT 1"
        rows = self._fetch_all(query, {"batch_record_id": record_id}, max_rows=1)
        if not rows:
            return None
        return _row_to_batch_item(rows[0])

    def get_page_evidence(
        self,
        document_id: str,
        *,
        page_number: Optional[int] = None,
        pagination: Optional[PaginationParams] = None,
    ) -> PaginatedResult[PageEvidence]:
        doc_id = _require_non_empty_param(document_id, "document_id")
        if page_number is not None and (
            isinstance(page_number, bool)
            or not isinstance(page_number, int)
            or page_number < 1
        ):
            raise RepositoryConfigError("'page_number' must be an integer >= 1.")
        page = pagination or PaginationParams()
        table = self._settings.qualified_silver_table("silver_pages")

        clauses = ["document_id = :document_id"]
        params: dict[str, Any] = {
            "document_id": doc_id,
            "limit_plus_one": page.limit + 1,
            "offset": page.offset,
        }
        if page_number is not None:
            clauses.append("page_number = :page_number")
            params["page_number"] = page_number

        query = (
            f"SELECT * FROM {table} "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY page_number, page_id "
            "LIMIT :limit_plus_one OFFSET :offset"
        )
        rows = self._fetch_all(query, params, max_rows=page.limit + 1)
        has_more = len(rows) > page.limit
        items = tuple(_row_to_page_evidence(r) for r in rows[: page.limit])
        return PaginatedResult(
            items=items,
            limit=page.limit,
            offset=page.offset,
            has_more=has_more,
        )

    def search_batches(
        self,
        batch_query: str,
        *,
        pagination: Optional[PaginationParams] = None,
        manufacturer: Optional[str] = None,
        product_name: Optional[str] = None,
    ) -> PaginatedResult[BatchSearchItem]:
        page = pagination or PaginationParams()
        norm_query = normalize_batch_number(batch_query)
        if norm_query is None:
            return PaginatedResult(
                items=(),
                limit=page.limit,
                offset=page.offset,
                has_more=False,
                total_count=0,
            )

        view = self._settings.qualified_gold_view("batch_search")
        clauses = [
            "(batch_number_normalized = :norm_query "
            "OR CONTAINS(batch_number_normalized, :norm_query))"
        ]
        params: dict[str, Any] = {
            "norm_query": norm_query,
            "limit_plus_one": page.limit + 1,
            "offset": page.offset,
        }
        if manufacturer and manufacturer.strip():
            clauses.append("CONTAINS(LOWER(manufacturer), LOWER(:manufacturer))")
            params["manufacturer"] = manufacturer.strip()
        if product_name and product_name.strip():
            clauses.append("CONTAINS(LOWER(product_name), LOWER(:product_name))")
            params["product_name"] = product_name.strip()

        query = (
            "SELECT *, "
            "CASE WHEN batch_number_normalized = :norm_query THEN 0 ELSE 1 END AS match_rank "
            f"FROM {view} "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY match_rank, LOWER(manufacturer), LOWER(product_name), "
            "document_id, page_number, batch_record_id "
            "LIMIT :limit_plus_one OFFSET :offset"
        )
        rows = self._fetch_all(query, params, max_rows=page.limit + 1)
        has_more = len(rows) > page.limit
        items = tuple(_row_to_batch_item(r) for r in rows[: page.limit])
        return PaginatedResult(
            items=items,
            limit=page.limit,
            offset=page.offset,
            has_more=has_more,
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
        """Search Gold `document_search` using identical parameterized WHERE for count & rows."""
        page = pagination or PaginationParams()
        view = self._settings.qualified_gold_view("document_search")

        sort_map = {
            "document_id": "document_id ASC",
            "publication_date_desc": "COALESCE(publication_date, '') DESC, document_id ASC",
            "publication_date_asc": "CASE WHEN publication_date IS NULL THEN 1 ELSE 0 END ASC, publication_date ASC, document_id ASC",
            "title_asc": "LOWER(COALESCE(title, '')) ASC, document_id ASC",
        }
        order_sql = sort_map.get(sort_by)
        if order_sql is None:
            raise RepositoryConfigError(
                f"Unsupported document sort_by '{sort_by}'. "
                f"Allowed values: {', '.join(sorted(sort_map))}."
            )

        clauses: list[str] = []
        filter_params: dict[str, Any] = {}

        if query is not None and query.strip():
            filter_params["doc_query"] = query.strip()
            clauses.append(
                "("
                "CONTAINS(LOWER(COALESCE(title, '')), LOWER(:doc_query)) "
                "OR CONTAINS(LOWER(COALESCE(agency, '')), LOWER(:doc_query)) "
                "OR CONTAINS(LOWER(COALESCE(category, '')), LOWER(:doc_query)) "
                "OR CONTAINS(LOWER(document_id), LOWER(:doc_query)) "
                "OR CONTAINS(LOWER(COALESCE(source_document_id, '')), LOWER(:doc_query)) "
                "OR CONTAINS(LOWER(COALESCE(text_snippet, '')), LOWER(:doc_query))"
                ")"
            )
        if agency is not None and agency.strip():
            clauses.append("LOWER(COALESCE(agency, '')) = LOWER(:agency)")
            filter_params["agency"] = agency.strip()
        if category is not None and category.strip():
            clauses.append("LOWER(COALESCE(category, '')) = LOWER(:category)")
            filter_params["category"] = category.strip()
        if source_id is not None and source_id.strip():
            clauses.append("source_id = :source_id")
            filter_params["source_id"] = source_id.strip()
        if extraction_status is not None and extraction_status.strip():
            clauses.append("UPPER(extraction_status) = UPPER(:extraction_status)")
            filter_params["extraction_status"] = extraction_status.strip()
        if document_status is not None and document_status.strip():
            clauses.append("UPPER(document_status) = UPPER(:document_status)")
            filter_params["document_status"] = document_status.strip()
        if published_from is not None and published_from.strip():
            clauses.append("publication_date >= :published_from")
            filter_params["published_from"] = published_from.strip()
        if published_to is not None and published_to.strip():
            clauses.append("publication_date <= :published_to")
            filter_params["published_to"] = published_to.strip()

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        count_sql = f"SELECT COUNT(*) AS total_count FROM {view} {where_sql}"
        count_rows = self._fetch_all(count_sql, filter_params, max_rows=1)
        total_count = int(count_rows[0]["total_count"] or 0) if count_rows else 0

        data_params = dict(filter_params)
        data_params["limit_plus_one"] = page.limit + 1
        data_params["offset"] = page.offset
        data_sql = (
            f"SELECT * FROM {view} {where_sql} "
            f"ORDER BY {order_sql} "
            "LIMIT :limit_plus_one OFFSET :offset"
        )
        rows = self._fetch_all(data_sql, data_params, max_rows=page.limit + 1)
        has_more = len(rows) > page.limit
        items = tuple(_row_to_document_summary(r) for r in rows[: page.limit])
        return PaginatedResult(
            items=items,
            limit=page.limit,
            offset=page.offset,
            has_more=has_more,
            total_count=total_count,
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
        """Search Gold `batch_search` with exact-before-partial priority & matching count."""
        page = pagination or PaginationParams()
        view = self._settings.qualified_gold_view("batch_search")

        sort_map = {
            "relevance": (
                "match_rank ASC, LOWER(manufacturer) ASC, LOWER(product_name) ASC, "
                "document_id ASC, page_number ASC, batch_record_id ASC"
            ),
            "manufacturer_asc": (
                "LOWER(manufacturer) ASC, LOWER(product_name) ASC, "
                "document_id ASC, page_number ASC, batch_record_id ASC"
            ),
            "product_asc": (
                "LOWER(product_name) ASC, LOWER(manufacturer) ASC, "
                "document_id ASC, page_number ASC, batch_record_id ASC"
            ),
            "page_asc": (
                "document_id ASC, page_number ASC, LOWER(manufacturer) ASC, "
                "LOWER(product_name) ASC, batch_record_id ASC"
            ),
        }
        order_sql = sort_map.get(sort_by)
        if order_sql is None:
            raise RepositoryConfigError(
                f"Unsupported batch sort_by '{sort_by}'. "
                f"Allowed values: {', '.join(sorted(sort_map))}."
            )

        clauses: list[str] = []
        filter_params: dict[str, Any] = {}
        rank_expr = "0 AS match_rank"

        if batch_query is not None and batch_query.strip():
            norm_query = normalize_batch_number(batch_query)
            if norm_query is None:
                return PaginatedResult(
                    items=(),
                    limit=page.limit,
                    offset=page.offset,
                    has_more=False,
                    total_count=0,
                )
            filter_params["norm_query"] = norm_query
            clauses.append(
                "(batch_number_normalized = :norm_query "
                "OR CONTAINS(batch_number_normalized, :norm_query))"
            )
            rank_expr = (
                "CASE WHEN batch_number_normalized = :norm_query THEN 0 ELSE 1 END AS match_rank"
            )

        if product_name is not None and product_name.strip():
            clauses.append("CONTAINS(LOWER(product_name), LOWER(:product_name))")
            filter_params["product_name"] = product_name.strip()
        if manufacturer is not None and manufacturer.strip():
            clauses.append("CONTAINS(LOWER(manufacturer), LOWER(:manufacturer))")
            filter_params["manufacturer"] = manufacturer.strip()
        if reporting_lab is not None and reporting_lab.strip():
            clauses.append("CONTAINS(LOWER(COALESCE(reporting_lab, '')), LOWER(:reporting_lab))")
            filter_params["reporting_lab"] = reporting_lab.strip()
        if alert_month is not None and alert_month.strip():
            clauses.append("alert_month = :alert_month")
            filter_params["alert_month"] = alert_month.strip()
        if list_type is not None and list_type.strip():
            clauses.append("UPPER(COALESCE(list_type, '')) = UPPER(:list_type)")
            filter_params["list_type"] = list_type.strip()
        if document_id is not None and document_id.strip():
            clauses.append("(document_id = :document_id OR original_document_id = :document_id)")
            filter_params["document_id"] = document_id.strip()

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        count_sql = f"SELECT COUNT(*) AS total_count FROM {view} {where_sql}"
        count_rows = self._fetch_all(count_sql, filter_params, max_rows=1)
        total_count = int(count_rows[0]["total_count"] or 0) if count_rows else 0

        data_params = dict(filter_params)
        data_params["limit_plus_one"] = page.limit + 1
        data_params["offset"] = page.offset
        data_sql = (
            f"SELECT *, {rank_expr} FROM {view} {where_sql} "
            f"ORDER BY {order_sql} "
            "LIMIT :limit_plus_one OFFSET :offset"
        )
        rows = self._fetch_all(data_sql, data_params, max_rows=page.limit + 1)
        has_more = len(rows) > page.limit
        items = tuple(_row_to_batch_item(r) for r in rows[: page.limit])
        return PaginatedResult(
            items=items,
            limit=page.limit,
            offset=page.offset,
            has_more=has_more,
            total_count=total_count,
        )

    def get_analytics(self) -> AnalyticsSnapshot:
        agency_view = self._settings.qualified_gold_view("agency_summary")
        category_view = self._settings.qualified_gold_view("category_summary")
        source_view = self._settings.qualified_gold_view("source_summary")
        params = {"max_rows": MAX_ANALYTICS_ROWS}

        agency_rows = self._fetch_all(
            f"SELECT * FROM {agency_view} "
            "ORDER BY time_period DESC, agency, is_synthetic LIMIT :max_rows",
            params,
            max_rows=MAX_ANALYTICS_ROWS,
        )
        category_rows = self._fetch_all(
            f"SELECT * FROM {category_view} "
            "ORDER BY time_period DESC, category, is_synthetic LIMIT :max_rows",
            params,
            max_rows=MAX_ANALYTICS_ROWS,
        )
        source_rows = self._fetch_all(
            f"SELECT * FROM {source_view} "
            "ORDER BY source_id, is_synthetic LIMIT :max_rows",
            params,
            max_rows=MAX_ANALYTICS_ROWS,
        )

        return AnalyticsSnapshot(
            agency_summary=tuple(
                AgencySummaryRow(
                    agency=str(r["agency"]),
                    time_period=str(r["time_period"]),
                    is_synthetic=bool(r["is_synthetic"]),
                    document_count=int(r["document_count"]),
                    page_count=int(r["page_count"]),
                    batch_record_count=int(r["batch_record_count"]),
                    missing_date_count=int(r["missing_date_count"]),
                    content_origin=str(r.get("content_origin") or "aggregated_analytics"),
                    data_freshness_at=r.get("data_freshness_at"),
                )
                for r in agency_rows
            ),
            category_summary=tuple(
                CategorySummaryRow(
                    category=str(r["category"]),
                    time_period=str(r["time_period"]),
                    is_synthetic=bool(r["is_synthetic"]),
                    document_count=int(r["document_count"]),
                    page_count=int(r["page_count"]),
                    batch_record_count=int(r["batch_record_count"]),
                    missing_date_count=int(r["missing_date_count"]),
                    content_origin=str(r.get("content_origin") or "aggregated_analytics"),
                    data_freshness_at=r.get("data_freshness_at"),
                )
                for r in category_rows
            ),
            source_summary=tuple(
                SourceSummaryRow(
                    source_id=str(r["source_id"]),
                    is_synthetic=bool(r["is_synthetic"]),
                    document_count=int(r["document_count"]),
                    page_count=int(r["page_count"]),
                    batch_record_count=int(r["batch_record_count"]),
                    missing_date_count=int(r["missing_date_count"]),
                    extraction_failure_count=int(r["extraction_failure_count"]),
                    latest_retrieved_at=r.get("latest_retrieved_at"),
                    latest_publication_date=r.get("latest_publication_date"),
                    source_verification_status=r.get("source_verification_status"),
                    content_origin=str(r.get("content_origin") or "aggregated_analytics"),
                    data_freshness_at=r.get("data_freshness_at"),
                )
                for r in source_rows
            ),
        )

    def get_pipeline_status(self) -> PipelineStatusRecord:
        view = self._settings.qualified_gold_view("pipeline_health")
        rows = self._fetch_all(f"SELECT * FROM {view} LIMIT 1", max_rows=1)
        if not rows:
            return PipelineStatusRecord(
                bronze_latest_run_id=None,
                bronze_latest_ingested_at=None,
                bronze_latest_status="UNKNOWN",
                bronze_discovered=None,
                bronze_accepted=None,
                bronze_duplicates=None,
                bronze_rejected=None,
                silver_latest_run_id=None,
                silver_latest_processed_at=None,
                silver_latest_status="UNKNOWN",
                silver_total=None,
                silver_valid=None,
                silver_invalid=None,
                silver_duplicates=None,
                silver_missing_source_url=None,
                silver_missing_date=None,
                silver_missing_date_valid_docs=None,
                silver_extraction_failures=None,
                silver_document_extraction_failures=None,
                silver_page_extraction_failures=None,
                silver_batch_extraction_failures=None,
                silver_quarantine_count=0,
                silver_latest_run_quarantine_count=None,
                silver_submitted_documents=None,
                silver_inserted_documents=None,
                silver_submitted_batches=None,
                silver_inserted_batches=None,
                data_freshness_at=None,
            )
        r = rows[0]
        return PipelineStatusRecord(
            bronze_latest_run_id=r.get("bronze_latest_run_id"),
            bronze_latest_ingested_at=r.get("bronze_latest_ingested_at"),
            bronze_latest_status=str(r.get("bronze_latest_status") or "UNKNOWN"),
            bronze_discovered=r.get("bronze_discovered"),
            bronze_accepted=r.get("bronze_accepted"),
            bronze_duplicates=r.get("bronze_duplicates"),
            bronze_rejected=r.get("bronze_rejected"),
            silver_latest_run_id=r.get("silver_latest_run_id"),
            silver_latest_processed_at=r.get("silver_latest_processed_at"),
            silver_latest_status=str(r.get("silver_latest_status") or "UNKNOWN"),
            silver_total=r.get("silver_total"),
            silver_valid=r.get("silver_valid"),
            silver_invalid=r.get("silver_invalid"),
            silver_duplicates=r.get("silver_duplicates"),
            silver_missing_source_url=r.get("silver_missing_source_url"),
            silver_missing_date=r.get("silver_missing_date"),
            silver_missing_date_valid_docs=r.get("silver_missing_date_valid_docs"),
            silver_extraction_failures=r.get("silver_extraction_failures"),
            silver_document_extraction_failures=r.get("silver_document_extraction_failures"),
            silver_page_extraction_failures=r.get("silver_page_extraction_failures"),
            silver_batch_extraction_failures=r.get("silver_batch_extraction_failures"),
            silver_quarantine_count=int(r.get("silver_quarantine_count") or 0),
            silver_latest_run_quarantine_count=r.get("silver_latest_run_quarantine_count"),
            silver_submitted_documents=r.get("silver_submitted_documents"),
            silver_inserted_documents=r.get("silver_inserted_documents"),
            silver_submitted_batches=r.get("silver_submitted_batches"),
            silver_inserted_batches=r.get("silver_inserted_batches"),
            data_freshness_at=r.get("data_freshness_at"),
        )

    def get_extraction_status_distributions(
        self,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return server-aggregated extraction-status counts for documents & batches."""
        doc_view = self._settings.qualified_gold_view("document_search")
        batch_view = self._settings.qualified_gold_view("batch_search")
        params = {"max_rows": MAX_ANALYTICS_ROWS}

        doc_rows = self._fetch_all(
            f"SELECT COALESCE(extraction_status, 'UNKNOWN') AS status, is_synthetic, "
            f"COUNT(*) AS record_count FROM {doc_view} "
            "GROUP BY COALESCE(extraction_status, 'UNKNOWN'), is_synthetic "
            "ORDER BY status, is_synthetic LIMIT :max_rows",
            params,
            max_rows=MAX_ANALYTICS_ROWS,
        )
        batch_rows = self._fetch_all(
            f"SELECT COALESCE(extraction_status, 'UNKNOWN') AS status, is_synthetic, "
            f"COUNT(*) AS record_count FROM {batch_view} "
            "GROUP BY COALESCE(extraction_status, 'UNKNOWN'), is_synthetic "
            "ORDER BY status, is_synthetic LIMIT :max_rows",
            params,
            max_rows=MAX_ANALYTICS_ROWS,
        )
        return doc_rows, batch_rows

    def check_warehouse_connectivity(self) -> bool:
        """Execute a bounded read-only `SELECT 1` probe (raises RepositoryError on failure)."""
        rows = self._fetch_all("SELECT 1 AS ok", max_rows=1)
        return bool(rows and rows[0].get("ok") == 1)

    def check_gold_table_availability(self, view_name: str) -> str:
        """Check whether an allowlisted Gold view exists and has rows.

        Returns `'POPULATED'`, `'EMPTY'`, or `'MISSING'`. Raises other
        `RepositoryError` instances so callers can report `'ERROR'` honestly.
        """
        from backend.repositories.exceptions import TableNotFoundError

        allowed = {
            "document_search",
            "batch_search",
            "agency_summary",
            "category_summary",
            "pipeline_health",
            "source_summary",
        }
        if view_name not in allowed:
            raise RepositoryConfigError(f"Unsupported Gold view name '{view_name}'.")
        view = self._settings.qualified_gold_view(view_name)
        try:
            rows = self._fetch_all(f"SELECT 1 AS present FROM {view} LIMIT 1", max_rows=1)
        except TableNotFoundError:
            return "MISSING"
        return "POPULATED" if rows else "EMPTY"


@dataclass(frozen=True)
class DiagnosticResult:
    """Safe, credential-free connectivity diagnostic result."""

    connectivity_status: str  # "VERIFIED" or "NOT VERIFIED"
    auth_type: str
    catalog_configured: bool
    schemas_configured: bool
    detail: str


def run_connectivity_diagnostic(
    *,
    env: Optional[Mapping[str, str]] = None,
    load_dotenv: bool = True,
    connect_fn: Optional[Callable[..., Any]] = None,
) -> DiagnosticResult:
    """Execute a safe read-only `SELECT 1` diagnostic query without exposing secrets.

    Marks connectivity `VERIFIED` ONLY when a real query succeeds and returns `1`.
    Never silently falls back to DEMO mode.
    """
    source_env = _effective_env(env, load_dotenv=load_dotenv)
    try:
        app_cfg = load_config(source_env, load_dotenv=False, validate=False)
    except ValueError as exc:
        return DiagnosticResult(
            connectivity_status="NOT VERIFIED",
            auth_type="unknown",
            catalog_configured=False,
            schemas_configured=False,
            detail=f"Configuration invalid: {exc}",
        )

    if app_cfg.mode is not AppMode.DATABRICKS:
        return DiagnosticResult(
            connectivity_status="NOT VERIFIED",
            auth_type="none",
            catalog_configured=bool(app_cfg.databricks_catalog),
            schemas_configured=bool(
                app_cfg.databricks_schema_silver and app_cfg.databricks_schema_gold
            ),
            detail=(
                "BATCHTRACE_MODE is DEMO. Connectivity diagnostic only runs in "
                "DATABRICKS mode and never fakes a connection."
            ),
        )

    try:
        settings = settings_from_env(source_env, load_dotenv=False)
    except RepositoryConfigError as exc:
        return DiagnosticResult(
            connectivity_status="NOT VERIFIED",
            auth_type=_read_stripped(source_env, "DATABRICKS_AUTH_TYPE") or DEFAULT_AUTH_TYPE,
            catalog_configured=bool(app_cfg.databricks_catalog),
            schemas_configured=bool(
                app_cfg.databricks_schema_silver and app_cfg.databricks_schema_gold
            ),
            detail=str(exc),
        )

    repo = DatabricksRepository(
        settings,
        env=source_env,
        load_dotenv=False,
        connect_fn=connect_fn,
    )
    try:
        rows = repo._fetch_all("SELECT 1 AS ok", max_rows=1)
    except RepositoryError as exc:
        return DiagnosticResult(
            connectivity_status="NOT VERIFIED",
            auth_type=settings.auth_type,
            catalog_configured=True,
            schemas_configured=True,
            detail=str(exc),
        )

    if not rows or rows[0].get("ok") != 1:
        return DiagnosticResult(
            connectivity_status="NOT VERIFIED",
            auth_type=settings.auth_type,
            catalog_configured=True,
            schemas_configured=True,
            detail="Diagnostic query did not return expected result.",
        )

    return DiagnosticResult(
        connectivity_status="VERIFIED",
        auth_type=settings.auth_type,
        catalog_configured=True,
        schemas_configured=True,
        detail="Read-only diagnostic query (SELECT 1) succeeded.",
    )


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint printing safe diagnostic metadata without credentials."""
    parser = argparse.ArgumentParser(
        prog="python -m backend.repositories.databricks",
        description="Run a safe, read-only Databricks SQL connectivity diagnostic.",
    )
    parser.add_argument(
        "--no-dotenv",
        action="store_true",
        help="Ignore local .env files and inspect process environment variables only.",
    )
    args = parser.parse_args(argv)

    result = run_connectivity_diagnostic(load_dotenv=not args.no_dotenv)
    print(f"Databricks Connectivity: {result.connectivity_status}")
    print(f"Auth Type: {result.auth_type}")
    print(f"Catalog Configured: {result.catalog_configured}")
    print(f"Schemas Configured: {result.schemas_configured}")
    print(f"Detail: {result.detail}")
    return 0 if result.connectivity_status == "VERIFIED" else 1


__all__ = [
    "DEFAULT_AUTH_TYPE",
    "DEFAULT_CONNECT_TIMEOUT_SECONDS",
    "DEFAULT_QUERY_TIMEOUT_SECONDS",
    "DatabricksConnectionSettings",
    "DatabricksRepository",
    "DiagnosticResult",
    "MAX_ANALYTICS_ROWS",
    "MAX_TIMEOUT_SECONDS",
    "SUPPORTED_AUTH_TYPES",
    "run_connectivity_diagnostic",
    "settings_from_env",
]


if __name__ == "__main__":
    raise SystemExit(main())
