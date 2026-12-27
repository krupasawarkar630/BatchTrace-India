"""Unit tests for configuration loading, .env parsing, and mode validation."""

from __future__ import annotations

from pathlib import Path
import os
import subprocess
import sys

import pytest
from streamlit.testing.v1 import AppTest

from backend.core.config import (
    AppMode,
    ConfigurationError,
    load_config,
    main as config_main,
    parse_dotenv_file,
    validate_config,
)
from backend.core.status import StatusState, get_service_status


def test_demo_mode_validates_without_credentials() -> None:
    config = load_config(env={}, validate=True)
    assert config.mode is AppMode.DEMO
    validate_config(config)


def test_invalid_mode_raises_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="Invalid BATCHTRACE_MODE"):
        load_config(env={"BATCHTRACE_MODE": "INVALID_MODE"})


def test_databricks_mode_validate_fails_with_actionable_message_when_missing() -> None:
    with pytest.raises(ConfigurationError) as exc_info:
        load_config(env={"BATCHTRACE_MODE": "DATABRICKS"}, validate=True)

    message = str(exc_info.value)
    assert "DATABRICKS_HOST" in message
    assert "DATABRICKS_HTTP_PATH" in message
    assert ".env.example" in message
    assert "BATCHTRACE_MODE=DEMO" in message
    assert "will not fall back to synthetic DEMO data" in message


def test_databricks_mode_rejects_placeholder_and_whitespace_values() -> None:
    config = load_config(
        env={
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_HOST": "<your-workspace-hostname>",
            "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/has space",
        }
    )
    assert config.invalid_databricks_settings() == [
        "DATABRICKS_HOST",
        "DATABRICKS_HTTP_PATH",
    ]

    status = get_service_status(config)
    by_name = {component.name: component for component in status.components}
    assert by_name["Data Backend"].state is StatusState.NOT_CONFIGURED
    assert by_name["Databricks Connection"].state is StatusState.NOT_CONFIGURED
    assert "Invalid or placeholder value(s)" in by_name["Databricks Connection"].detail

    with pytest.raises(ConfigurationError, match="invalid or placeholder"):
        validate_config(config)


def test_databricks_mode_with_valid_settings_validates_but_stays_not_verified() -> None:
    config = load_config(
        env={
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_HOST": "example-host-placeholder",
            "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/placeholder",
            "DATABRICKS_CATALOG": "example_catalog",
        },
        validate=True,
    )
    assert config.mode is AppMode.DATABRICKS
    assert config.unset_optional_databricks_settings() == [
        "DATABRICKS_SCHEMA_BRONZE",
        "DATABRICKS_SCHEMA_SILVER",
        "DATABRICKS_SCHEMA_GOLD",
    ]

    status = get_service_status(config)
    by_name = {component.name: component for component in status.components}
    assert by_name["Databricks Connection"].state is StatusState.NOT_VERIFIED


def test_token_never_stored_in_config_or_repr() -> None:
    fake_secret = "FAKE_TEST_SENTINEL_VALUE_NOT_A_REAL_TOKEN"
    config = load_config(
        env={
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_TOKEN": fake_secret,
        }
    )
    assert fake_secret not in repr(config)
    with pytest.raises(ConfigurationError) as exc_info:
        validate_config(config)
    assert fake_secret not in str(exc_info.value)


def test_parse_dotenv_file_handles_comments_quotes_and_missing(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.env"
    assert parse_dotenv_file(missing) == {}

    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "# comment line",
                "",
                "BATCHTRACE_MODE=DEMO",
                'DATABRICKS_HOST="quoted-host-placeholder"',
                "DATABRICKS_HTTP_PATH='/sql/1.0/warehouses/quoted'",
                "export DATABRICKS_CATALOG=cat_example",
                "MALFORMED_LINE_WITHOUT_EQUALS",
                "=missing_key",
            ]
        ),
        encoding="utf-8",
    )

    parsed = parse_dotenv_file(env_file)
    assert parsed == {
        "BATCHTRACE_MODE": "DEMO",
        "DATABRICKS_HOST": "quoted-host-placeholder",
        "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/quoted",
        "DATABRICKS_CATALOG": "cat_example",
    }


def test_load_config_prefers_process_env_over_dotenv(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "BATCHTRACE_MODE=DATABRICKS\nDATABRICKS_HOST=from-file\n",
        encoding="utf-8",
    )
    config = load_config(env={"BATCHTRACE_MODE": "DEMO"}, dotenv_path=env_file)
    assert config.mode is AppMode.DEMO
    assert config.databricks_host == "from-file"


def test_explicit_empty_env_ignores_disk_dotenv() -> None:
    config = load_config(env={})
    assert config.mode is AppMode.DEMO


def test_load_dotenv_false_ignores_disk_dotenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_secret = "FAKE_TEST_SENTINEL_VALUE_NOT_A_REAL_TOKEN"
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"BATCHTRACE_MODE=DATABRICKS\nDATABRICKS_TOKEN={fake_secret}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("backend.core.config.DEFAULT_DOTENV_PATH", env_file)
    monkeypatch.delenv("BATCHTRACE_MODE", raising=False)
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    monkeypatch.delenv("DATABRICKS_HTTP_PATH", raising=False)
    monkeypatch.delenv("DATABRICKS_TOKEN", raising=False)

    isolated = load_config(load_dotenv=False, validate=True)
    assert isolated.mode is AppMode.DEMO

    assert config_main(["--no-dotenv"]) == 0
    isolated_out = capsys.readouterr().out
    assert "Mode: DEMO" in isolated_out
    assert "Configuration status: VALID" in isolated_out
    assert fake_secret not in isolated_out

    assert config_main([]) == 1
    dotenv_out = capsys.readouterr().out
    assert "Configuration status: INVALID" in dotenv_out
    assert "DATABRICKS_HOST" in dotenv_out
    assert fake_secret not in dotenv_out


def test_cli_check_demo_succeeds_and_databricks_fails_without_leaking() -> None:
    repo_root = Path(__file__).resolve().parent.parent.parent
    base_env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("DATABRICKS_") and key != "BATCHTRACE_MODE"
    }

    demo_result = subprocess.run(
        [sys.executable, "-m", "backend.core.config", "--no-dotenv"],
        cwd=repo_root,
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert demo_result.returncode == 0
    assert "Mode: DEMO" in demo_result.stdout
    assert "Configuration status: VALID" in demo_result.stdout

    fake_secret = "FAKE_TEST_SENTINEL_VALUE_NOT_A_REAL_TOKEN"
    db_env = dict(base_env)
    db_env["BATCHTRACE_MODE"] = "DATABRICKS"
    db_env["DATABRICKS_TOKEN"] = fake_secret
    db_result = subprocess.run(
        [sys.executable, "-m", "backend.core.config", "--no-dotenv"],
        cwd=repo_root,
        env=db_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert db_result.returncode == 1
    assert "Configuration status: INVALID" in db_result.stdout
    assert "DATABRICKS_HOST" in db_result.stdout
    assert fake_secret not in db_result.stdout
    assert fake_secret not in db_result.stderr


def test_streamlit_shows_actionable_error_in_unconfigured_databricks_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app_path = Path(__file__).resolve().parent.parent.parent / "app" / "main.py"
    monkeypatch.setattr(
        "backend.core.config.DEFAULT_DOTENV_PATH",
        tmp_path / "nonexistent.env",
    )
    monkeypatch.setenv("BATCHTRACE_MODE", "DATABRICKS")
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    monkeypatch.delenv("DATABRICKS_HTTP_PATH", raising=False)

    at = AppTest.from_file(str(app_path)).run()
    assert not at.exception
    errors = [item.value for item in at.error]
    assert errors
    assert "DATABRICKS_HOST" in errors[0]
    assert "DATABRICKS_HTTP_PATH" in errors[0]
    assert "will not fall back to synthetic DEMO data" in errors[0]


def test_databricks_warehouse_id_derives_http_path_when_explicit_unset() -> None:
    cfg = load_config(
        env={
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_HOST": "example.cloud.databricks.com",
            "DATABRICKS_WAREHOUSE_ID": "abc123def456",
        },
        load_dotenv=False,
        validate=True,
    )
    assert cfg.databricks_http_path == "/sql/1.0/warehouses/abc123def456"

    # Explicit DATABRICKS_HTTP_PATH always takes precedence over DATABRICKS_WAREHOUSE_ID.
    cfg_explicit = load_config(
        env={
            "BATCHTRACE_MODE": "DATABRICKS",
            "DATABRICKS_HOST": "example.cloud.databricks.com",
            "DATABRICKS_HTTP_PATH": "/sql/1.0/warehouses/explicit999",
            "DATABRICKS_WAREHOUSE_ID": "abc123def456",
        },
        load_dotenv=False,
        validate=True,
    )
    assert cfg_explicit.databricks_http_path == "/sql/1.0/warehouses/explicit999"


@pytest.mark.parametrize("bad_id", ["<warehouse-id>", "has space", "../escape", "bad/slash"])
def test_invalid_databricks_warehouse_id_is_rejected(bad_id: str) -> None:
    with pytest.raises(ConfigurationError):
        load_config(
            env={
                "BATCHTRACE_MODE": "DATABRICKS",
                "DATABRICKS_HOST": "example.cloud.databricks.com",
                "DATABRICKS_WAREHOUSE_ID": bad_id,
            },
            load_dotenv=False,
            validate=True,
        )
