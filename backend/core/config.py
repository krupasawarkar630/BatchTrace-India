"""Core application configuration and validation for BatchTrace India."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import argparse
import os
from pathlib import Path
import re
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

OPTIONAL_DATABRICKS_VARS: tuple[str, ...] = (
    "DATABRICKS_CATALOG",
    "DATABRICKS_SCHEMA_BRONZE",
    "DATABRICKS_SCHEMA_SILVER",
    "DATABRICKS_SCHEMA_GOLD",
)

DEFAULT_DOTENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"


class ConfigurationError(ValueError):
    """Raised when runtime configuration is invalid or incomplete."""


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


_WAREHOUSE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _looks_like_placeholder(value: str) -> bool:
    """Detect obvious template placeholders such as '<your-host>'."""
    return value.startswith("<") and value.endswith(">")


def _resolve_http_path(env: Mapping[str, str]) -> Optional[str]:
    """Return DATABRICKS_HTTP_PATH or derive it safely from DATABRICKS_WAREHOUSE_ID."""
    explicit = _read_optional(env, "DATABRICKS_HTTP_PATH")
    if explicit is not None:
        return explicit
    warehouse_id = _read_optional(env, "DATABRICKS_WAREHOUSE_ID")
    if warehouse_id is None:
        return None
    if _WAREHOUSE_ID_RE.fullmatch(warehouse_id):
        return f"/sql/1.0/warehouses/{warehouse_id}"
    return warehouse_id if _looks_like_placeholder(warehouse_id) else f"<{warehouse_id}>"


def _strip_matching_quotes(value: str) -> str:
    """Strip a single layer of matching surrounding single or double quotes."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def parse_dotenv_file(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE entries from a local .env file without side effects.

    Ignores blank lines, comment lines starting with '#', and malformed lines
    without '='. Does not interpolate shell expressions or execute code.
    """
    if not path.is_file():
        return {}

    parsed: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        parsed[key] = _strip_matching_quotes(raw_value.strip())
    return parsed


def load_dotenv_file(path: Optional[Path] = None) -> dict[str, str]:
    """Load values from a local .env file into os.environ without overriding existing keys.

    Returns the dictionary of parsed entries without printing or logging values.
    """
    target = DEFAULT_DOTENV_PATH if path is None else Path(path)
    entries = parse_dotenv_file(target)
    for key, value in entries.items():
        os.environ.setdefault(key, value)
    return entries


def _build_effective_env(
    env: Optional[Mapping[str, str]],
    dotenv_path: Optional[Path],
    load_dotenv: bool,
) -> Mapping[str, str]:
    """Build the environment mapping used to construct AppConfig.

    When an explicit `env` mapping is passed (e.g., in unit tests), disk `.env`
    files are ignored unless `dotenv_path` is explicitly provided. When
    `load_dotenv` is False, `.env` files are never read.
    """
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

    def invalid_databricks_settings(self) -> list[str]:
        """Return names of required Databricks settings with invalid placeholder/whitespace values."""
        invalid: list[str] = []
        for var_name, value in (
            ("DATABRICKS_HOST", self.databricks_host),
            ("DATABRICKS_HTTP_PATH", self.databricks_http_path),
        ):
            if value is None:
                continue
            if _looks_like_placeholder(value) or any(ch.isspace() for ch in value):
                invalid.append(var_name)
        return invalid

    def unset_optional_databricks_settings(self) -> list[str]:
        """Return names of optional catalog/schema settings that are unset."""
        unset: list[str] = []
        mapping = (
            ("DATABRICKS_CATALOG", self.databricks_catalog),
            ("DATABRICKS_SCHEMA_BRONZE", self.databricks_schema_bronze),
            ("DATABRICKS_SCHEMA_SILVER", self.databricks_schema_silver),
            ("DATABRICKS_SCHEMA_GOLD", self.databricks_schema_gold),
        )
        for var_name, value in mapping:
            if not value:
                unset.append(var_name)
        return unset


def validate_config(config: AppConfig) -> None:
    """Validate configuration rules for the selected mode.

    DEMO mode requires no credentials. DATABRICKS mode raises an actionable
    ConfigurationError naming missing or invalid settings without exposing values.
    """
    if config.mode is AppMode.DEMO:
        return

    problems: list[str] = []
    missing = config.missing_databricks_settings()
    invalid = config.invalid_databricks_settings()

    if missing:
        problems.append(
            f"missing required environment variable(s): {', '.join(missing)}"
        )
    if invalid:
        problems.append(
            f"invalid or placeholder value(s) for: {', '.join(invalid)}"
        )

    if problems:
        details = "; ".join(problems)
        raise ConfigurationError(
            "DATABRICKS mode configuration is incomplete "
            f"({details}). "
            "Set these variables in your environment or local `.env` file "
            "(copied from `.env.example`), or set BATCHTRACE_MODE=DEMO to run "
            "locally without Databricks credentials. "
            "The app will not fall back to synthetic DEMO data in DATABRICKS mode."
        )


def load_config(
    env: Optional[Mapping[str, str]] = None,
    *,
    dotenv_path: Optional[Path] = None,
    load_dotenv: bool = True,
    validate: bool = False,
) -> AppConfig:
    """Load application configuration from environment variables (and optional `.env`).

    Defaults to DEMO mode when BATCHTRACE_MODE is unset. Existing process
    environment variables always take precedence over `.env` entries. Pass
    `load_dotenv=False` to disable reading any `.env` file from disk. Never
    invents Databricks hostnames, warehouse paths, catalog names, or credentials.

    Raises:
        ConfigurationError: If BATCHTRACE_MODE is invalid, or if `validate=True`
            and DATABRICKS mode is missing required settings.
    """
    source_env = _build_effective_env(env, dotenv_path, load_dotenv)
    raw_mode = _read_optional(source_env, "BATCHTRACE_MODE") or AppMode.DEMO.value
    normalized_mode = raw_mode.upper()

    try:
        mode = AppMode(normalized_mode)
    except ValueError as exc:
        allowed = ", ".join(m.value for m in AppMode)
        raise ConfigurationError(
            f"Invalid BATCHTRACE_MODE value '{raw_mode}'. Allowed values: {allowed}. "
            "Set BATCHTRACE_MODE=DEMO for local mode without credentials."
        ) from exc

    config = AppConfig(
        app_name=APP_NAME,
        mode=mode,
        databricks_host=_read_optional(source_env, "DATABRICKS_HOST"),
        databricks_http_path=_resolve_http_path(source_env),
        databricks_catalog=_read_optional(source_env, "DATABRICKS_CATALOG"),
        databricks_schema_bronze=_read_optional(source_env, "DATABRICKS_SCHEMA_BRONZE"),
        databricks_schema_silver=_read_optional(source_env, "DATABRICKS_SCHEMA_SILVER"),
        databricks_schema_gold=_read_optional(source_env, "DATABRICKS_SCHEMA_GOLD"),
    )

    if validate:
        validate_config(config)

    return config


def main(argv: Optional[list[str]] = None) -> int:
    """Run a safe, cross-platform configuration check without printing secret values."""
    parser = argparse.ArgumentParser(
        prog="python -m backend.core.config",
        description="Validate BatchTrace India configuration without printing secrets.",
    )
    parser.add_argument(
        "--no-dotenv",
        action="store_true",
        help="Ignore any local .env file and inspect process environment variables only.",
    )
    args = parser.parse_args(argv)

    try:
        config = load_config(load_dotenv=not args.no_dotenv, validate=True)
    except ConfigurationError as exc:
        print(f"Configuration status: INVALID\n{exc}")
        return 1

    print(f"Application: {config.app_name}")
    print(f"Mode: {config.mode.value}")
    print("Configuration status: VALID")

    if config.mode is AppMode.DEMO:
        print("Databricks credentials: NOT REQUIRED in DEMO mode")
    else:
        unset_optional = config.unset_optional_databricks_settings()
        if unset_optional:
            print(
                "Optional Databricks settings unset: "
                + ", ".join(unset_optional)
            )
        print(
            "Note: Live Databricks connectivity is NOT checked or verified by this command."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
