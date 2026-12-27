"""Unit tests for the official source register, adapter guards, and manual import.

All files created during testing live inside pytest's temporary directories and
contain synthetic test bytes only — they are never treated as real regulatory data.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ingestion.adapters import (
    AcquiredDocument,
    SourceAdapter,
    ensure_auto_acquisition_allowed,
)
from ingestion.manual_import import ManualImportRequest, import_manual_file
from ingestion.sources import (
    REQUIRED_SOURCE_FIELDS,
    SourcePermissionError,
    SourceRecord,
    SourceRegister,
    SourceValidationError,
    VerificationStatus,
    load_source_register,
    validate_http_url,
)


def _make_record(
    *,
    source_id: str = "test_regulator",
    status: VerificationStatus = VerificationStatus.VERIFIED,
    method: str = "manual_permitted",
    auto_allowed: bool = False,
) -> SourceRecord:
    return SourceRecord(
        source_id=source_id,
        regulator="Test Regulator (Unit Test Only)",
        official_landing_page_url="https://example.org/",
        document_listing_url="https://example.org/alerts",
        permitted_access_method=method,
        file_formats=("PDF",),
        publication_date_availability="Included on document",
        retrieval_date="2026-12-27",
        terms_license_reuse_notes="Test fixture record only.",
        robots_access_restrictions="Test fixture.",
        update_frequency="NOT_VERIFIED",
        contact_help_page="https://example.org/contact",
        verification_status=status,
        auto_ingestion_allowed=auto_allowed,
    )


def test_real_source_register_loads_and_excludes_unverified_sources() -> None:
    register = load_source_register()
    sources = register.list_sources()
    assert len(sources) >= 2

    cdsco = register.get_source("cdsco_drug_alerts")
    assert cdsco.verification_status is VerificationStatus.PERMISSION_REQUIRED
    assert cdsco.auto_ingestion_allowed is False
    assert cdsco.is_auto_ingestion_permitted() is False

    ipc = register.get_source("ipc_pvpi")
    assert ipc.verification_status is VerificationStatus.NOT_VERIFIED
    assert ipc.auto_ingestion_allowed is False
    assert ipc.is_auto_ingestion_permitted() is False

    assert register.auto_ingestible_sources() == []


def test_source_register_json_contains_all_required_fields() -> None:
    path = (
        Path(__file__).resolve().parent.parent.parent
        / "data"
        / "sources"
        / "source_register.json"
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    for entry in payload["sources"]:
        for field in REQUIRED_SOURCE_FIELDS:
            assert field in entry, f"Missing required field: {field}"


def test_fail_closed_rejects_auto_ingestion_for_unverified_source() -> None:
    with pytest.raises(SourceValidationError, match="auto_ingestion_allowed=True"):
        _make_record(
            status=VerificationStatus.NOT_VERIFIED,
            auto_allowed=True,
        )

    with pytest.raises(SourceValidationError, match="auto_ingestion_allowed=True"):
        _make_record(
            status=VerificationStatus.PERMISSION_REQUIRED,
            auto_allowed=True,
        )


def test_adapter_guard_blocks_unverified_and_forbidden_overrides() -> None:
    unverified = _make_record(status=VerificationStatus.NOT_VERIFIED)
    with pytest.raises(SourcePermissionError):
        ensure_auto_acquisition_allowed(unverified)

    perm_req = _make_record(status=VerificationStatus.PERMISSION_REQUIRED)
    with pytest.raises(SourcePermissionError):
        ensure_auto_acquisition_allowed(perm_req)

    class _UnsafeAdapter(SourceAdapter):
        allow_captcha_bypass = True

        def discover(self) -> list[str]:
            return []

        def acquire(self, document_url: str, destination_dir: Path) -> AcquiredDocument:
            raise NotImplementedError

    with pytest.raises(SourcePermissionError, match="CAPTCHA"):
        _UnsafeAdapter(_make_record())

    class _DummyAdapter(SourceAdapter):
        def discover(self) -> list[str]:
            self.guard_auto_acquisition()
            return []

        def acquire(self, document_url: str, destination_dir: Path) -> AcquiredDocument:
            raise NotImplementedError

    adapter = _DummyAdapter(perm_req)
    with pytest.raises(SourcePermissionError):
        adapter.discover()


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "ftp://example.org/file.pdf",
        "javascript:alert(1)",
        "example.org/no-scheme",
        "https://example.org/has space.pdf",
    ],
)
def test_validate_http_url_rejects_invalid_urls(bad_url: str) -> None:
    with pytest.raises(SourceValidationError):
        validate_http_url(bad_url)


def test_manual_import_preserves_provenance_for_verified_source(tmp_path: Path) -> None:
    sample_file = tmp_path / "downloads" / "sample_alert.txt"
    sample_file.parent.mkdir()
    sample_file.write_text("synthetic unit-test payload", encoding="utf-8")

    register = SourceRegister((_make_record(status=VerificationStatus.VERIFIED),))
    dest = tmp_path / "imported"

    result = import_manual_file(
        ManualImportRequest(
            source_path=sample_file,
            source_id="test_regulator",
            source_url="https://example.org/alerts/sample_alert.txt",
            retrieved_at="2026-12-27T10:00:00+00:00",
            publication_date=None,
            source_document_id="NOTICE-001",
            notes="Unit test import",
        ),
        register=register,
        destination_dir=dest,
    )

    assert sample_file.exists()
    assert Path(result.imported_path).read_text(encoding="utf-8") == "synthetic unit-test payload"
    assert result.publication_date is None
    assert result.source_document_id == "NOTICE-001"
    assert result.acquisition_method == "manual_import"
    assert result.is_synthetic is False
    assert result.permission_reference is None
    assert result.permission_confirmed_date is None

    sidecar = json.loads(Path(result.metadata_path).read_text(encoding="utf-8"))
    assert sidecar["source_id"] == "test_regulator"
    assert sidecar["source_url"] == "https://example.org/alerts/sample_alert.txt"
    assert sidecar["retrieved_at"] == "2026-12-27T10:00:00+00:00"
    assert sidecar["publication_date"] is None
    assert sidecar["permission_reference"] is None
    assert sidecar["permission_confirmed_date"] is None
    assert sidecar["original_filename"] == "sample_alert.txt"

    # Refuse silent overwrite on repeat import.
    with pytest.raises(FileExistsError):
        import_manual_file(
            ManualImportRequest(
                source_path=sample_file,
                source_id="test_regulator",
                source_url="https://example.org/alerts/sample_alert.txt",
            ),
            register=register,
            destination_dir=dest,
        )


def test_manual_import_requires_auditable_permission_evidence(
    tmp_path: Path,
) -> None:
    sample_file = tmp_path / "alert.pdf"
    sample_file.write_bytes(b"%PDF-1.4\n% synthetic test bytes\n")

    register = load_source_register()
    dest = tmp_path / "imported"
    url = "https://cdsco.gov.in/opencms/opencms/en/Notifications/Alerts/"

    # Missing confirmation
    with pytest.raises(SourcePermissionError, match="permission_confirmed=True"):
        import_manual_file(
            ManualImportRequest(
                source_path=sample_file,
                source_id="cdsco_drug_alerts",
                source_url=url,
                permission_confirmed=False,
                permission_reference="UNIT-TEST-REF-001",
                permission_confirmed_date="2026-12-27",
            ),
            register=register,
            destination_dir=dest,
        )

    # Non-boolean truthy value must not satisfy permission_confirmed
    with pytest.raises(SourcePermissionError, match="permission_confirmed=True"):
        import_manual_file(
            ManualImportRequest(
                source_path=sample_file,
                source_id="cdsco_drug_alerts",
                source_url=url,
                permission_confirmed="yes",  # type: ignore[arg-type]
                permission_reference="UNIT-TEST-REF-001",
                permission_confirmed_date="2026-12-27",
            ),
            register=register,
            destination_dir=dest,
        )

    # Missing, blank, or non-string permission_reference
    for bad_ref in (None, "", "   ", 123):
        with pytest.raises(SourcePermissionError, match="permission_reference"):
            import_manual_file(
                ManualImportRequest(
                    source_path=sample_file,
                    source_id="cdsco_drug_alerts",
                    source_url=url,
                    permission_confirmed=True,
                    permission_reference=bad_ref,  # type: ignore[arg-type]
                    permission_confirmed_date="2026-12-27",
                ),
                register=register,
                destination_dir=dest,
            )

    # Missing, ambiguous, or invalid calendar permission_confirmed_date
    for bad_date in (
        None,
        "",
        "20261227",
        "27-12-2026",
        "2026/12/27",
        "2026-02-30",
        "2026-13-01",
    ):
        with pytest.raises(SourcePermissionError, match="permission_confirmed_date"):
            import_manual_file(
                ManualImportRequest(
                    source_path=sample_file,
                    source_id="cdsco_drug_alerts",
                    source_url=url,
                    permission_confirmed=True,
                    permission_reference="UNIT-TEST-REF-001",
                    permission_confirmed_date=bad_date,
                ),
                register=register,
                destination_dir=dest,
            )

    # Succeeds ONLY with all three auditable fields (synthetic test reference only)
    result = import_manual_file(
        ManualImportRequest(
            source_path=sample_file,
            source_id="cdsco_drug_alerts",
            source_url=url,
            permission_confirmed=True,
            permission_reference="UNIT-TEST-SYNTHETIC-REF-001",
            permission_confirmed_date="2026-12-27",
        ),
        register=register,
        destination_dir=dest,
    )
    assert result.permission_confirmed is True
    assert result.permission_reference == "UNIT-TEST-SYNTHETIC-REF-001"
    assert result.permission_confirmed_date == "2026-12-27"
    assert result.source_verification_status == "PERMISSION_REQUIRED"

    sidecar = json.loads(Path(result.metadata_path).read_text(encoding="utf-8"))
    assert sidecar["permission_confirmed"] is True
    assert sidecar["permission_reference"] == "UNIT-TEST-SYNTHETIC-REF-001"
    assert sidecar["permission_confirmed_date"] == "2026-12-27"


def test_verified_source_rejects_invalid_supplied_confirmation_date(
    tmp_path: Path,
) -> None:
    sample_file = tmp_path / "doc.pdf"
    sample_file.write_bytes(b"synthetic")
    register = SourceRegister((_make_record(status=VerificationStatus.VERIFIED),))

    with pytest.raises(SourceValidationError, match="YYYY-MM-DD|valid calendar date"):
        import_manual_file(
            ManualImportRequest(
                source_path=sample_file,
                source_id="test_regulator",
                source_url="https://example.org/doc.pdf",
                permission_confirmed_date="2026-02-30",
            ),
            register=register,
            destination_dir=tmp_path / "imported",
        )


@pytest.mark.parametrize(
    "bad_source_id",
    ["", "   ", "../escape", "cdsco/alerts", "a\\b", "CDSCO", "-bad", "_bad", "has space"],
)
def test_invalid_source_id_rejected(bad_source_id: str) -> None:
    with pytest.raises(SourceValidationError, match="Invalid source_id"):
        _make_record(source_id=bad_source_id)


def test_manual_import_blocks_unverified_and_unregistered_sources(tmp_path: Path) -> None:
    sample_file = tmp_path / "doc.pdf"
    sample_file.write_bytes(b"synthetic")

    register = load_source_register()
    dest = tmp_path / "imported"

    with pytest.raises(SourcePermissionError):
        import_manual_file(
            ManualImportRequest(
                source_path=sample_file,
                source_id="ipc_pvpi",
                source_url="https://ipc.gov.in/",
                permission_confirmed=True,
                permission_reference="UNIT-TEST-SYNTHETIC-REF-002",
                permission_confirmed_date="2026-12-27",
            ),
            register=register,
            destination_dir=dest,
        )

    with pytest.raises(SourceValidationError, match="Unknown source_id"):
        import_manual_file(
            ManualImportRequest(
                source_path=sample_file,
                source_id="nonexistent_source",
                source_url="https://example.org/",
            ),
            register=register,
            destination_dir=dest,
        )


def test_manual_import_rejects_missing_file_and_bad_url(tmp_path: Path) -> None:
    register = SourceRegister((_make_record(status=VerificationStatus.VERIFIED),))
    dest = tmp_path / "imported"

    with pytest.raises(SourceValidationError, match="does not exist"):
        import_manual_file(
            ManualImportRequest(
                source_path=tmp_path / "missing.pdf",
                source_id="test_regulator",
                source_url="https://example.org/missing.pdf",
            ),
            register=register,
            destination_dir=dest,
        )

    real_file = tmp_path / "ok.pdf"
    real_file.write_bytes(b"synthetic")
    with pytest.raises(SourceValidationError, match="http:// or https://"):
        import_manual_file(
            ManualImportRequest(
                source_path=real_file,
                source_id="test_regulator",
                source_url="file:///etc/passwd",
            ),
            register=register,
            destination_dir=dest,
        )
