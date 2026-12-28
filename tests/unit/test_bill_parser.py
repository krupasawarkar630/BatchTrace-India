"""Unit tests for Milestone 2B.1 hybrid medicine-bill line-item parser."""

from __future__ import annotations

import json
from typing import Optional
from urllib.error import URLError

import pytest

from backend.services.bill_parser import (
    AI_STATUS_APPLIED,
    AI_STATUS_NOT_NEEDED,
    AI_STATUS_UNAVAILABLE,
    MAX_BILL_LINE_ITEMS,
    METHOD_LOCAL_AI_ASSISTED,
    METHOD_RULE_BASED,
    OllamaBillFallbackAdapter,
    parse_bill_extraction_result,
)
from backend.services.bill_upload import (
    BillExtractionResult,
    BillPageExtraction,
    STATUS_EMPTY,
    STATUS_EXTRACTED,
    STATUS_OCR_COMPLETED,
)


def _make_bill_result(pages_text: list[tuple[int, str, Optional[float]]]) -> BillExtractionResult:
    pages = tuple(
        BillPageExtraction(
            page_number=pnum,
            extracted_text=txt,
            char_count=len(txt),
            extraction_status=STATUS_OCR_COMPLETED if conf is not None else STATUS_EXTRACTED,
            extraction_method="local_ocr" if conf is not None else "digital_pdf",
            confidence_score=conf,
        )
        for pnum, txt, conf in pages_text
    )
    return BillExtractionResult(
        filename="synthetic_bill.pdf",
        file_type="pdf",
        file_size_bytes=2048,
        sha256_hash="a" * 64,
        extraction_status=STATUS_EXTRACTED,
        extraction_method="digital_pdf",
        page_count=len(pages),
        pages=pages,
        ocr_available=True,
    )


def test_rule_based_clearly_labeled_multiple_entries_and_pages() -> None:
    bill = _make_bill_result(
        [
            (
                1,
                "\n".join(
                    [
                        "1. Paracetamol 500mg Tab Batch No: SYN-402 Exp: 12/2027 Qty: 2 strips Mfg: Synth Pharma",
                        "2. Amoxicillin 250mg Cap B.No: LOT-88A Expiry: 2028-05 Quantity: 10 caps Mfr: Apex Synth Labs",
                    ]
                ),
                None,
            ),
            (
                2,
                "3. Azithromycin 500mg Tab Lot: AZ-901 Exp: 09/2027 Qty: 5 tabs Mfg: Meridian Synth",
                None,
            ),
        ]
    )
    res = parse_bill_extraction_result(bill)
    assert res.ai_fallback_status == AI_STATUS_NOT_NEEDED
    assert res.truncated_count == 0
    assert len(res.entries) == 3

    e1, e2, e3 = res.entries
    assert e1.page_number == 1
    assert e1.medicine_name == "Paracetamol 500mg Tab"
    assert e1.batch_number == "SYN-402"
    assert e1.batch_number_normalized == "SYN402"
    assert e1.expiry_date_normalized == "2027-12"
    assert e1.quantity == "2 strips"
    assert e1.manufacturer == "Synth Pharma"
    assert e1.extraction_method == METHOD_RULE_BASED
    assert "batch_number" in e1.field_evidence

    assert e2.batch_number == "LOT-88A"
    assert e2.expiry_date_normalized == "2028-05"
    assert e2.manufacturer == "Apex Synth Labs"

    assert e3.page_number == 2
    assert e3.batch_number == "AZ-901"


def test_missing_batch_and_ambiguous_expiry_preserve_uncertainty() -> None:
    bill = _make_bill_result(
        [
            (
                1,
                "Cetirizine 10mg Tab Exp: 03/04/2027 Qty: 1 strip",
                None,
            )
        ]
    )
    res = parse_bill_extraction_result(bill)
    assert len(res.entries) == 1
    item = res.entries[0]
    assert item.batch_number is None
    assert "MISSING_BATCH_NUMBER" in item.uncertainty_flags
    assert item.expiry_date == "03/04/2027"
    assert item.expiry_date_normalized is None
    assert "AMBIGUOUS_EXPIRY_DATE" in item.uncertainty_flags


def test_filters_invoice_totals_gst_address_and_phone() -> None:
    bill = _make_bill_result(
        [
            (
                1,
                "\n".join(
                    [
                        "Synthetic Care Pharmacy",
                        "Address: 12 Example Road, PIN 400001",
                        "Phone: +91 99999 00000",
                        "GSTIN: 27SYNTH0000A1Z5",
                        "Invoice No: INV-2026-001",
                        "Paracetamol 500mg Tab Batch: SYN-100 Exp: 11/2027 Qty: 1",
                        "CGST 6% Rs 12.00",
                        "Grand Total: Rs 212.00",
                    ]
                ),
                None,
            )
        ]
    )
    res = parse_bill_extraction_result(bill)
    assert len(res.entries) == 1
    assert res.entries[0].batch_number == "SYN-100"


def test_max_50_entries_and_truncated_count() -> None:
    lines = [
        f"{i}. SynthMed {i} 500mg Tab Batch: SYN-{i:03d} Exp: 12/2027 Qty: 1"
        for i in range(1, 58)
    ]
    bill = _make_bill_result([(1, "\n".join(lines), None)])
    res = parse_bill_extraction_result(bill)
    assert len(res.entries) == MAX_BILL_LINE_ITEMS
    assert res.total_candidates_detected == 57
    assert res.truncated_count == 7


def test_empty_and_low_ocr_confidence_input() -> None:
    empty_bill = BillExtractionResult(
        filename="empty.pdf",
        file_type="pdf",
        file_size_bytes=100,
        sha256_hash="b" * 64,
        extraction_status=STATUS_EMPTY,
        extraction_method="none",
        page_count=1,
        pages=(
            BillPageExtraction(
                page_number=1,
                extracted_text="",
                char_count=0,
                extraction_status=STATUS_EMPTY,
                extraction_method="none",
            ),
        ),
        ocr_available=True,
    )
    res_empty = parse_bill_extraction_result(empty_bill)
    assert res_empty.entries == ()
    assert res_empty.ai_fallback_status == AI_STATUS_NOT_NEEDED

    low_ocr_bill = _make_bill_result([
        (1, "Amoxicillin 500mg Cap Batch: OCR-77", 0.52),
    ])
    res_low = parse_bill_extraction_result(low_ocr_bill)
    assert len(res_low.entries) == 1
    assert "LOW_OCR_CONFIDENCE" in res_low.entries[0].uncertainty_flags


def test_ollama_unavailable_timeout_and_invalid_json_fall_back_safely() -> None:
    bill = _make_bill_result([(1, "Ibuprofen 400mg Tab Qty: 10 tabs", None)])
    orig_text = bill.pages[0].extracted_text

    # 1. Endpoint must be localhost-only
    with pytest.raises(ValueError):
        OllamaBillFallbackAdapter(endpoint="https://cloud-llm.example.invalid/api")

    # 2. Unavailable / URLError
    unavail = OllamaBillFallbackAdapter(
        transport_fn=lambda _ep, _p, _t: (_ for _ in ()).throw(URLError("connection refused"))
    )
    res_unavail = parse_bill_extraction_result(bill, enable_ai_fallback=True, ai_adapter=unavail)
    assert res_unavail.ai_fallback_status == AI_STATUS_UNAVAILABLE
    assert len(res_unavail.entries) == 1
    assert res_unavail.entries[0].batch_number is None

    # 3. Timeout
    timeout_adapter = OllamaBillFallbackAdapter(
        transport_fn=lambda _ep, _p, _t: (_ for _ in ()).throw(TimeoutError("timed out"))
    )
    res_to = parse_bill_extraction_result(bill, enable_ai_fallback=True, ai_adapter=timeout_adapter)
    assert res_to.ai_fallback_status == AI_STATUS_UNAVAILABLE

    # 4. Invalid JSON
    bad_json = OllamaBillFallbackAdapter(
        transport_fn=lambda _ep, _p, _t: {"response": "{not valid json"}
    )
    res_bad = parse_bill_extraction_result(bill, enable_ai_fallback=True, ai_adapter=bad_json)
    assert res_bad.ai_fallback_status == AI_STATUS_UNAVAILABLE
    assert bill.pages[0].extracted_text == orig_text


def test_ai_hallucinations_and_cross_page_evidence_rejected_while_grounded_accepted() -> None:
    bill = _make_bill_result(
        [
            (1, "Metformin 500mg Tab Code BX-9910 By Nova Synth", None),
            (2, "Atorvastatin 10mg Tab Lot: AT-200 Mfg: PageTwo Pharma", None),
        ]
    )

    def _mock_transport(_ep: str, payload: dict, _t: float) -> dict:
        prompt = payload["prompt"]
        if "Metformin" in prompt:
            # Grounded batch_number & manufacturer from page 1, PLUS hallucinated expiry & cross-page mfg
            return {
                "response": json.dumps(
                    {
                        "batch_number": {"value": "BX-9910", "evidence": "Code BX-9910"},
                        "manufacturer": {"value": "Nova Synth", "evidence": "By Nova Synth"},
                        "expiry_date": {"value": "12/2028", "evidence": "Exp 12/2028"},  # hallucinated!
                        "quantity": {"value": "10", "evidence": "Lot: AT-200"},  # cross-page!
                    }
                )
            }
        return {"response": json.dumps({})}

    adapter = OllamaBillFallbackAdapter(transport_fn=_mock_transport)
    res = parse_bill_extraction_result(bill, enable_ai_fallback=True, ai_adapter=adapter)
    assert res.ai_fallback_status == AI_STATUS_APPLIED

    p1 = res.entries[0]
    assert p1.extraction_method == METHOD_LOCAL_AI_ASSISTED
    assert p1.batch_number == "BX-9910"
    assert p1.batch_number_normalized == "BX9910"
    assert p1.manufacturer == "Nova Synth"
    assert p1.expiry_date is None  # hallucinated value rejected!
    assert p1.quantity is None  # cross-page evidence rejected!
    assert p1.field_evidence["batch_number"].source == METHOD_LOCAL_AI_ASSISTED

    # Original BillExtractionResult remains completely unmutated.
    assert bill.pages[0].extracted_text == "Metformin 500mg Tab Code BX-9910 By Nova Synth"


def test_audit_cleanup_grounding_boundaries_expiry_mkd_by_and_limits() -> None:
    # 1. Expiry followed by Mkd By / Mfd By does not leak manufacturer into expiry.
    bill_mkd = _make_bill_result(
        [(1, "Cefixime 200mg Tab Batch: CF-123 Exp: 12/2027 Mkd By: Synth Pharma", None)]
    )
    res_mkd = parse_bill_extraction_result(bill_mkd)
    assert len(res_mkd.entries) == 1
    assert res_mkd.entries[0].expiry_date == "12/2027"
    assert res_mkd.entries[0].expiry_date_normalized == "2027-12"
    assert res_mkd.entries[0].manufacturer == "Synth Pharma"

    # 2. Partial substring AI suggestions ("1" in "pack 10", "A" in "Amoxicillin") are rejected,
    #    while complete batch token ("BX-42B") is accepted.
    bill_sub = _make_bill_result([(1, "Amoxicillin 500mg pack 10 Code BX-42B", None)])

    def _sub_transport(_ep: str, _p: dict, _t: float) -> dict:
        return {
            "response": json.dumps(
                {
                    "quantity": {"value": "1", "evidence": "pack 10"},
                    "batch_number": {"value": "A", "evidence": "Amoxicillin 500mg"},
                }
            )
        }

    res_sub = parse_bill_extraction_result(
        bill_sub,
        enable_ai_fallback=True,
        ai_adapter=OllamaBillFallbackAdapter(transport_fn=_sub_transport),
    )
    assert res_sub.entries[0].quantity is None
    assert res_sub.entries[0].batch_number is None

    def _complete_batch_transport(_ep: str, _p: dict, _t: float) -> dict:
        return {
            "response": json.dumps(
                {"batch_number": {"value": "BX-42B", "evidence": "Code BX-42B"}}
            )
        }

    res_ok = parse_bill_extraction_result(
        bill_sub,
        enable_ai_fallback=True,
        ai_adapter=OllamaBillFallbackAdapter(transport_fn=_complete_batch_transport),
    )
    assert res_ok.entries[0].batch_number == "BX-42B"
    assert res_ok.entries[0].batch_number_normalized == "BX42B"

    # 3. max_items <= 0 or > 50 raises ValueError.
    with pytest.raises(ValueError):
        parse_bill_extraction_result(bill_mkd, max_items=0)
    with pytest.raises(ValueError):
        parse_bill_extraction_result(bill_mkd, max_items=51)

    # 4. AI enabled when all fields already populated returns AI_STATUS_NOT_NEEDED.
    bill_complete = _make_bill_result(
        [(1, "Paracetamol 500mg Tab Batch: SYN-402 Exp: 12/2027 Qty: 2 strips Mfg: Synth", None)]
    )
    res_complete = parse_bill_extraction_result(
        bill_complete,
        enable_ai_fallback=True,
        ai_adapter=OllamaBillFallbackAdapter(
            transport_fn=lambda _ep, _p, _t: (_ for _ in ()).throw(AssertionError("Should not call AI"))
        ),
    )
    assert res_complete.ai_fallback_status == AI_STATUS_NOT_NEEDED
