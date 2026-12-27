"""Application health and service status reporting (Milestone 1).

Reports truthful status only. Never fakes a successful Databricks connection,
pipeline run, or data freshness timestamp.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from backend.core.config import AppConfig, AppMode


class StatusState(str, Enum):
    """Explicit component health/readiness states."""

    READY = "READY"
    DEMO_ONLY = "DEMO_ONLY"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    NOT_VERIFIED = "NOT_VERIFIED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ComponentStatus:
    """Status record for a single application component."""

    name: str
    state: StatusState
    detail: str


@dataclass(frozen=True)
class SystemStatus:
    """Aggregate truthful status snapshot for the application shell."""

    mode: AppMode
    components: tuple[ComponentStatus, ...]


def get_service_status(config: AppConfig) -> SystemStatus:
    """Build a truthful status snapshot for the current runtime configuration."""
    app_status = ComponentStatus(
        name="Application Shell",
        state=StatusState.READY,
        detail=f"{config.app_name} Streamlit shell initialized in {config.mode.value} mode.",
    )

    if config.mode is AppMode.DEMO:
        backend_status = ComponentStatus(
            name="Data Backend",
            state=StatusState.DEMO_ONLY,
            detail=(
                "Local DEMO mode active. Synthetic sample records and services "
                "will be added in later milestones; no Databricks connection attempted."
            ),
        )
        databricks_status = ComponentStatus(
            name="Databricks Connection",
            state=StatusState.NOT_VERIFIED,
            detail="Not attempted in local DEMO mode.",
        )
        freshness_status = ComponentStatus(
            name="Data Freshness",
            state=StatusState.UNKNOWN,
            detail="No documents or batch records indexed yet (Milestone 1 foundation only).",
        )
    else:
        missing = config.missing_databricks_settings()
        invalid = config.invalid_databricks_settings()
        if missing or invalid:
            issues: list[str] = []
            if missing:
                issues.append(
                    f"Missing required environment variable(s): {', '.join(missing)}."
                )
            if invalid:
                issues.append(
                    f"Invalid or placeholder value(s) for: {', '.join(invalid)}."
                )
            backend_status = ComponentStatus(
                name="Data Backend",
                state=StatusState.NOT_CONFIGURED,
                detail=(
                    "DATABRICKS mode selected, but required settings are missing or invalid. "
                    "Will not fall back to synthetic DEMO data."
                ),
            )
            databricks_status = ComponentStatus(
                name="Databricks Connection",
                state=StatusState.NOT_CONFIGURED,
                detail=" ".join(issues),
            )
        else:
            backend_status = ComponentStatus(
                name="Data Backend",
                state=StatusState.NOT_VERIFIED,
                detail=(
                    "DATABRICKS mode configured and repository adapter is implemented locally, "
                    "but live Databricks SQL connectivity has not been verified yet."
                ),
            )
            databricks_status = ComponentStatus(
                name="Databricks Connection",
                state=StatusState.NOT_VERIFIED,
                detail=(
                    "Connection settings detected, but live connectivity has not been "
                    "verified yet."
                ),
            )

        freshness_status = ComponentStatus(
            name="Data Freshness",
            state=StatusState.UNKNOWN,
            detail="Databricks tables have not been queried yet.",
        )

    return SystemStatus(
        mode=config.mode,
        components=(app_status, backend_status, databricks_status, freshness_status),
    )
