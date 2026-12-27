"""Core application configuration for BatchTrace India (Milestone 1)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import os
from typing import Mapping, Optional

APP_NAME = "BatchTrace India"
APP_TAGLINE = "Public Regulatory Medicine-Document Discovery & Evidence Platform"

SCOPE_DISCLAIMER = (
    "BatchTrace India is a public regulatory document discovery and evidence platform only. "
    "It does not provide medical advice, authenticate products, or decide whether a medicine, "
    "product, or batch is safe, unsafe, or approved. Search results reflect only the sources "
    "and documents currently indexed; absence from this dataset must never be treated as proof "
    "of safety, approval, or non-existence."
)

REQUIRED_DATABRICKS_VARS: tuple[str, ...] = (
    "DATABRICKS_HOST",
    "DATABRICKS_HTTP_PATH",
)


class AppMode(str, Enum):
    """Explicit runtime data mode."""

    DEMO = "DEMO"
    DATABRICKS = "DATABRICKS"


def _read_optional(env: Mapping[str, str], key: str) -> Optional[str]:
    """Return a stripped environment variable value, or None if unset/blank."""
    value = env.get(key)
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


@dataclass(frozen=True)
class AppConfig:
    """Immutable runtime configuration loaded from environment variables.

    Tokens and secret credentials are intentionally excluded from this dataclass
    so they are never exposed in logs, repr output, or UI state.
    """

    app_name: str
    mode: AppMode
    databricks_host: Optional[str] = None
    databricks_http_path: Optional[str] = None
    databricks_catalog: Optional[str] = None
    databricks_schema_bronze: Optional[str] = None
    databricks_schema_silver: Optional[str] = None
    databricks_schema_gold: Optional[str] = None

    def missing_databricks_settings(self) -> list[str]:
        """Return names of required Databricks connection settings that are missing."""
        missing: list[str] = []
        if not self.databricks_host:
            missing.append("DATABRICKS_HOST")
        if not self.databricks_http_path:
            missing.append("DATABRICKS_HTTP_PATH")
        return missing


def load_config(env: Optional[Mapping[str, str]] = None) -> AppConfig:
    """Load application configuration from the given environment mapping.

    Defaults to DEMO mode when BATCHTRACE_MODE is unset. Never invents
    Databricks hostnames, warehouse paths, catalog names, or credentials.

    Raises:
        ValueError: If BATCHTRACE_MODE is not 'DEMO' or 'DATABRICKS'.
    """
    source_env = os.environ if env is None else env
    raw_mode = _read_optional(source_env, "BATCHTRACE_MODE") or AppMode.DEMO.value
    normalized_mode = raw_mode.upper()

    try:
        mode = AppMode(normalized_mode)
    except ValueError as exc:
        allowed = ", ".join(m.value for m in AppMode)
        raise ValueError(
            f"Invalid BATCHTRACE_MODE value '{raw_mode}'. Allowed values: {allowed}."
        ) from exc

    return AppConfig(
        app_name=APP_NAME,
        mode=mode,
        databricks_host=_read_optional(source_env, "DATABRICKS_HOST"),
        databricks_http_path=_read_optional(source_env, "DATABRICKS_HTTP_PATH"),
        databricks_catalog=_read_optional(source_env, "DATABRICKS_CATALOG"),
        databricks_schema_bronze=_read_optional(source_env, "DATABRICKS_SCHEMA_BRONZE"),
        databricks_schema_silver=_read_optional(source_env, "DATABRICKS_SCHEMA_SILVER"),
        databricks_schema_gold=_read_optional(source_env, "DATABRICKS_SCHEMA_GOLD"),
    )
