"""Unit tests for the Prompt 6 file ingestion engine and validators.

Uses synthetic temporary files inside pytest tmp_path only — never represents
test fixtures as real regulatory records.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import zipfile

import pytest

from ingestion.engine import (
    IngestionConfig,
    IngestionRequest,
    IngestionStatus,
    ingest_file,
    ingest_files,
    load_accepted_hashes,
)
from ingestion.sources import (
    SourceRecord,
    SourceRegister,
    VerificationStatus,
    load_source_register,
)
from ingestion.validators import (
    IngestionErrorCode,
    compute_sha256,
    make_document_id,
    validate_file,
)


def _minimal_pdf(body: bytes = b"Synthetic test content") -> bytes:
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog >> endobj\n"
        b"% " + body + b"\n"
        b"%%EOF\n"
    )


def _make_xlsx(path: Path, *, include_macro: bool = False, extra_entry: str | None = None, missing_workbook: bool = False) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        if not missing_workbook:
            zf.writestr("xl/workbook.xml", "<workbook></workbook>")
        if include_macro:
            zf.writestr("xl/vbaProject.bin", b"fake macro bytes")
        if extra_entry is not None:
            zf.writestr(extra_entry, b"synthetic")
    return path


def _verified_register() -> SourceRegister:
    return SourceRegister(
        (
            SourceRecord(
                source_id="test_verified",
                regulator="Synthetic Test Regulator",
                official_landing_page_url="https://example.org/",
                document_listing_url="https://example.org/alerts",
                permitted_access_method="manual_permitted",
                file_formats=("PDF", "CSV", "XLSX"),
                publication_date_availability="Included on document",
                retrieval_date="2026-12-27",
                terms_license_reuse_notes="Unit test fixture only.",
                robots_access_restrictions="Unit test fixture.",
                update_frequency="NOT_VERIFIED",
                contact_help_page="https://example.org/contact",
                verification_status=VerificationStatus.VERIFIED,
                auto_ingestion_allowed=False,
            ),
        )
    )


def test_accepts_valid_pdf_csv_and_xlsx_read_only_with_provenance(tmp_path: Path) -> None:
    pdf = tmp_path / "inputs" / "sample_alert.pdf"
    csv_file = tmp_path / "inputs" / "sample_alert.csv"
    xlsx = tmp_path / "inputs" / "sample_alert.xlsx"
    pdf.parent.mkdir()
    pdf.write_bytes(_minimal_pdf(b"Batch test fixture 1"))
    csv_file.write_text("col_a,col_b\nsynthetic,value\n", encoding="utf-8")
    _make_xlsx(xlsx)

    register = _verified_register()
    config = IngestionConfig(storage_root=tmp_path / "store", is_synthetic=True)

    batch = ingest_files(
        [
            IngestionRequest(
                file_path=pdf,
                source_id="test_verified",
                source_url="https://example.org/alerts/sample_alert.pdf",
                retrieved_at="2026-12-27T10:00:00+00:00",
                publication_date=None,
                source_document_id="REG-2026-01",
            ),
            IngestionRequest(
                file_path=csv_file,
                source_id="test_verified",
                source_url="https://example.org/alerts/sample_alert.csv",
            ),
            IngestionRequest(
                file_path=xlsx,
                source_id="test_verified",
                source_url="https://example.org/alerts/sample_alert.xlsx",
            ),
        ],
        register=register,
        config=config,
    )

    assert batch.discovered == 3
    assert batch.accepted == 3
    assert batch.duplicates == 0
    assert batch.quarantined == 0
    assert batch.rejected == 0

    pdf_record = batch.records[0]
    expected_hash = hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert pdf_record.status == IngestionStatus.ACCEPTED.value
    assert pdf_record.sha256_hash == expected_hash
    assert pdf_record.document_id == make_document_id("test_verified", expected_hash)
    assert pdf_record.source_document_id == "REG-2026-01"
    assert pdf_record.publication_date is None
    assert pdf_record.detected_type == "pdf"
    assert pdf_record.mime_type == "application/pdf"
    assert pdf_record.is_synthetic is True
    assert pdf_record.stored_path is not None
    assert pdf_record.metadata_path is not None

    archived = Path(pdf_record.stored_path)
    assert archived.exists()
    assert not (archived.stat().st_mode & stat.S_IWRITE)
    assert os.access(archived, os.W_OK) is False or os.name == "nt"

    sidecar = json.loads(Path(pdf_record.metadata_path).read_text(encoding="utf-8"))
    assert sidecar["document_id"] == pdf_record.document_id
    assert sidecar["source_document_id"] == "REG-2026-01"
    assert sidecar["sha256_hash"] == expected_hash
    assert sidecar["is_synthetic"] is True


def test_duplicate_detection_and_idempotent_rerun(tmp_path: Path) -> None:
    first = tmp_path / "alert_a.pdf"
    renamed_copy = tmp_path / "alert_b_same_bytes.pdf"
    payload = _minimal_pdf(b"Exact duplicate payload")
    first.write_bytes(payload)
    renamed_copy.write_bytes(payload)

    register = _verified_register()
    config = IngestionConfig(storage_root=tmp_path / "store", is_synthetic=True)

    rec1 = ingest_file(
        IngestionRequest(
            file_path=first,
            source_id="test_verified",
            source_url="https://example.org/a.pdf",
        ),
        register,
        config,
    )
    rec2 = ingest_file(
        IngestionRequest(
            file_path=renamed_copy,
            source_id="test_verified",
            source_url="https://example.org/b.pdf",
        ),
        register,
        config,
    )

    assert rec1.status == IngestionStatus.ACCEPTED.value
    assert rec2.status == IngestionStatus.DUPLICATE.value
    assert rec2.duplicate_of_document_id == rec1.document_id
    assert rec2.stored_path is None

    # Idempotent batch rerun records duplicate instead of creating a new file.
    rerun = ingest_files(
        [
            IngestionRequest(
                file_path=first,
                source_id="test_verified",
                source_url="https://example.org/a.pdf",
            )
        ],
        register,
        config,
    )
    assert rerun.accepted == 0
    assert rerun.duplicates == 1


def test_different_files_same_filename_do_not_overwrite(tmp_path: Path) -> None:
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    file_a = dir_a / "alert.pdf"
    file_b = dir_b / "alert.pdf"
    file_a.write_bytes(_minimal_pdf(b"Document version A"))
    file_b.write_bytes(_minimal_pdf(b"Document version B"))

    config = IngestionConfig(storage_root=tmp_path / "store", is_synthetic=True)
    register = _verified_register()
    res = ingest_files(
        [
            IngestionRequest(file_path=file_a, source_id="test_verified", source_url="https://example.org/a.pdf"),
            IngestionRequest(file_path=file_b, source_id="test_verified", source_url="https://example.org/b.pdf"),
        ],
        register,
        config,
    )
    assert res.accepted == 2
    assert res.records[0].document_id != res.records[1].document_id
    assert res.records[0].stored_path != res.records[1].stored_path


def test_failed_and_quarantined_attempts_do_not_block_valid_reingestion(tmp_path: Path) -> None:
    pdf = tmp_path / "cdsco_sample.pdf"
    pdf.write_bytes(_minimal_pdf(b"Retry after failure fixture"))
    file_hash = compute_sha256(pdf)

    register = load_source_register()
    config = IngestionConfig(storage_root=tmp_path / "store", is_synthetic=True)

    # 1. Rejected because permission evidence is missing.
    rejected = ingest_file(
        IngestionRequest(
            file_path=pdf,
            source_id="cdsco_drug_alerts",
            source_url="https://cdsco.gov.in/opencms/opencms/en/Notifications/Alerts/",
        ),
        register,
        config,
    )
    assert rejected.status == IngestionStatus.REJECTED.value
    assert rejected.error_code == IngestionErrorCode.PERMISSION_DENIED.value

    # 2. Simulate an earlier QUARANTINED manifest entry with the exact same hash.
    config.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with config.manifest_path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "status": IngestionStatus.QUARANTINED.value,
                    "sha256_hash": file_hash,
                    "document_id": None,
                }
            )
            + "\n"
        )
    assert file_hash not in load_accepted_hashes(config.manifest_path)

    # 3. Valid re-ingestion with auditable permission evidence succeeds cleanly.
    accepted = ingest_file(
        IngestionRequest(
            file_path=pdf,
            source_id="cdsco_drug_alerts",
            source_url="https://cdsco.gov.in/opencms/opencms/en/Notifications/Alerts/",
            permission_confirmed=True,
            permission_reference="UNIT-TEST-SYNTHETIC-REF-001",
            permission_confirmed_date="2026-12-27",
        ),
        register,
        config,
    )
    assert accepted.status == IngestionStatus.ACCEPTED.value
    assert accepted.sha256_hash == file_hash
    assert accepted.permission_reference == "UNIT-TEST-SYNTHETIC-REF-001"


def test_quarantines_invalid_spoofed_oversized_and_suspicious_files(tmp_path: Path) -> None:
    register = _verified_register()
    config = IngestionConfig(
        storage_root=tmp_path / "store",
        max_file_size_bytes=4096,
        is_synthetic=True,
    )

    bad_ext = tmp_path / "payload.exe"
    bad_ext.write_bytes(b"not allowed")

    spoofed_pdf = tmp_path / "fake.pdf"
    spoofed_pdf.write_text("plain text pretending to be pdf", encoding="utf-8")

    malformed_pdf = tmp_path / "truncated.pdf"
    malformed_pdf.write_bytes(b"%PDF-1.4\n1 0 obj << >> endobj\n")

    suspicious_pdf = tmp_path / "active.pdf"
    suspicious_pdf.write_bytes(_minimal_pdf(b"/JavaScript (app.alert(1))"))

    empty_file = tmp_path / "empty.pdf"
    empty_file.write_bytes(b"")

    oversized = tmp_path / "huge.pdf"
    oversized.write_bytes(_minimal_pdf(b"x" * 5000))

    bad_csv = tmp_path / "corrupt.csv"
    bad_csv.write_bytes(b"a,b\n\x00\xff\xfe\n")

    bad_xlsx = _make_xlsx(tmp_path / "missing_wb.xlsx", missing_workbook=True)
    macro_xlsx = _make_xlsx(tmp_path / "macro.xlsx", include_macro=True)
    zipslip_xlsx = _make_xlsx(tmp_path / "zipslip.xlsx", extra_entry="../escape.xml")

    cases = [
        (bad_ext, IngestionErrorCode.UNSUPPORTED_EXTENSION, True),
        (spoofed_pdf, IngestionErrorCode.INVALID_PDF_SIGNATURE, True),
        (malformed_pdf, IngestionErrorCode.MALFORMED_PDF, True),
        (suspicious_pdf, IngestionErrorCode.SUSPICIOUS_ACTIVE_CONTENT, True),
        (empty_file, IngestionErrorCode.EMPTY_FILE, True),
        (oversized, IngestionErrorCode.FILE_TOO_LARGE, False),
        (bad_csv, IngestionErrorCode.MALFORMED_CSV, True),
        (bad_xlsx, IngestionErrorCode.INVALID_XLSX_CONTAINER, True),
        (macro_xlsx, IngestionErrorCode.SUSPICIOUS_ACTIVE_CONTENT, True),
        (zipslip_xlsx, IngestionErrorCode.SUSPICIOUS_ACTIVE_CONTENT, True),
    ]

    for path, expected_code, expect_copied in cases:
        rec = ingest_file(
            IngestionRequest(
                file_path=path,
                source_id="test_verified",
                source_url=f"https://example.org/{path.name}",
            ),
            register,
            config,
        )
        assert rec.status == IngestionStatus.QUARANTINED.value, path.name
        assert rec.error_code == expected_code.value, path.name
        assert rec.metadata_path is not None and Path(rec.metadata_path).is_file()
        if expect_copied:
            assert rec.stored_path is not None and Path(rec.stored_path).is_file()
        else:
            assert rec.stored_path is None


def test_preserves_ipc_block_and_unknown_source_rejection(tmp_path: Path) -> None:
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(_minimal_pdf())
    register = load_source_register()
    config = IngestionConfig(storage_root=tmp_path / "store", is_synthetic=True)

    ipc_rec = ingest_file(
        IngestionRequest(
            file_path=pdf,
            source_id="ipc_pvpi",
            source_url="https://ipc.gov.in/",
            permission_confirmed=True,
            permission_reference="UNIT-TEST-SYNTHETIC-REF-002",
            permission_confirmed_date="2026-12-27",
        ),
        register,
        config,
    )
    assert ipc_rec.status == IngestionStatus.REJECTED.value
    assert ipc_rec.error_code == IngestionErrorCode.PERMISSION_DENIED.value

    unknown_rec = ingest_file(
        IngestionRequest(
            file_path=pdf,
            source_id="unknown_source",
            source_url="https://example.org/sample.pdf",
        ),
        register,
        config,
    )
    assert unknown_rec.status == IngestionStatus.REJECTED.value
    assert unknown_rec.error_code == IngestionErrorCode.SOURCE_INVALID.value


def test_validate_file_missing_and_invalid_max_size(tmp_path: Path) -> None:
    res = validate_file(tmp_path / "does_not_exist.pdf")
    assert res.valid is False
    assert res.error_code is IngestionErrorCode.FILE_NOT_FOUND

    with pytest.raises(ValueError, match="positive integer"):
        validate_file(tmp_path / "any.pdf", max_file_size_bytes=0)
