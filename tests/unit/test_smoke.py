"""Milestone 1 smoke tests for BatchTrace India."""

from __future__ import annotations

import importlib
import pytest

from backend.core.config import (
    APP_NAME,
    SCOPE_DISCLAIMER,
    AppMode,
    load_config,
)
from backend.core.status import StatusState, get_service_status


@pytest.mark.parametrize(
    "module_name",
    [
        "app",
        "app.pages",
        "app.components",
        "app.main",
        "backend",
        "backend.core",
        "backend.core.config",
        "backend.core.status",
        "backend.services",
        "backend.repositories",
        "ingestion",
    ],
)
def test_modules_import_cleanly(module_name: str) -> None:
    module = importlib.import_module(module_name)
    assert module is not None


def test_default_config_is_demo_without_credentials() -> None:
    config = load_config(env={})
    assert config.app_name == APP_NAME
    assert config.mode is AppMode.DEMO
    assert config.databricks_host is None
    assert config.databricks_http_path is None


def test_scope_disclaimer_present_and_non_medical() -> None:
    assert "does not provide medical advice" in SCOPE_DISCLAIMER.lower()
    assert "absence from this dataset" in SCOPE_DISCLAIMER.lower()


def test_invalid_mode_raises_value_error() -> None:
    with pytest.raises(ValueError, match="Invalid BATCHTRACE_MODE"):
        load_config(env={"BATCHTRACE_MODE": "PRODUCTION"})


def test_demo_status_does_not_fake_databricks_connection() -> None:
    config = load_config(env={})
    status = get_service_status(config)
    by_name = {component.name: component for component in status.components}

    assert status.mode is AppMode.DEMO
    assert by_name["Application Shell"].state is StatusState.READY
    assert by_name["Data Backend"].state is StatusState.DEMO_ONLY
    assert by_name["Databricks Connection"].state is StatusState.NOT_VERIFIED
    assert by_name["Data Freshness"].state is StatusState.UNKNOWN


def test_databricks_mode_missing_settings_reports_not_configured() -> None:
    config = load_config(env={"BATCHTRACE_MODE": "databricks"})
    status = get_service_status(config)
    by_name = {component.name: component for component in status.components}

    assert config.mode is AppMode.DATABRICKS
    assert config.missing_databricks_settings() == [
        "DATABRICKS_HOST",
        "DATABRICKS_HTTP_PATH",
    ]
    assert by_name["Data Backend"].state is StatusState.NOT_CONFIGURED
    assert by_name["Databricks Connection"].state is StatusState.NOT_CONFIGURED
    assert "DATABRICKS_HOST" in by_name["Databricks Connection"].detail
    assert "DATABRICKS_HTTP_PATH" in by_name["Databricks Connection"].detail


def test_databricks_mode_with_settings_still_not_verified() -> None:
    config = load_config(
        env={
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_HOST": "example-host-placeholder",
            "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/placeholder",
        }
    )
    status = get_service_status(config)
    by_name = {component.name: component for component in status.components}

    assert config.missing_databricks_settings() == []
    assert by_name["Data Backend"].state is StatusState.NOT_VERIFIED
    assert by_name["Databricks Connection"].state is StatusState.NOT_VERIFIED
    assert by_name["Data Freshness"].state is StatusState.UNKNOWN
