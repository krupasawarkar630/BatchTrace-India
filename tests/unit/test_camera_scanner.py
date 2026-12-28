"""Unit and UI tests for Milestone 3.1 Camera Medicine Scanner."""

from __future__ import annotations

import io
from typing import Optional

from PIL import Image, ImageDraw
import pytest

from backend.core.config import AppConfig, AppMode
from backend.repositories.demo import DemoBatchTraceRepository
from backend.services.bill_upload import (
    LocalRapidOcrAdapter,
    STATUS_EMPTY,
    STATUS_ERROR,
    STATUS_OCR_COMPLETED,
    STATUS_OCR_UNAVAILABLE,
)
from backend.services.bill_verification import (
    VERIFY_MATCH_FOUND,
    VERIFY_NO_INDEXED_MATCH,
)
from backend.services.camera_scanner import (
    CameraLabelExtraction,
    scan_medicine_label_bytes,
    verify_scanned_label,
)
from backend.services.search import SearchService


def _png_bytes(text: Optional[str] = None) -> bytes:
    img = Image.new("RGB", (400, 120), "white")
    if text:
        ImageDraw.Draw(img).text((15, 25), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_camera_and_upload_fallback_extract_all_label_fields() -> None:
    class _FakeLabelEngine:
        def __call__(self, _arr):
            return (
                [
                    ([[0, 0], [10, 0], [10, 10], [0, 10]], "Paracetamol 500mg Tablets", 0.96),
                    ([[0, 12], [10, 12], [10, 22], [0, 22]], "Batch No: SYN-402", 0.94),
                    ([[0, 24], [10, 24], [10, 34], [0, 34]], "Mfg Date: 01/2026 Exp: 12/2027", 0.92),
                    ([[0, 36], [10, 36], [10, 46], [0, 46]], "Mfg By: Synth Pharma", 0.90),
                ],
                [0.1],
            )

    adapter = LocalRapidOcrAdapter(engine_factory=_FakeLabelEngine)
    cam_res = scan_medicine_label_bytes(
        "strip.png",
        _png_bytes(),
        source_kind="camera",
        ocr_adapter=adapter,
    )
    assert cam_res.extraction_status == STATUS_OCR_COMPLETED
    assert cam_res.source_kind == "camera"
    assert cam_res.medicine_name == "Paracetamol 500mg Tablets"
    assert cam_res.batch_number == "SYN-402"
    assert cam_res.batch_number_normalized == "SYN402"
    assert cam_res.manufacturing_date == "01/2026"
    assert cam_res.manufacturing_date_normalized == "2026-01"
    assert cam_res.expiry_date == "12/2027"
    assert cam_res.expiry_date_normalized == "2027-12"
    assert cam_res.manufacturer == "Synth Pharma"
    assert cam_res.ocr_confidence == 0.93
    assert "batch_number" in cam_res.field_evidence

    up_res = scan_medicine_label_bytes(
        "photo.png",
        _png_bytes(),
        source_kind="upload_fallback",
        ocr_adapter=adapter,
    )
    assert up_res.source_kind == "upload_fallback"
    assert up_res.batch_number == "SYN-402"


def test_invalid_images_and_ocr_failures_handled_safely() -> None:
    # PDF rejected in camera scanner
    pdf_res = scan_medicine_label_bytes("bill.pdf", b"%PDF-1.4\n1 0 obj", source_kind="camera")
    assert pdf_res.extraction_status == STATUS_ERROR

    # Corrupt image rejected
    bad_img = scan_medicine_label_bytes("bad.png", b"\x89PNG\r\n\x1a\ncorrupt")
    assert bad_img.extraction_status == STATUS_ERROR

    # OCR unavailable
    unavail_adapter = LocalRapidOcrAdapter(
        engine_factory=lambda: (_ for _ in ()).throw(ImportError("rapidocr missing"))
    )
    unavail = scan_medicine_label_bytes("strip.png", _png_bytes(), ocr_adapter=unavail_adapter)
    assert unavail.extraction_status == STATUS_OCR_UNAVAILABLE
    assert unavail.ocr_available is False

    # Empty OCR output
    empty_adapter = LocalRapidOcrAdapter(engine_factory=lambda: (lambda _a: ([], [0.01])))
    empty = scan_medicine_label_bytes("blank.png", _png_bytes(), ocr_adapter=empty_adapter)
    assert empty.extraction_status == STATUS_EMPTY

    # Missing batch number in OCR text
    no_batch_adapter = LocalRapidOcrAdapter(
        engine_factory=lambda: (
            lambda _a: ([([[0, 0], [10, 0], [10, 10], [0, 10]], "Paracetamol 500mg", 0.9)], [0.01])
        )
    )
    no_batch = scan_medicine_label_bytes("nobatch.png", _png_bytes(), ocr_adapter=no_batch_adapter)
    assert "MISSING_BATCH_NUMBER" in no_batch.uncertainty_flags
    assert no_batch.batch_number is None


def test_explicit_confirmation_and_search_integration() -> None:
    demo_repo = DemoBatchTraceRepository()
    search_svc = SearchService(demo_repo, data_mode=AppMode.DEMO)
    sample = demo_repo.search_batches("SYN").items[0]

    with pytest.raises(ValueError):
        verify_scanned_label(
            medicine_name=sample.product_name,
            batch_number=sample.batch_number_original,
            manufacturer=sample.manufacturer,
            expiry_date="2027-12",
            raw_ocr_text="ocr",
            ocr_confidence=0.9,
            search_service=search_svc,
            confirmed=False,
        )

    matched = verify_scanned_label(
        medicine_name=sample.product_name,
        batch_number=sample.batch_number_original,
        manufacturer=sample.manufacturer,
        expiry_date="2027-12",
        raw_ocr_text="ocr",
        ocr_confidence=0.9,
        search_service=search_svc,
        confirmed=True,
    )
    assert matched.rows[0].match_status == VERIFY_MATCH_FOUND
    assert matched.rows[0].match_count >= 1

    unmatched = verify_scanned_label(
        medicine_name="Other Med",
        batch_number="ZZZ-99999",
        manufacturer="Other Labs",
        expiry_date=None,
        raw_ocr_text="ocr",
        ocr_confidence=0.9,
        search_service=search_svc,
        confirmed=True,
    )
    assert unmatched.rows[0].match_status == VERIFY_NO_INDEXED_MATCH


def test_camera_scan_ui_confirmation_gate_and_reset() -> None:
    from streamlit.testing.v1 import AppTest

    from app.state import (
        KEY_NAV,
        KEY_SCAN_EXTRACTION,
        KEY_SCAN_SIG,
        KEY_SCAN_VERIFICATION,
        NAV_CAMERA_SCAN,
        ServiceBundle,
    )
    import app.main as _app_main

    demo_repo = DemoBatchTraceRepository()
    search_svc = SearchService(demo_repo, data_mode=AppMode.DEMO)
    sample = demo_repo.search_batches("SYN").items[0]

    _app_main._TEST_CFG_SCAN = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)  # type: ignore[attr-defined]
    _app_main._TEST_SVC_SCAN = ServiceBundle(search=search_svc)  # type: ignore[attr-defined]
    try:
        at = AppTest.from_string(
            "import app.main as m\n"
            "m.render_app(config_override=m._TEST_CFG_SCAN, services_override=m._TEST_SVC_SCAN)\n"
        )
        at.session_state[KEY_NAV] = NAV_CAMERA_SCAN
        at.session_state[KEY_SCAN_SIG] = ("camera", "strip.png", 100, "abc")
        at.session_state[KEY_SCAN_EXTRACTION] = CameraLabelExtraction(
            filename="strip.png",
            source_kind="camera",
            extraction_status=STATUS_OCR_COMPLETED,
            raw_ocr_text=f"{sample.product_name}\nBatch No: {sample.batch_number_original}",
            ocr_available=True,
            ocr_confidence=0.92,
            medicine_name=sample.product_name,
            batch_number=sample.batch_number_original,
            batch_number_normalized=sample.batch_number_normalized,
            manufacturer=sample.manufacturer,
            manufacturing_date="01/2026",
            manufacturing_date_normalized="2026-01",
            expiry_date="12/2027",
            expiry_date_normalized="2027-12",
        )
        at.run(timeout=20)
        assert not at.exception
        assert KEY_SCAN_VERIFICATION not in at.session_state

        verify_btn = next(b for b in at.main.button if b.key.startswith("bt_scan_verify_btn_"))
        assert verify_btn.disabled is True

        chk = next(c for c in at.checkbox if c.key.startswith("bt_scan_confirm_chk_"))
        chk.check().run(timeout=20)
        verify_btn = next(b for b in at.main.button if b.key.startswith("bt_scan_verify_btn_"))
        assert verify_btn.disabled is False
        verify_btn.click().run(timeout=20)
        assert not at.exception
        assert KEY_SCAN_VERIFICATION in at.session_state

        clear_btn = next(b for b in at.main.button if b.key == "bt_scan_clear_btn")
        clear_btn.click().run(timeout=20)
        assert KEY_SCAN_EXTRACTION not in at.session_state
        assert KEY_SCAN_VERIFICATION not in at.session_state
    finally:
        delattr(_app_main, "_TEST_CFG_SCAN")
        delattr(_app_main, "_TEST_SVC_SCAN")
