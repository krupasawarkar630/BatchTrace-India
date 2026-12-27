"""Unit tests for Prompt 9 canonical models, normalization, and batch matching.

Uses synthetic unit-test data only — never represents test values as real
regulatory records.
"""

from __future__ import annotations

import pytest

from backend.core.models import (
    BatchModelRecord,
    ModelValidationError,
    batch_from_extracted,
    make_page_id,
    match_batch_records,
    normalize_document_metadata,
    page_from_extraction,
    validate_batch_uniqueness,
    validate_document_uniqueness,
    validate_page_uniqueness,
)
from backend.core.normalization import (
    normalize_alert_month,
    normalize_batch_number,
    normalize_date,
    normalize_whitespace,
)
from ingestion.batch_extractor import BatchRecord as ExtractedBatchRecord
from ingestion.pdf_extractor import PageExtractionRecord

_SAMPLE_HASH = "a" * 64


def _make_batch_model(
    *,
    batch_record_id: str,
    batch_orig: str,
    manufacturer: str,
    product_name: str = "Synthetic Drug",
    document_id: str = "doc_test_1",
    page_number: int = 1,
) -> BatchModelRecord:
    return BatchModelRecord(
        batch_record_id=batch_record_id,
        product_name=product_name,
        batch_number_original=batch_orig,
        batch_number_normalized=normalize_batch_number(batch_orig),
        manufacturer=manufacturer,
        manufacturing_date="2026-01",
        expiry_date="2027-12",
        failure_reason="Assay",
        reporting_lab="Test Lab",
        alert_month="2026-12",
        list_type="SYNTHETIC_FIXTURE",
        document_id=document_id,
        page_number=page_number,
        extraction_status="ACCEPTED",
        original_extracted_row=f"{product_name} | {batch_orig} | {manufacturer}",
        created_at="2026-12-27T10:00:00+00:00",
        updated_at="2026-12-27T10:00:00+00:00",
        is_synthetic=True,
    )


def test_normalize_date_handles_unambiguous_ambiguous_and_invalid() -> None:
    assert normalize_date(None).normalized is None
    assert normalize_date("   ").normalized is None

    assert normalize_date("2026-12-27").normalized == "2026-12-27"
    assert normalize_date("2026/12/27").normalized == "2026-12-27"
    assert normalize_date("15-Aug-2026").normalized == "2026-08-15"
    assert normalize_date("15 August 2026").normalized == "2026-08-15"
    assert normalize_date("25/12/2026").normalized == "2026-12-25"
    assert normalize_date("25-12-2026").normalized == "2026-12-25"
    assert normalize_date("12/25/2026").normalized == "2026-12-25"
    assert normalize_date("12-25-2026").normalized == "2026-12-25"
    assert normalize_date("2026-05").normalized == "2026-05"
    assert normalize_date("05/2026").normalized == "2026-05"
    assert normalize_date("Dec 2026").normalized == "2026-12"

    # Ambiguous DD/MM vs MM/DD must NOT guess.
    amb = normalize_date("03/04/2026")
    assert amb.normalized is None
    assert amb.original == "03/04/2026"
    assert amb.parse_error is not None and "Ambiguous" in amb.parse_error

    # Invalid calendar dates / bad month / unknown text record parse errors.
    for bad in ("2026-02-30", "31/02/2026", "02/31/2026", "25/25/2026", "13/2026", "not-a-date", "2026-13"):
        res = normalize_date(bad)
        assert res.normalized is None, bad
        assert res.original == bad
        assert res.parse_error is not None

    assert normalize_alert_month("2026-12-15").normalized == "2026-12"
    assert normalize_alert_month("Dec 2026").normalized == "2026-12"
    assert normalize_whitespace("  foo \n\t  bar  ") == "foo bar"
    assert normalize_whitespace("   ") is None


def test_document_normalization_preserves_nulls_and_bad_date_error() -> None:
    doc = normalize_document_metadata(
        document_id="doc_test_001",
        source_document_id="REG-NOTICE-7",
        source_id="test_source",
        source_url="https://example.org/notice.pdf",
        retrieved_at="2026-12-27T10:00:00+00:00",
        original_filename="notice.pdf",
        file_hash=_SAMPLE_HASH,
        file_type="pdf",
        extraction_status="EXTRACTED",
        document_status="ACCEPTED",
        title=None,
        agency=None,
        category=None,
        publication_date="03/04/2026",  # ambiguous -> not guessed
        is_synthetic=True,
    )
    assert doc.title is None
    assert doc.agency is None
    assert doc.category is None
    assert doc.publication_date is None
    assert doc.publication_date_original == "03/04/2026"
    assert doc.publication_date_parse_error is not None
    assert doc.source_document_id == "REG-NOTICE-7"
    assert doc.is_synthetic is True

    with pytest.raises(ModelValidationError, match="SHA-256"):
        normalize_document_metadata(
            document_id="doc_bad_hash",
            source_id="test_source",
            source_url="https://example.org/notice.pdf",
            retrieved_at="2026-12-27T10:00:00+00:00",
            original_filename="notice.pdf",
            file_hash="not-a-sha256",
            file_type="pdf",
            extraction_status="EXTRACTED",
            document_status="ACCEPTED",
        )

    with pytest.raises(ModelValidationError, match="http:// or https://"):
        normalize_document_metadata(
            document_id="doc_bad_url",
            source_id="test_source",
            source_url="ftp://example.org/notice.pdf",
            retrieved_at="2026-12-27T10:00:00+00:00",
            original_filename="notice.pdf",
            file_hash=_SAMPLE_HASH,
            file_type="pdf",
            extraction_status="EXTRACTED",
            document_status="ACCEPTED",
        )


def test_bridges_from_prompt_8_and_prompt_8b_preserve_provenance() -> None:
    raw_page = PageExtractionRecord(
        page_id=None,
        document_id="doc_bridge_1",
        page_number=2,
        extracted_text="Synthetic machine-extracted page text.",
        char_count=34,
        extraction_status="EXTRACTED",
        content_origin="machine_extracted_text",
        parser_name="pypdf",
        parser_version="6.21.4",
        extracted_at="2026-12-27T10:00:00+00:00",
    )
    page = page_from_extraction(raw_page, is_synthetic=True)
    assert page.page_id == make_page_id("doc_bridge_1", 2)
    assert page.document_id == "doc_bridge_1"
    assert page.page_number == 2
    assert page.content_origin == "machine_extracted_text"
    assert page.is_synthetic is True

    raw_batch = ExtractedBatchRecord(
        batch_record_id="batch_abc123",
        product_name="Synthetic  Tablet\n500mg",
        batch_number_original="AB-12/34",
        batch_number_normalized=None,  # derived safely by bridge
        manufacturing_date="01/2026",
        expiry_date="bad-expiry",
        manufacturer="Example Mfg Pvt Ltd",
        failure_reason="Assay",
        reporting_lab="Test Lab",
        alert_month="Dec 2026",
        list_type="SYNTHETIC_NSQ",
        document_id="doc_bridge_1",
        page_number=2,
        continued_on_pages=(3,),
        extraction_status="ACCEPTED",
        quarantine_reason=None,
        raw_row_text="Synthetic Tablet 500mg | AB-12/34 | Example Mfg Pvt Ltd",
        content_origin="machine_extracted_table",
        parser_name="pdfplumber",
        parser_version="0.11.11",
        extracted_at="2026-12-27T10:00:00+00:00",
        is_synthetic=True,
    )
    batch = batch_from_extracted(raw_batch)
    assert batch.product_name == "Synthetic Tablet 500mg"
    assert batch.batch_number_original == "AB-12/34"
    assert batch.batch_number_normalized == "AB1234"
    assert batch.manufacturing_date == "2026-01"
    assert batch.manufacturing_date_original == "01/2026"
    assert batch.expiry_date is None
    assert batch.expiry_date_original == "bad-expiry"
    assert batch.expiry_date_parse_error is not None
    assert batch.alert_month == "2026-12"
    assert batch.continued_on_pages == (3,)
    assert batch.original_extracted_row == raw_batch.raw_row_text
    assert batch.page_number == 2
    assert batch.is_synthetic is True


def test_uniqueness_constraints_allow_shared_batch_across_manufacturers() -> None:
    d1 = normalize_document_metadata(
        document_id="doc_1",
        source_id="src",
        source_url="https://example.org/1.pdf",
        retrieved_at="2026-12-27T10:00:00+00:00",
        original_filename="1.pdf",
        file_hash=_SAMPLE_HASH,
        file_type="pdf",
        extraction_status="EXTRACTED",
        document_status="ACCEPTED",
    )
    validate_document_uniqueness([d1])
    with pytest.raises(ModelValidationError, match="Duplicate document_id"):
        validate_document_uniqueness([d1, d1])

    p1 = page_from_extraction(
        PageExtractionRecord(
            page_id="doc_1_p0001",
            document_id="doc_1",
            page_number=1,
            extracted_text="text",
            char_count=4,
            extraction_status="EXTRACTED",
            content_origin="machine_extracted_text",
            parser_name="pypdf",
            parser_version="6.21.4",
            extracted_at="2026-12-27T10:00:00+00:00",
        )
    )
    validate_page_uniqueness([p1])
    with pytest.raises(ModelValidationError, match="Duplicate page_id"):
        validate_page_uniqueness([p1, p1])

    b1 = _make_batch_model(batch_record_id="br_1", batch_orig="SHARED-99", manufacturer="Mfg Alpha")
    b2 = _make_batch_model(batch_record_id="br_2", batch_orig="shared 99", manufacturer="Mfg Beta")
    validate_batch_uniqueness([b1, b2])  # allowed!
    with pytest.raises(ModelValidationError, match="Duplicate batch_record_id"):
        validate_batch_uniqueness([b1, b1])


def test_match_batch_records_exact_first_then_partial_deterministic() -> None:
    exact_b = _make_batch_model(batch_record_id="b1", batch_orig="AB-12", manufacturer="Zebra Mfg")
    exact_a = _make_batch_model(batch_record_id="b2", batch_orig="ab 12", manufacturer="Alpha Mfg")
    partial_1 = _make_batch_model(batch_record_id="b3", batch_orig="AB-1234", manufacturer="Alpha Mfg")
    partial_2 = _make_batch_model(batch_record_id="b4", batch_orig="XX-AB12-Y", manufacturer="Beta Mfg")

    hits = match_batch_records("ab-12", [partial_2, exact_b, partial_1, exact_a])
    assert [r.batch_record_id for r in hits] == ["b2", "b1", "b3", "b4"]
    assert match_batch_records("N/A", [exact_a]) == []
    assert match_batch_records("   ", [exact_a]) == []
