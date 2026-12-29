"""Synthetic-fixture unit & UI tests for Milestone 2A bill upload and local RapidOCR."""

from __future__ import annotations

import io
from typing import Optional

from PIL import Image, ImageDraw
import pypdf
import pytest

from backend.services.bill_upload import (
    BillExtractionConfig,
    BillExtractionResult,
    BillPageExtraction,
    LocalRapidOcrAdapter,
    MAX_BILL_UPLOAD_BYTES,
    STATUS_CORRUPTED,
    STATUS_EMPTY,
    STATUS_ENCRYPTED,
    STATUS_ERROR,
    STATUS_EXTRACTED,
    STATUS_OCR_COMPLETED,
    STATUS_OCR_UNAVAILABLE,
    STATUS_PARTIAL,
    extract_bill_from_bytes,
    validate_bill_upload,
)


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _make_pdf_bytes(page_texts: list[Optional[str]]) -> bytes:
    """Build a minimal valid in-memory PDF 1.4 with optional text per page."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    add_obj(b"")  # 1: catalog
    add_obj(b"")  # 2: pages
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids: list[int] = []
    for text in page_texts:
        if text is None:
            content = b""
        else:
            esc = _escape_pdf_text(text).encode("latin-1")
            content = b"BT /F1 12 Tf 72 720 Td (" + esc + b") Tj ET"
        stream_id = add_obj(
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream"
        )
        pid = add_obj(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {stream_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(pid)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for idx, body in enumerate(objects, start=1):
        offsets.append(buf.tell())
        buf.write(f"{idx} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return buf.getvalue()


def _make_image_bytes(fmt: str = "PNG", text: Optional[str] = None, size: tuple[int, int] = (420, 90)) -> bytes:
    img = Image.new("RGB", size, "white")
    if text:
        draw = ImageDraw.Draw(img)
        draw.text((20, 30), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Upload validation tests
# ---------------------------------------------------------------------------


def test_validate_bill_upload_accepts_valid_pdf_png_and_jpeg() -> None:
    pdf_res = validate_bill_upload("bill.pdf", _make_pdf_bytes(["Synthetic Pharmacy Bill"]))
    png_res = validate_bill_upload("bill.png", _make_image_bytes("PNG"))
    jpg_res = validate_bill_upload("bill.jpg", _make_image_bytes("JPEG"))
    jpeg_res = validate_bill_upload("bill.jpeg", _make_image_bytes("JPEG"))

    assert pdf_res.valid and pdf_res.detected_type == "pdf" and pdf_res.sha256_hash
    assert png_res.valid and png_res.detected_type == "png"
    assert jpg_res.valid and jpg_res.detected_type == "jpeg"
    assert jpeg_res.valid and jpeg_res.detected_type == "jpeg"


def test_validate_bill_upload_rejects_empty_oversize_and_bad_extensions() -> None:
    assert validate_bill_upload("empty.pdf", b"").error_code == "EMPTY_FILE"
    assert validate_bill_upload("notes.txt", b"hello").error_code == "UNSUPPORTED_EXTENSION"
    assert validate_bill_upload("../evil.pdf", b"%PDF-1.4").error_code == "INVALID_FILENAME"

    oversize = b"%PDF-1.4" + (b"0" * MAX_BILL_UPLOAD_BYTES)
    res_big = validate_bill_upload("huge.pdf", oversize)
    assert not res_big.valid and res_big.error_code == "FILE_TOO_LARGE"


def test_validate_bill_upload_rejects_signature_mismatch_corrupt_and_active_pdf() -> None:
    png_bytes = _make_image_bytes("PNG")
    pdf_bytes = _make_pdf_bytes(["Synthetic text"])

    assert validate_bill_upload("fake.pdf", png_bytes).error_code == "SIGNATURE_MISMATCH"
    assert validate_bill_upload("fake.png", pdf_bytes).error_code == "SIGNATURE_MISMATCH"
    assert validate_bill_upload("corrupt.pdf", b"%PDF-1.4\ngarbage").error_code == STATUS_CORRUPTED
    assert validate_bill_upload("corrupt.png", b"\x89PNG\r\n\x1a\nbad").error_code == "INVALID_IMAGE"

    active_pdf = pdf_bytes + b"\n% /JavaScript (alert(1))"
    assert validate_bill_upload("js.pdf", active_pdf).error_code == "SUSPICIOUS_ACTIVE_CONTENT"
    for token in (b"/OpenAction", b"/AA", b"/RichMedia"):
        flagged = pdf_bytes + b"\n% " + token + b" <<"
        assert validate_bill_upload("active.pdf", flagged).error_code == "SUSPICIOUS_ACTIVE_CONTENT"


def test_validate_bill_upload_handles_decompression_bomb_and_dimensions() -> None:
    big_png = _make_image_bytes("PNG", size=(200, 200))
    tight_cfg = BillExtractionConfig(max_image_pixels=10_000, max_image_dimension=150)
    res = validate_bill_upload("large_dim.png", big_png, config=tight_cfg)
    assert not res.valid
    assert res.error_code in ("IMAGE_TOO_LARGE", "DECOMPRESSION_BOMB")

    bomb_cfg = BillExtractionConfig(max_image_pixels=5_000, max_image_dimension=1000)
    res_bomb = validate_bill_upload("bomb.png", big_png, config=bomb_cfg)
    assert not res_bomb.valid
    assert res_bomb.error_code in ("DECOMPRESSION_BOMB", "IMAGE_TOO_LARGE")


# ---------------------------------------------------------------------------
# Extraction & RapidOCR adapter tests
# ---------------------------------------------------------------------------


def test_extract_digital_pdf_preserves_pages_and_handles_encrypted_pdf() -> None:
    pdf_bytes = _make_pdf_bytes(
        [
            "Synthetic Medicine A Batch SYN-101 Qty 2",
            "Page Two Synthetic Pharmacy Bill Details",
        ]
    )
    res = extract_bill_from_bytes("digital_bill.pdf", pdf_bytes)
    assert res.extraction_status == STATUS_EXTRACTED
    assert res.extraction_method == "digital_pdf"
    assert res.page_count == 2
    assert res.pages[0].page_number == 1
    assert "SYN-101" in res.pages[0].extracted_text

    # Encrypted PDF
    writer = pypdf.PdfWriter()
    writer.append(io.BytesIO(pdf_bytes))
    writer.encrypt("synthetic-pass")
    enc_buf = io.BytesIO()
    writer.write(enc_buf)
    enc_res = extract_bill_from_bytes("locked.pdf", enc_buf.getvalue())
    assert enc_res.extraction_status == STATUS_ENCRYPTED


def test_extract_scanned_pdf_and_image_with_mocked_ocr_and_failures() -> None:
    class _FakeEngine:
        def __call__(self, arr):
            return (
                [
                    ([[0, 0], [10, 0], [10, 10], [0, 10]], "PARACETAMOL 500MG", 0.95),
                    ([[0, 12], [10, 12], [10, 22], [0, 22]], "BATCH SYN-402", 0.91),
                ],
                [0.1],
            )

    adapter = LocalRapidOcrAdapter(engine_factory=_FakeEngine)
    png_bytes = _make_image_bytes("PNG")
    img_res = extract_bill_from_bytes("bill.png", png_bytes, ocr_adapter=adapter)
    assert img_res.extraction_status == STATUS_OCR_COMPLETED
    assert img_res.extraction_method == "local_ocr"
    assert img_res.average_confidence == 0.93
    assert "BATCH SYN-402" in img_res.pages[0].extracted_text

    # Scanned PDF (blank digital layer) + mocked renderer
    scanned_pdf = _make_pdf_bytes([None, None])
    renderer_calls: list[int] = []

    def _fake_renderer(_data: bytes, page_idx: int, _scale: float) -> Image.Image:
        renderer_calls.append(page_idx)
        if page_idx == 1:
            raise RuntimeError("Simulated page render failure")
        return Image.new("RGB", (100, 40), "white")

    pdf_res = extract_bill_from_bytes(
        "scanned.pdf",
        scanned_pdf,
        ocr_adapter=adapter,
        pdf_page_renderer=_fake_renderer,
    )
    assert renderer_calls == [0, 1]
    assert pdf_res.extraction_status == STATUS_PARTIAL
    assert pdf_res.pages[0].extraction_status == STATUS_OCR_COMPLETED
    assert pdf_res.pages[1].extraction_status == STATUS_ERROR

    # OCR unavailable / init failure
    broken_adapter = LocalRapidOcrAdapter(
        engine_factory=lambda: (_ for _ in ()).throw(ImportError("rapidocr missing"))
    )
    unavail_img = extract_bill_from_bytes("bill.png", png_bytes, ocr_adapter=broken_adapter)
    assert unavail_img.extraction_status == STATUS_OCR_UNAVAILABLE
    unavail_pdf = extract_bill_from_bytes("scanned.pdf", _make_pdf_bytes([None]), ocr_adapter=broken_adapter)
    assert unavail_pdf.extraction_status == STATUS_OCR_UNAVAILABLE

    # Empty OCR output on blank image
    empty_adapter = LocalRapidOcrAdapter(engine_factory=lambda: (lambda _arr: ([], [0.01])))
    empty_res = extract_bill_from_bytes("blank.png", png_bytes, ocr_adapter=empty_adapter)
    assert empty_res.extraction_status == STATUS_EMPTY


def test_real_rapidocr_smoke_inference_on_synthetic_image() -> None:
    pytest.importorskip("rapidocr_onnxruntime")
    png_bytes = _make_image_bytes("PNG", text="PARACETAMOL BATCH SYN-402", size=(420, 90))
    res = extract_bill_from_bytes("synthetic_bill.png", png_bytes)
    assert res.ocr_available is True
    assert res.extraction_status == STATUS_OCR_COMPLETED
    assert res.extraction_method == "local_ocr"
    assert res.average_confidence is not None and res.average_confidence > 0.5
    assert "SYN-402" in res.pages[0].extracted_text.upper()


# ---------------------------------------------------------------------------
# UI tests for 7th navigation section
# ---------------------------------------------------------------------------


def test_upload_medicine_bill_ui_section_renders_and_resets() -> None:
    from streamlit.testing.v1 import AppTest

    from app.state import (
        KEY_BILL_EXTRACTION,
        KEY_BILL_UPLOAD_SIG,
        KEY_NAV,
        NAV_BILL_UPLOAD,
        NAV_SECTIONS,
    )
    from backend.core.config import AppConfig, AppMode

    assert NAV_BILL_UPLOAD in NAV_SECTIONS
    assert len(NAV_SECTIONS) == 10

    import app.main as _app_main
    _app_main._TEST_CFG_BILL = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)  # type: ignore[attr-defined]
    try:
        at = AppTest.from_string(
            "import app.main as m\n"
            "m.render_app(config_override=m._TEST_CFG_BILL)\n"
        )
        at.session_state[KEY_NAV] = NAV_BILL_UPLOAD
        at.session_state[KEY_BILL_UPLOAD_SIG] = ("demo_bill.pdf", 123, "abc")
        at.session_state[KEY_BILL_EXTRACTION] = BillExtractionResult(
            filename="demo_bill.pdf",
            file_type="pdf",
            file_size_bytes=123,
            sha256_hash="a" * 64,
            extraction_status=STATUS_EXTRACTED,
            extraction_method="digital_pdf",
            page_count=1,
            pages=(
                BillPageExtraction(
                    page_number=1,
                    extracted_text="Synthetic Bill Text",
                    char_count=19,
                    extraction_status=STATUS_EXTRACTED,
                    extraction_method="digital_pdf",
                ),
            ),
            ocr_available=True,
        )
        at.run(timeout=20)
        assert not at.exception
        md = "\n".join(el.value for el in at.markdown)
        assert "Upload Medicine Bill" in md
        assert "10 MiB" in md
        assert "In-memory only" in md
        assert "session expires" in md

        # Click Clear / Reset
        clear_btn = next(b for b in at.main.button if b.key == "bt_bill_clear_btn")
        clear_btn.click().run(timeout=20)
        assert not at.exception
        assert KEY_BILL_EXTRACTION not in at.session_state
    finally:
        delattr(_app_main, "_TEST_CFG_BILL")


def test_review_table_helpers_edits_missing_batch_block_and_signatures() -> None:
    from app.views.bill_upload import (
        _apply_review_edits,
        _build_review_dataframe,
        _review_table_signature,
    )
    from backend.services.bill_parser import (
        AI_STATUS_NOT_NEEDED,
        BillExtractionBatchResult,
        ExtractedBillLineItem,
        METHOD_RULE_BASED,
        METHOD_USER_EDITED,
        parse_bill_extraction_result,
    )

    # Upload -> parser integration
    pdf_bytes = _make_pdf_bytes(
        [
            "1. Paracetamol 500mg Tab Batch: SYN-402 Exp: 12/2027 Qty: 2 strips Mfg: Synth Pharma",
            "2. Cetirizine 10mg Tab Exp: 11/2027 Qty: 1 strip",
        ]
    )
    ext = extract_bill_from_bytes("digital.pdf", pdf_bytes)
    parsed = parse_bill_extraction_result(ext)
    assert len(parsed.entries) == 2

    df = _build_review_dataframe(parsed)
    assert list(df["Verify"]) == [True, False]
    sig_before = _review_table_signature(df)

    # User edits medicine name on row 0 and attempts to check Verify on row 1 (missing batch)
    df.loc[0, "Medicine Name"] = "Paracetamol 650mg Tab"
    df.loc[1, "Verify"] = True
    updated, confirmed_ids, blocked_missing = _apply_review_edits(parsed, df)
    assert updated.entries[0].extraction_method == METHOD_USER_EDITED
    assert updated.entries[0].medicine_name == "Paracetamol 650mg Tab"
    assert updated.entries[1].extraction_method == METHOD_RULE_BASED
    assert confirmed_ids == [parsed.entries[0].entry_id]
    assert blocked_missing == 1
    assert _review_table_signature(df) != sig_before


def test_end_to_end_bill_workflow_confirmation_gate_and_results_rendering() -> None:
    from streamlit.testing.v1 import AppTest

    from app.state import (
        KEY_BILL_EXTRACTION,
        KEY_BILL_PARSED,
        KEY_BILL_REVIEW_SIG,
        KEY_BILL_UPLOAD_SIG,
        KEY_BILL_VERIFICATION,
        KEY_NAV,
        NAV_BILL_UPLOAD,
    )
    from app.views.bill_upload import _build_review_dataframe, _review_table_signature
    from backend.core.config import AppConfig, AppMode
    from backend.repositories.demo import DemoBatchTraceRepository
    from backend.services.bill_parser import (
        AI_STATUS_NOT_NEEDED,
        BillExtractionBatchResult,
        ExtractedBillLineItem,
        METHOD_RULE_BASED,
    )
    from backend.services.bill_verification import (
        BatchMatchEvidence,
        BulkVerificationBatchResult,
        BulkVerificationRow,
        VERIFICATION_DISCLAIMER,
        VERIFY_ERROR,
        VERIFY_MATCH_FOUND,
        VERIFY_NO_INDEXED_MATCH,
        VERIFY_SKIPPED_MISSING_BATCH,
        VERIFY_SKIPPED_NOT_CONFIRMED,
    )
    from backend.services.search import INDEXED_SOURCE_NOTICE, SearchService

    demo_repo = DemoBatchTraceRepository()
    real_search = SearchService(demo_repo, data_mode=AppMode.DEMO)
    sample_batch = demo_repo.list_documents().items[0]
    del sample_batch
    sample_item = demo_repo.search_batches("SYN").items[0]

    parsed = BillExtractionBatchResult(
        entries=(
            ExtractedBillLineItem(
                entry_id="e1",
                page_number=1,
                source_text=f"{sample_item.product_name} Batch: {sample_item.batch_number_original}",
                medicine_name=sample_item.product_name,
                manufacturer=sample_item.manufacturer,
                batch_number=sample_item.batch_number_original,
                batch_number_normalized=sample_item.batch_number_normalized,
                expiry_date="2027-12",
                expiry_date_normalized="2027-12",
                quantity="1 strip",
                extraction_method=METHOD_RULE_BASED,
                confidence=0.92,
            ),
            ExtractedBillLineItem(
                entry_id="e2",
                page_number=1,
                source_text="Unmatched Drug Batch: ZZZ-99999",
                medicine_name="Unmatched Drug",
                manufacturer="Unknown Labs",
                batch_number="ZZZ-99999",
                batch_number_normalized="ZZZ99999",
                expiry_date=None,
                expiry_date_normalized=None,
                quantity=None,
                extraction_method=METHOD_RULE_BASED,
                confidence=0.8,
            ),
        ),
        total_candidates_detected=2,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    ext = BillExtractionResult(
        filename="demo_bill.pdf",
        file_type="pdf",
        file_size_bytes=512,
        sha256_hash="a" * 64,
        extraction_status=STATUS_EXTRACTED,
        extraction_method="digital_pdf",
        page_count=1,
        pages=(
            BillPageExtraction(
                page_number=1,
                extracted_text="Synthetic bill text",
                char_count=19,
                extraction_status=STATUS_EXTRACTED,
                extraction_method="digital_pdf",
            ),
        ),
        ocr_available=True,
    )

    from app.state import ServiceBundle
    import app.main as _app_main

    _app_main._TEST_CFG_2B3 = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)  # type: ignore[attr-defined]
    _app_main._TEST_SVC_2B3 = ServiceBundle(search=real_search)  # type: ignore[attr-defined]
    try:
        at = AppTest.from_string(
            "import app.main as m\n"
            "m.render_app(config_override=m._TEST_CFG_2B3, services_override=m._TEST_SVC_2B3)\n"
        )
        at.session_state[KEY_NAV] = NAV_BILL_UPLOAD
        at.session_state[KEY_BILL_UPLOAD_SIG] = ("demo_bill.pdf", 512, "a" * 64)
        at.session_state[KEY_BILL_EXTRACTION] = ext
        at.session_state[KEY_BILL_PARSED] = parsed
        at.run(timeout=20)
        assert not at.exception

        # 1. Verify button is disabled before confirmation checkbox is checked & no verification ran.
        verify_btn = next(b for b in at.main.button if b.key.startswith("bt_bill_verify_btn_"))
        assert verify_btn.disabled is True
        assert KEY_BILL_VERIFICATION not in at.session_state

        # 2. Check confirmation checkbox and click Verify.
        chk = next(c for c in at.checkbox if c.key.startswith("bt_bill_confirm_chk_"))
        chk.check().run(timeout=20)
        verify_btn = next(b for b in at.main.button if b.key.startswith("bt_bill_verify_btn_"))
        assert verify_btn.disabled is False
        verify_btn.click().run(timeout=20)
        assert not at.exception

        v_res = at.session_state[KEY_BILL_VERIFICATION]
        assert isinstance(v_res, BulkVerificationBatchResult)
        assert v_res.match_found_count == 1
        assert v_res.no_match_count == 1
        md = "\n".join(el.value for el in at.markdown)
        assert "MATCH_FOUND" in md
        assert "NO_INDEXED_MATCH" in md

        # 3. Editing review signature invalidates prior confirmation & stale verification results.
        at.session_state[KEY_BILL_REVIEW_SIG] = "stale-signature-after-edit"
        at.run(timeout=20)
        assert not at.exception
        assert KEY_BILL_VERIFICATION not in at.session_state
        chk_after = next(c for c in at.checkbox if c.key.startswith("bt_bill_confirm_chk_"))
        assert chk_after.value is False

        # 4. Rendering all statuses + matches_truncated=True warning.
        at.session_state[KEY_BILL_VERIFICATION] = BulkVerificationBatchResult(
            rows=(
                BulkVerificationRow(
                    entry_id="r1",
                    page_number=1,
                    medicine_name="Med A",
                    batch_number_original="B1",
                    batch_number_normalized="B1",
                    manufacturer="Mfg A",
                    expiry_date="2027-12",
                    match_status=VERIFY_MATCH_FOUND,
                    match_count=100,
                    matches=(
                        BatchMatchEvidence(
                            batch_record_id="br1",
                            product_name="Med A",
                            manufacturer="Mfg A",
                            batch_number_original="B1",
                            batch_number_normalized="B1",
                            document_id="doc1",
                            page_number=1,
                            document_title="Alert",
                            document_agency="Agency",
                            failure_reason="Reason",
                            reporting_lab="Lab",
                            alert_month="2026-12",
                            source_url=None,
                            is_synthetic=True,
                            match_rank=0,
                        ),
                    ),
                    medicine_name_mismatch=True,
                    manufacturer_mismatch=True,
                    missing_information=(),
                    recommended_next_step="Review notice.",
                    matches_truncated=True,
                ),
                BulkVerificationRow(
                    entry_id="r2",
                    page_number=1,
                    medicine_name="Med B",
                    batch_number_original=None,
                    batch_number_normalized=None,
                    manufacturer=None,
                    expiry_date=None,
                    match_status=VERIFY_SKIPPED_MISSING_BATCH,
                    match_count=0,
                    matches=(),
                    medicine_name_mismatch=False,
                    manufacturer_mismatch=False,
                    missing_information=("batch_number",),
                    recommended_next_step="Enter batch.",
                ),
                BulkVerificationRow(
                    entry_id="r3",
                    page_number=1,
                    medicine_name="Med C",
                    batch_number_original="B3",
                    batch_number_normalized="B3",
                    manufacturer=None,
                    expiry_date=None,
                    match_status=VERIFY_SKIPPED_NOT_CONFIRMED,
                    match_count=0,
                    matches=(),
                    medicine_name_mismatch=False,
                    manufacturer_mismatch=False,
                    missing_information=(),
                    recommended_next_step="Confirm row.",
                ),
                BulkVerificationRow(
                    entry_id="r4",
                    page_number=1,
                    medicine_name="Med D",
                    batch_number_original="B4",
                    batch_number_normalized="B4",
                    manufacturer=None,
                    expiry_date=None,
                    match_status=VERIFY_ERROR,
                    match_count=0,
                    matches=(),
                    medicine_name_mismatch=False,
                    manufacturer_mismatch=False,
                    missing_information=(),
                    recommended_next_step="Retry.",
                    error_code="WarehouseUnavailableError",
                    error_detail="Backend unavailable.",
                ),
            ),
            total_entries_evaluated=4,
            confirmed_count=2,
            unique_batch_queries_executed=2,
            match_found_count=1,
            no_match_count=0,
            skipped_count=2,
            error_count=1,
            unknown_confirmed_ids=(),
            data_mode="DEMO",
            contains_synthetic=True,
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            verification_disclaimer=VERIFICATION_DISCLAIMER,
        )
        at.run(timeout=20)
        assert not at.exception
        warnings = "\n".join(w.value for w in at.warning)
        assert "More than 100 indexed records matched" in warnings
        assert "Medicine name discrepancy" in warnings
        assert "Manufacturer discrepancy" in warnings

        # 5. Clear / Reset wipes all ephemeral state.
        clear_btn = next(b for b in at.main.button if b.key == "bt_bill_clear_btn")
        clear_btn.click().run(timeout=20)
        assert KEY_BILL_EXTRACTION not in at.session_state
        assert KEY_BILL_PARSED not in at.session_state
        assert KEY_BILL_VERIFICATION not in at.session_state
    finally:
        delattr(_app_main, "_TEST_CFG_2B3")
        delattr(_app_main, "_TEST_SVC_2B3")


def test_bill_upload_renders_50_entries_with_truncation_notice() -> None:
    from streamlit.testing.v1 import AppTest

    from app.state import (
        KEY_BILL_EXTRACTION,
        KEY_BILL_PARSED,
        KEY_BILL_UPLOAD_SIG,
        KEY_NAV,
        NAV_BILL_UPLOAD,
    )
    from backend.core.config import AppConfig, AppMode
    from backend.services.bill_parser import (
        AI_STATUS_NOT_NEEDED,
        BillExtractionBatchResult,
        ExtractedBillLineItem,
        METHOD_RULE_BASED,
    )

    entries_50 = tuple(
        ExtractedBillLineItem(
            entry_id=f"bill-p1-{i:03d}",
            page_number=1,
            source_text=f"SynthMed {i} Batch: SYN-{i:03d}",
            medicine_name=f"SynthMed {i}",
            manufacturer="Synth Pharma",
            batch_number=f"SYN-{i:03d}",
            batch_number_normalized=f"SYN{i:03d}",
            expiry_date="2027-12",
            expiry_date_normalized="2027-12",
            quantity="1 strip",
            extraction_method=METHOD_RULE_BASED,
            confidence=0.9,
        )
        for i in range(1, 51)
    )
    parsed_50 = BillExtractionBatchResult(
        entries=entries_50,
        total_candidates_detected=55,
        truncated_count=5,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    ext = BillExtractionResult(
        filename="large_50_bill.pdf",
        file_type="pdf",
        file_size_bytes=2048,
        sha256_hash="c" * 64,
        extraction_status=STATUS_EXTRACTED,
        extraction_method="digital_pdf",
        page_count=1,
        pages=(
            BillPageExtraction(
                page_number=1,
                extracted_text="Synthetic 55-line bill",
                char_count=22,
                extraction_status=STATUS_EXTRACTED,
                extraction_method="digital_pdf",
            ),
        ),
        ocr_available=True,
    )

    import app.main as _app_main
    _app_main._TEST_CFG_50 = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)  # type: ignore[attr-defined]
    try:
        at = AppTest.from_string(
            "import app.main as m\n"
            "m.render_app(config_override=m._TEST_CFG_50)\n"
        )
        at.session_state[KEY_NAV] = NAV_BILL_UPLOAD
        at.session_state[KEY_BILL_UPLOAD_SIG] = ("large_50_bill.pdf", 2048, "c" * 64)
        at.session_state[KEY_BILL_EXTRACTION] = ext
        at.session_state[KEY_BILL_PARSED] = parsed_50
        at.run(timeout=20)
        assert not at.exception
        md = "\n".join(el.value for el in at.markdown)
        assert "50 (Truncated: 5)" in md
        warnings = "\n".join(w.value for w in at.warning)
        assert "capped at 50 medicine entries" in warnings
    finally:
        delattr(_app_main, "_TEST_CFG_50")


def test_concurrent_pil_pixel_limit_restoration_and_ocr_defaults() -> None:
    import threading
    from backend.services.bill_upload import (
        DEFAULT_MAX_BILL_OCR_PAGES,
        DEFAULT_OCR_RENDER_SCALE,
    )

    assert DEFAULT_MAX_BILL_OCR_PAGES == 10
    assert DEFAULT_OCR_RENDER_SCALE == 1.5

    original_limit = Image.MAX_IMAGE_PIXELS
    png_bytes = _make_image_bytes("PNG", size=(120, 60))
    cfg_a = BillExtractionConfig(max_image_pixels=500_000, max_image_dimension=500)
    cfg_b = BillExtractionConfig(max_image_pixels=25_000_000, max_image_dimension=8000)
    barrier = threading.Barrier(2)
    outcomes: list[bool] = []

    def _run(cfg: BillExtractionConfig) -> None:
        barrier.wait()
        for _ in range(5):
            res = validate_bill_upload("bill.png", png_bytes, config=cfg)
            outcomes.append(res.valid)

    t1 = threading.Thread(target=_run, args=(cfg_a,))
    t2 = threading.Thread(target=_run, args=(cfg_b,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert outcomes == [True] * 10
    assert Image.MAX_IMAGE_PIXELS == original_limit


def test_ocr_downscales_large_images_and_serializes_concurrent_inference() -> None:
    import threading
    import time
    from backend.services.bill_upload import (
        DEFAULT_MAX_OCR_IMAGE_DIMENSION,
        LocalRapidOcrAdapter,
        get_default_ocr_adapter,
    )

    assert DEFAULT_MAX_OCR_IMAGE_DIMENSION == 2000

    observed_shapes: list[tuple[int, ...]] = []
    active_calls = 0
    max_concurrent = 0
    state_lock = threading.Lock()
    factory_calls = 0

    def _fake_engine(arr):
        nonlocal active_calls, max_concurrent
        with state_lock:
            active_calls += 1
            max_concurrent = max(max_concurrent, active_calls)
            observed_shapes.append(arr.shape)
        time.sleep(0.05)
        with state_lock:
            active_calls -= 1
        return [[None, "Paracetamol 500mg Batch SYN-402", 0.95]], 0.01

    def _factory():
        nonlocal factory_calls
        factory_calls += 1
        return _fake_engine

    adapter = LocalRapidOcrAdapter(engine_factory=_factory)
    large_png = _make_image_bytes("PNG", size=(3200, 1600))
    cfg = BillExtractionConfig(max_ocr_image_dimension=1000)

    barrier = threading.Barrier(2)
    results = []

    def _run() -> None:
        barrier.wait()
        results.append(extract_bill_from_bytes("bill.png", large_png, config=cfg, ocr_adapter=adapter))

    t1 = threading.Thread(target=_run)
    t2 = threading.Thread(target=_run)
    t1.start()
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert len(results) == 2
    assert all(r.extraction_status == STATUS_OCR_COMPLETED for r in results)
    assert factory_calls == 1
    assert max_concurrent == 1
    assert all(shape[0] == 500 and shape[1] == 1000 for shape in observed_shapes)
    assert get_default_ocr_adapter() is get_default_ocr_adapter()


def test_pdf_sequential_rendering_and_cleanup_on_success_and_failure() -> None:
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    pdf_bytes = buf.getvalue()

    rendered_order: list[int] = []
    closed_flags: list[bool] = []

    class _TrackedImage:
        def __init__(self, idx: int) -> None:
            self._idx = idx
            self.mode = "RGB"
            self.size = (200, 200)
            self._img = Image.new("RGB", (200, 200), color="white")

        def __array__(self, dtype=None):
            import numpy as np
            return np.asarray(self._img, dtype=dtype)

        def close(self) -> None:
            closed_flags.append(True)
            self._img.close()

    def _renderer(_data: bytes, page_idx: int, _scale: float):
        rendered_order.append(page_idx)
        return _TrackedImage(page_idx)

    def _engine(arr):
        if len(rendered_order) == 2:
            raise RuntimeError("boom on page 2")
        return [[None, "Batch SYN-402", 0.9]], 0.01

    adapter = LocalRapidOcrAdapter(engine_factory=lambda: _engine)
    res = extract_bill_from_bytes(
        "scan.pdf",
        pdf_bytes,
        ocr_adapter=adapter,
        pdf_page_renderer=_renderer,  # type: ignore[arg-type]
    )

    assert rendered_order == [0, 1]
    assert len(closed_flags) == 2
    assert res.pages[0].extraction_status == STATUS_OCR_COMPLETED
    assert res.pages[1].extraction_status == STATUS_ERROR
