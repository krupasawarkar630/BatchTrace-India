"""Official public data source register models, validation, and policy guards."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
import json
from pathlib import Path
import re
from typing import Any, Mapping, Optional
from urllib.parse import urlparse

SOURCE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DEFAULT_SOURCE_REGISTER_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "sources" / "source_register.json"
)

REQUIRED_SOURCE_FIELDS: tuple[str, ...] = (
    "source_id",
    "regulator",
    "official_landing_page_url",
    "document_listing_url",
    "permitted_access_method",
    "file_formats",
    "publication_date_availability",
    "retrieval_date",
    "terms_license_reuse_notes",
    "robots_access_restrictions",
    "update_frequency",
    "contact_help_page",
    "verification_status",
)


class SourceValidationError(ValueError):
    """Raised when a source register record is missing required fields or invalid."""


class SourcePermissionError(PermissionError):
    """Raised when an acquisition action is disallowed for a source's status/terms."""


class VerificationStatus(str, Enum):
    """Explicit verification and reuse-permission status for a data source."""

    VERIFIED = "VERIFIED"
    PERMISSION_REQUIRED = "PERMISSION_REQUIRED"
    NOT_VERIFIED = "NOT_VERIFIED"


def validate_http_url(url: str, *, field_name: str = "url") -> str:
    """Validate that a URL is a well-formed http:// or https:// URL."""
    if not isinstance(url, str) or not url.strip():
        raise SourceValidationError(f"Field '{field_name}' must be a non-empty URL.")
    cleaned = url.strip()
    if any(ch.isspace() for ch in cleaned):
        raise SourceValidationError(f"Field '{field_name}' must not contain whitespace.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SourceValidationError(
            f"Field '{field_name}' must be a valid http:// or https:// URL."
        )
    return cleaned


def validate_iso_date(value: str, *, field_name: str = "date") -> str:
    """Validate a strict YYYY-MM-DD calendar date using datetime.date.fromisoformat."""
    if not isinstance(value, str):
        raise SourceValidationError(f"Field '{field_name}' must be a YYYY-MM-DD string.")
    cleaned = value.strip()
    if not ISO_DATE_PATTERN.fullmatch(cleaned):
        raise SourceValidationError(
            f"Field '{field_name}' must strictly match YYYY-MM-DD format."
        )
    try:
        date.fromisoformat(cleaned)
    except ValueError as exc:
        raise SourceValidationError(
            f"Field '{field_name}' is not a valid calendar date: '{cleaned}'."
        ) from exc
    return cleaned


def _require_non_empty_str(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SourceValidationError(
            f"Source field '{key}' must be a non-empty string."
        )
    return value.strip()


def _optional_url(raw: Mapping[str, Any], key: str) -> Optional[str]:
    value = raw.get(key)
    if value is None:
        return None
    return validate_http_url(value, field_name=key)


@dataclass(frozen=True)
class SourceRecord:
    """Immutable record representing an evaluated official public data source."""

    source_id: str
    regulator: str
    official_landing_page_url: str
    document_listing_url: Optional[str]
    permitted_access_method: str
    file_formats: tuple[str, ...]
    publication_date_availability: str
    retrieval_date: str
    terms_license_reuse_notes: str
    robots_access_restrictions: str
    update_frequency: str
    contact_help_page: Optional[str]
    verification_status: VerificationStatus
    auto_ingestion_allowed: bool = False

    def __post_init__(self) -> None:
        if (
            not isinstance(self.source_id, str)
            or not SOURCE_ID_PATTERN.fullmatch(self.source_id)
        ):
            raise SourceValidationError(
                f"Invalid source_id '{self.source_id}'. Must match ^[a-z0-9][a-z0-9_-]*$."
            )
        validate_http_url(
            self.official_landing_page_url,
            field_name="official_landing_page_url",
        )
        if self.document_listing_url is not None:
            validate_http_url(
                self.document_listing_url,
                field_name="document_listing_url",
            )
        if self.contact_help_page is not None:
            validate_http_url(
                self.contact_help_page,
                field_name="contact_help_page",
            )
        # Fail-closed invariant: unverified or permission-required sources may never
        # be enabled for automatic ingestion.
        if (
            self.auto_ingestion_allowed
            and self.verification_status is not VerificationStatus.VERIFIED
        ):
            raise SourceValidationError(
                f"Source '{self.source_id}' cannot set auto_ingestion_allowed=True "
                f"while verification_status is '{self.verification_status.value}'."
            )

    def is_auto_ingestion_permitted(self) -> bool:
        """Return True only when verified and explicitly permitted for auto ingestion."""
        return (
            self.verification_status is VerificationStatus.VERIFIED
            and self.auto_ingestion_allowed
            and self.permitted_access_method != "none_excluded"
        )

    def ensure_auto_ingestion_allowed(self) -> None:
        """Raise SourcePermissionError unless automatic ingestion is explicitly allowed."""
        if not self.is_auto_ingestion_permitted():
            raise SourcePermissionError(
                f"Automatic ingestion is NOT permitted for source '{self.source_id}' "
                f"(status={self.verification_status.value}, "
                f"method={self.permitted_access_method}). "
                "Verify access terms, reuse permissions, and robots rules first."
            )

    def ensure_manual_import_allowed(
        self,
        *,
        permission_confirmed: bool = False,
        permission_reference: Optional[str] = None,
        permission_confirmed_date: Optional[str] = None,
    ) -> None:
        """Raise SourcePermissionError if manual import is blocked for this source."""
        if self.permitted_access_method == "none_excluded":
            raise SourcePermissionError(
                f"Manual import is excluded for source '{self.source_id}' "
                f"(status={self.verification_status.value}, method=none_excluded)."
            )
        if self.verification_status is VerificationStatus.NOT_VERIFIED:
            raise SourcePermissionError(
                f"Manual import is blocked for unverified source '{self.source_id}'. "
                "Verify official terms and access conditions before importing."
            )

        if self.verification_status is VerificationStatus.PERMISSION_REQUIRED:
            problems: list[str] = []
            if permission_confirmed is not True:
                problems.append("permission_confirmed=True is required")
            if (
                not isinstance(permission_reference, str)
                or not permission_reference.strip()
            ):
                problems.append("non-empty permission_reference is required")
            if permission_confirmed_date is None:
                problems.append("permission_confirmed_date (YYYY-MM-DD) is required")
            else:
                try:
                    validate_iso_date(
                        permission_confirmed_date,
                        field_name="permission_confirmed_date",
                    )
                except SourceValidationError as exc:
                    problems.append(str(exc))

            if problems:
                raise SourcePermissionError(
                    f"Source '{self.source_id}' requires auditable reuse/reproduction "
                    f"permission ({'; '.join(problems)})."
                )
            return

        if permission_confirmed_date is not None:
            validate_iso_date(
                permission_confirmed_date,
                field_name="permission_confirmed_date",
            )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SourceRecord:
        """Parse and validate a single source register entry."""
        missing = [field for field in REQUIRED_SOURCE_FIELDS if field not in raw]
        if missing:
            raise SourceValidationError(
                f"Source record missing required field(s): {', '.join(missing)}."
            )

        raw_formats = raw.get("file_formats")
        if not isinstance(raw_formats, list) or not all(
            isinstance(item, str) and item.strip() for item in raw_formats
        ):
            raise SourceValidationError(
                "Source field 'file_formats' must be a list of non-empty strings."
            )

        raw_status = _require_non_empty_str(raw, "verification_status").upper()
        try:
            status = VerificationStatus(raw_status)
        except ValueError as exc:
            allowed = ", ".join(item.value for item in VerificationStatus)
            raise SourceValidationError(
                f"Invalid verification_status '{raw_status}'. Allowed: {allowed}."
            ) from exc

        auto_allowed = raw.get("auto_ingestion_allowed", False)
        if not isinstance(auto_allowed, bool):
            raise SourceValidationError(
                "Source field 'auto_ingestion_allowed' must be a boolean."
            )

        return cls(
            source_id=_require_non_empty_str(raw, "source_id"),
            regulator=_require_non_empty_str(raw, "regulator"),
            official_landing_page_url=validate_http_url(
                raw["official_landing_page_url"],
                field_name="official_landing_page_url",
            ),
            document_listing_url=_optional_url(raw, "document_listing_url"),
            permitted_access_method=_require_non_empty_str(
                raw, "permitted_access_method"
            ),
            file_formats=tuple(item.strip() for item in raw_formats),
            publication_date_availability=_require_non_empty_str(
                raw, "publication_date_availability"
            ),
            retrieval_date=_require_non_empty_str(raw, "retrieval_date"),
            terms_license_reuse_notes=_require_non_empty_str(
                raw, "terms_license_reuse_notes"
            ),
            robots_access_restrictions=_require_non_empty_str(
                raw, "robots_access_restrictions"
            ),
            update_frequency=_require_non_empty_str(raw, "update_frequency"),
            contact_help_page=_optional_url(raw, "contact_help_page"),
            verification_status=status,
            auto_ingestion_allowed=auto_allowed,
        )


class SourceRegister:
    """In-memory validated view of the official data source register."""

    def __init__(self, records: tuple[SourceRecord, ...]) -> None:
        by_id: dict[str, SourceRecord] = {}
        for record in records:
            if record.source_id in by_id:
                raise SourceValidationError(
                    f"Duplicate source_id '{record.source_id}' in source register."
                )
            by_id[record.source_id] = record
        self._by_id = by_id

    def list_sources(self) -> list[SourceRecord]:
        """Return all registered source records."""
        return list(self._by_id.values())

    def get_source(self, source_id: str) -> SourceRecord:
        """Look up a source record by ID, raising SourceValidationError if unknown."""
        try:
            return self._by_id[source_id]
        except KeyError as exc:
            raise SourceValidationError(
                f"Unknown source_id '{source_id}'. Register and verify the source first."
            ) from exc

    def auto_ingestible_sources(self) -> list[SourceRecord]:
        """Return only sources verified and explicitly permitted for auto ingestion."""
        return [
            record
            for record in self._by_id.values()
            if record.is_auto_ingestion_permitted()
        ]


def load_source_register(path: Optional[Path] = None) -> SourceRegister:
    """Load and validate the JSON source register from disk."""
    target = DEFAULT_SOURCE_REGISTER_PATH if path is None else Path(path)
    if not target.is_file():
        raise SourceValidationError(f"Source register file not found: {target}")

    payload = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("sources"), list):
        raise SourceValidationError(
            "Source register JSON must be an object containing a 'sources' list."
        )

    records = tuple(SourceRecord.from_dict(item) for item in payload["sources"])
    return SourceRegister(records)
