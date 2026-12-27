"""Safe, credential-free application exceptions for BatchTrace repositories.

Never includes tokens, client secrets, authorization headers, or raw connector
tracebacks in exception messages.
"""

from __future__ import annotations

from typing import Iterable, Optional


class RepositoryError(RuntimeError):
    """Base exception for safe repository and Databricks connector failures."""


class RepositoryConfigError(RepositoryError):
    """Raised when Databricks connection, auth, identifier, or pagination config is invalid."""


class WarehouseUnavailableError(RepositoryError):
    """Raised when the Databricks SQL Warehouse cannot be reached or is unavailable."""


class PermissionDeniedError(RepositoryError):
    """Raised when authentication or catalog/schema/table authorization fails."""


class ConnectionTimeoutError(RepositoryError):
    """Raised when opening a Databricks SQL connection exceeds the configured timeout."""


class QueryTimeoutError(RepositoryError):
    """Raised when executing a Databricks SQL query exceeds the configured timeout."""


class MalformedQueryError(RepositoryError):
    """Raised when a SQL query or bound parameter is rejected as malformed."""


class TableNotFoundError(RepositoryError):
    """Raised when a required Gold view or Silver table does not exist."""


def _scrub_secrets(message: str, secret_values: Iterable[Optional[str]]) -> str:
    """Remove any known secret values from text before constructing safe errors."""
    cleaned = message
    for secret in secret_values:
        if isinstance(secret, str) and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


def classify_connector_error(
    exc: BaseException,
    *,
    phase: str = "query",
    secret_values: Iterable[Optional[str]] = (),
) -> RepositoryError:
    """Map an arbitrary connector exception into a safe, actionable RepositoryError.

    Never echoes raw connector tracebacks, tokens, passwords, or auth headers.
    """
    if isinstance(exc, RepositoryError):
        return exc

    cls_names = " ".join(c.__name__.lower() for c in type(exc).__mro__)
    raw_msg = _scrub_secrets(str(exc), secret_values).lower()

    if "timeout" in cls_names or "timed out" in raw_msg or "timeout" in raw_msg:
        if phase == "connect":
            return ConnectionTimeoutError(
                "Connection to the Databricks SQL Warehouse timed out. "
                "Verify the warehouse is running or allow time for cold start."
            )
        return QueryTimeoutError(
            "The Databricks SQL query timed out before completing. "
            "Try narrowing filters or reducing page size."
        )

    if any(
        token in raw_msg
        for token in (
            "permission denied",
            "insufficient privilege",
            "unauthorized",
            "forbidden",
            "invalid access token",
            "401",
            "403",
            "user does not have",
            "not authorized",
            "authentication",
        )
    ):
        return PermissionDeniedError(
            "Databricks authentication or authorization failed. "
            "Verify your OAuth session / credentials and SELECT grants on the configured "
            "catalog, Gold schema, and Silver page table."
        )

    if any(
        token in raw_msg
        for token in (
            "table_or_view_not_found",
            "table or view not found",
            "cannot be found",
            "schema_not_found",
            "catalog_not_found",
            "does not exist",
        )
    ):
        return TableNotFoundError(
            "A required Databricks catalog, schema, table, or Gold view was not found. "
            "Verify DATABRICKS_CATALOG, DATABRICKS_SCHEMA_GOLD, and DATABRICKS_SCHEMA_SILVER, "
            "and confirm the Silver and Gold SQL assets have been deployed."
        )

    if any(
        token in raw_msg
        for token in (
            "syntax_error",
            "parse_syntax_error",
            "unresolved_column",
            "analysisexception",
            "invalid parameter",
            "bad request",
            "malformed",
        )
    ):
        return MalformedQueryError(
            "Databricks rejected the SQL query or its bound parameters as malformed. "
            "Verify view schemas and query parameter names."
        )

    if any(
        token in raw_msg
        for token in (
            "warehouse",
            "cluster",
            "503",
            "502",
            "service unavailable",
            "temporarily unavailable",
            "connection refused",
            "name or service not known",
            "failed to establish a new connection",
            "max retries exceeded",
        )
    ):
        return WarehouseUnavailableError(
            "The Databricks SQL Warehouse is currently unavailable or unreachable. "
            "Confirm DATABRICKS_HOST, DATABRICKS_HTTP_PATH, and warehouse running state."
        )

    if phase == "connect":
        return WarehouseUnavailableError(
            "Could not establish a connection to the Databricks SQL Warehouse. "
            "Verify network access, host/HTTP path, and authentication configuration."
        )
    return RepositoryError(
        "Databricks repository query failed. Check workspace logs and configuration."
    )


__all__ = [
    "ConnectionTimeoutError",
    "MalformedQueryError",
    "PermissionDeniedError",
    "QueryTimeoutError",
    "RepositoryConfigError",
    "RepositoryError",
    "TableNotFoundError",
    "WarehouseUnavailableError",
    "classify_connector_error",
]
