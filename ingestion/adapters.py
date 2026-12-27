"""Optional source adapter interface for future verified official sources.

No live web scraper is implemented in Prompt 5. Any future adapter must subclass
SourceAdapter and respect fail-closed verification, robots.txt, rate-limit,
authentication, and CAPTCHA guardrails.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ingestion.sources import SourcePermissionError, SourceRecord


@dataclass(frozen=True)
class AcquiredDocument:
    """Provenance metadata returned by a source adapter or manual import."""

    source_id: str
    regulator: str
    source_url: str
    retrieved_at: str
    publication_date: Optional[str]
    source_document_id: Optional[str]
    original_filename: str
    acquisition_method: str
    local_path: Path
    is_synthetic: bool = False


def ensure_auto_acquisition_allowed(source: SourceRecord) -> None:
    """Fail-closed guard blocking automated acquisition for unverified sources."""
    source.ensure_auto_ingestion_allowed()


class SourceAdapter(ABC):
    """Abstract contract for future official regulatory source adapters."""

    respect_robots_txt: bool = True
    allow_auth_bypass: bool = False
    allow_captcha_bypass: bool = False
    min_request_interval_seconds: float = 2.0

    def __init__(self, source: SourceRecord) -> None:
        if not self.respect_robots_txt:
            raise SourcePermissionError("Source adapters must respect robots.txt.")
        if self.allow_auth_bypass:
            raise SourcePermissionError(
                "Source adapters must never bypass authentication or access controls."
            )
        if self.allow_captcha_bypass:
            raise SourcePermissionError(
                "Source adapters must never bypass CAPTCHA or anti-bot gates."
            )
        if self.min_request_interval_seconds < 0:
            raise ValueError("min_request_interval_seconds must be non-negative.")
        self._source = source

    @property
    def source(self) -> SourceRecord:
        """Return the registered SourceRecord associated with this adapter."""
        return self._source

    def guard_auto_acquisition(self) -> None:
        """Block execution unless the underlying source is verified and permitted."""
        ensure_auto_acquisition_allowed(self._source)

    @abstractmethod
    def discover(self) -> list[str]:
        """Return candidate official document URLs permitted for retrieval."""

    @abstractmethod
    def acquire(self, document_url: str, destination_dir: Path) -> AcquiredDocument:
        """Retrieve a permitted document while preserving full provenance."""
