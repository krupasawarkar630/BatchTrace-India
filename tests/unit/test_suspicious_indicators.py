"""Unit & integration tests for Milestone 3.2 Suspicious Batch Indicators."""

from __future__ import annotations

from typing import Optional

from backend.core.config import AppMode
from backend.repositories.contracts import BatchSearchItem
from backend.repositories.demo import DemoBatchTraceRepository
from backend.services.bill_verification import (
    BatchMatchEvidence,
    BulkVerificationRow,
    VERIFY_MATCH_FOUND,
    VERIFY_NO_INDEXED_MATCH,
)
from backend.services.camera_scanner import verify_scanned_label
from backend.services.search import SearchService
from backend.services.suspicious_indicators import (
    IND_BATCH_NUMBER_MISMATCH,
    IND_CONFLICTING_BATCH_RECORDS,
    IND_EXPIRY_DATE_INCONSISTENCY,
    IND_MANUFACTURER_MISMATCH,
    IND_MEDICINE_NAME_MISMATCH,
    IND_MISSING_VERIFICATION_EVIDENCE,
    IND_MULTIPLE_INCONSISTENT_RECORDS,
    LEVEL_HIGH_CONCERN,
    LEVEL_INFO,
    LEVEL_REVIEW_REQUIRED,
    evaluate_batch_records,
    evaluate_verification_row,
    summarize_indicator_summaries,
)


def _item(
    bid: str = "br-1",
    *,
    product: str = "Paracetamol 500mg",
    mfg: str = "Synth Pharma",
    batch_orig: str = "SYN-402",
    batch_norm: str = "SYN402",
    expiry: Optional[str] = "2027-12",
    failure: Optional[str] = "Dissolution failure",
    source_url: Optional[str] = "https://example.invalid/doc.pdf",
    doc_id: str = "doc-1",
    page: int = 1,
) -> BatchSearchItem:
    return BatchSearchItem(
        batch_record_id=bid,
        product_name=product,
        batch_number_original=batch_orig,
        batch_number_normalized=batch_norm,
        manufacturer=mfg,
        manufacturing_date="2026-01",
        expiry_date=expiry,
        failure_reason=failure,
        reporting_lab="Synth Lab",
        alert_month="2026-12",
        list_type="NSQ",
        document_id=doc_id,
        original_document_id=doc_id,
        source_id="SYNTH_REG",
        source_url=source_url,
        original_filename="doc.pdf",
        document_title="Synthetic Alert",
        document_agency="Synth Agency",
        page_number=page,
        continued_on_pages=None,
        extraction_status="EXTRACTED",
        original_extracted_row="row",
        content_origin="gold_batch_projection",
        is_synthetic=True,
        data_freshness_at="2026-12-02T10:00:00Z",
        match_rank=0,
    )


def test_no_false_warnings_when_values_match_and_evidence_complete() -> None:
    item = _item()
    summary = evaluate_batch_records(
        [item],
        submitted_medicine_name="Paracetamol 500mg",
        submitted_manufacturer="Synth Pharma",
        submitted_batch_number="SYN-402",
        submitted_expiry_date="12/2027",
    )
    assert summary.indicators == ()
    assert summary.highest_level == LEVEL_INFO
    assert summary.summary_label == "No Discrepancies Detected"
    assert "counterfeit" in summary.safety_disclaimer.lower()
    assert "not proof of counterfeit" in summary.safety_disclaimer.lower()


def test_all_mismatch_and_inconsistency_indicators_and_severity_levels() -> None:
    # 1. Partial/mismatch batch + medicine + manufacturer + expiry inconsistency + incomplete evidence
    item = _item(
        product="Amoxicillin 500mg",
        mfg="Apex Pharma",
        batch_orig="SYN-4020",
        batch_norm="SYN4020",
        expiry="2028-06",
        source_url=None,
    )
    summary = evaluate_batch_records(
        [item],
        submitted_medicine_name="Paracetamol 500mg",
        submitted_manufacturer="Synth Pharma",
        submitted_batch_number="SYN-402",
        submitted_expiry_date="2027-12",
    )
    types = {i.indicator_type for i in summary.indicators}
    assert IND_BATCH_NUMBER_MISMATCH in types
    assert IND_MEDICINE_NAME_MISMATCH in types
    assert IND_MANUFACTURER_MISMATCH in types
    assert IND_EXPIRY_DATE_INCONSISTENCY in types
    assert IND_MISSING_VERIFICATION_EVIDENCE in types
    assert summary.highest_level == LEVEL_HIGH_CONCERN
    assert summary.high_concern_count == 3
    assert summary.review_required_count == 1
    assert summary.info_count == 1
    assert "not proof" in summary.safety_disclaimer.lower()

    # 2. Expiry-only inconsistency -> REVIEW_REQUIRED
    exp_only = evaluate_batch_records(
        [_item(expiry="2028-06")],
        submitted_medicine_name="Paracetamol 500mg",
        submitted_manufacturer="Synth Pharma",
        submitted_batch_number="SYN-402",
        submitted_expiry_date="2027-12",
    )
    assert exp_only.highest_level == LEVEL_REVIEW_REQUIRED
    assert exp_only.summary_label == "Needs Review"


def test_conflicting_and_inconsistent_multiple_records_for_same_batch() -> None:
    m1 = _item("b1", product="Paracetamol 500mg", mfg="Synth Pharma", expiry="2027-12", failure="Reason A", doc_id="d1", page=1)
    m2 = _item("b2", product="Ibuprofen 400mg", mfg="Other Pharma", expiry="2028-01", failure="Reason B", doc_id="d2", page=3)
    summary = evaluate_batch_records([m1, m2])
    types = {i.indicator_type for i in summary.indicators}
    assert IND_CONFLICTING_BATCH_RECORDS in types
    assert IND_MULTIPLE_INCONSISTENT_RECORDS in types
    assert summary.highest_level == LEVEL_HIGH_CONCERN


def test_missing_evidence_and_bill_and_camera_integration() -> None:
    no_match_row = BulkVerificationRow(
        entry_id="e1",
        page_number=1,
        medicine_name="Some Med",
        batch_number_original="ZZZ-999",
        batch_number_normalized="ZZZ999",
        manufacturer="Some Mfg",
        expiry_date=None,
        match_status=VERIFY_NO_INDEXED_MATCH,
        match_count=0,
        matches=(),
        medicine_name_mismatch=False,
        manufacturer_mismatch=False,
        missing_information=(),
        recommended_next_step="Verify officially.",
    )
    s_none = evaluate_verification_row(no_match_row)
    assert s_none.highest_level == LEVEL_INFO
    assert s_none.indicators[0].indicator_type == IND_MISSING_VERIFICATION_EVIDENCE

    # Camera scan integration -> evaluate_verification_row -> summarize_indicator_summaries
    demo_repo = DemoBatchTraceRepository()
    search_svc = SearchService(demo_repo, data_mode=AppMode.DEMO)
    sample = demo_repo.search_batches("SYN").items[0]
    v_res = verify_scanned_label(
        medicine_name="Wrong Medicine Name",
        batch_number=sample.batch_number_original,
        manufacturer=sample.manufacturer,
        expiry_date="2027-12",
        raw_ocr_text="ocr",
        ocr_confidence=0.9,
        search_service=search_svc,
        confirmed=True,
    )
    row_sum = evaluate_verification_row(v_res.rows[0])
    agg = summarize_indicator_summaries([s_none, row_sum])
    assert agg.highest_level == LEVEL_HIGH_CONCERN
    assert any(i.indicator_type == IND_MEDICINE_NAME_MISMATCH for i in agg.indicators)
