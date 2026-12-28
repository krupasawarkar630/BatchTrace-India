"""Scan Medicine page (Milestone 3.1: camera capture + upload fallback + local RapidOCR)."""

from __future__ import annotations

import hashlib
import html
from typing import Optional

import streamlit as st

from app.components import (
    render_empty_state,
    render_error_panel,
    render_kv_panel,
    render_section_header,
    render_unavailable_state,
    safe_error_message,
    status_badge_html,
)
from app.state import (
    KEY_SCAN_EXTRACTION,
    KEY_SCAN_NONCE,
    KEY_SCAN_SIG,
    KEY_SCAN_VERIFICATION,
    ServiceBundle,
    clear_camera_scan_state,
)
from app.views.bill_upload import (
    _render_verification_results,
    _status_tone,
)
from backend.core.config import AppConfig, AppMode
from backend.core.normalization import normalize_batch_number
from backend.services.bill_upload import (
    STATUS_EMPTY,
    STATUS_ERROR,
    STATUS_OCR_COMPLETED,
    STATUS_OCR_UNAVAILABLE,
)
from backend.services.bill_verification import BulkVerificationBatchResult
from backend.services.camera_scanner import (
    CameraLabelExtraction,
    scan_medicine_label_bytes,
    verify_scanned_label,
)


def render_camera_scan_page(
    *,
    config: Optional[AppConfig] = None,
    services: Optional[ServiceBundle] = None,
) -> None:
    """Render the Camera Medicine Scanner page (in-memory only)."""
    render_section_header(
        "Scan Medicine",
        "Capture a photo of a medicine strip or box with your camera (or upload a photo fallback) to extract label details and verify the batch.",
        eyebrow="Medicine Traceability",
    )

    if config is not None and config.mode is AppMode.DATABRICKS and services is not None and not services.is_available:
        render_unavailable_state(
            "Databricks verification backend UNAVAILABLE",
            services.init_error
            or "Databricks SQL backend is unavailable; in-memory camera scanning and local OCR remain available.",
        )

    st.markdown(
        '<div class="bt-trust-box">'
        '<div class="bt-trust-title">Privacy &amp; In-Memory Scanner Notice</div>'
        '<ul class="bt-trust-list">'
        "<li><strong>In-memory only:</strong> Captured photos and extracted OCR text remain temporarily in Streamlit session memory only and are <strong>not</strong> saved to disk, /tmp, or Databricks.</li>"
        "<li><strong>Local OCR only:</strong> Labels are read locally using RapidOCR — no external or cloud OCR/AI APIs are used.</li>"
        "<li><strong>Verification honesty:</strong> No indexed match does not establish that a medicine is counterfeit, and a match does not prove authenticity.</li>"
        "</ul>"
        "</div>",
        unsafe_allow_html=True,
    )

    nonce = int(st.session_state.get(KEY_SCAN_NONCE, 0))
    reset_col1, reset_col2 = st.columns([3.5, 1.0])
    with reset_col2:
        if st.button("Clear / Reset", key="bt_scan_clear_btn", width="stretch"):
            clear_camera_scan_state(reset_inputs=True)
            st.rerun()

    tab_cam, tab_upload = st.tabs(["Camera Capture", "Upload Photo Fallback"])
    captured_file = None
    source_kind = "camera"
    with tab_cam:
        cam_file = st.camera_input(
            "Capture Medicine Strip or Box",
            key=f"bt_scan_camera_input_{nonce}",
            help="Use your desktop or mobile camera to photograph the batch/expiry label clearly.",
        )
        if cam_file is not None:
            captured_file = cam_file
            source_kind = "camera"
    with tab_upload:
        up_file = st.file_uploader(
            "Upload Medicine Label Photo (JPG, JPEG, PNG — fallback if camera unavailable)",
            type=["jpg", "jpeg", "png"],
            accept_multiple_files=False,
            key=f"bt_scan_upload_fallback_{nonce}",
        )
        if up_file is not None and captured_file is None:
            captured_file = up_file
            source_kind = "upload_fallback"

    if captured_file is not None:
        st.session_state["bt_scan_from_widget"] = True
        raw_bytes = captured_file.getvalue()
        fname = getattr(captured_file, "name", None) or "camera_capture.jpg"
        sig = (source_kind, fname, len(raw_bytes), hashlib.sha256(raw_bytes).hexdigest() if raw_bytes else "")
        if st.session_state.get(KEY_SCAN_SIG) != sig:
            clear_camera_scan_state(reset_inputs=False)
            with st.spinner("Validating image and running local RapidOCR..."):
                extraction = scan_medicine_label_bytes(fname, raw_bytes, source_kind=source_kind)
            st.session_state[KEY_SCAN_SIG] = sig
            st.session_state[KEY_SCAN_EXTRACTION] = extraction
        else:
            extraction = st.session_state.get(KEY_SCAN_EXTRACTION)
    else:
        if st.session_state.pop("bt_scan_from_widget", False):
            clear_camera_scan_state(reset_inputs=False)
        extraction = st.session_state.get(KEY_SCAN_EXTRACTION)
        if extraction is None:
            render_empty_state(
                "No medicine photo captured",
                "Use Camera Capture above or switch to Upload Photo Fallback to scan a medicine strip or box.",
            )
            return

    if not isinstance(extraction, CameraLabelExtraction):
        render_error_panel("Scanner state invalid", "Click Clear / Reset and capture the image again.")
        return

    if extraction.extraction_status == STATUS_OCR_UNAVAILABLE:
        st.warning(
            extraction.error_detail
            or "Local RapidOCR is unavailable in this environment. You can still enter the batch number manually below."
        )
    elif extraction.extraction_status == STATUS_ERROR:
        render_error_panel(
            "Image validation or OCR failed",
            extraction.error_detail or "The captured image could not be validated.",
        )
        return
    elif extraction.extraction_status == STATUS_EMPTY:
        st.warning("No readable text was detected in the image. Try better lighting or enter the batch details manually.")

    badge = status_badge_html(extraction.extraction_status, _status_tone(extraction.extraction_status))
    src_badge = status_badge_html("Camera" if extraction.source_kind == "camera" else "Photo Upload", "info")
    conf_str = f"{extraction.ocr_confidence:.1%}" if extraction.ocr_confidence is not None else "N/A"
    st.markdown(
        '<div class="bt-mode-banner bt-mode-dbx">'
        f"{badge} {src_badge}"
        f"<span><strong>{html.escape(extraction.filename)}</strong> | OCR Confidence: {conf_str}</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    if extraction.uncertainty_flags:
        st.caption(f"Uncertainty flags: {', '.join(extraction.uncertainty_flags)}")

    if extraction.raw_ocr_text:
        with st.expander("View Raw OCR Text & Field Evidence", expanded=False):
            st.text_area(
                "Extracted Label Text",
                value=extraction.raw_ocr_text[:2000],
                height=130,
                disabled=True,
                key=f"bt_scan_ocr_preview_{nonce}",
                label_visibility="collapsed",
            )
            if extraction.field_evidence:
                render_kv_panel(
                    [(k, v) for k, v in extraction.field_evidence.items()],
                    title="Matched Label Evidence",
                    subtle=True,
                )

    # Editable review + explicit confirmation gate.
    st.subheader("Review & Confirm Scanned Details")
    c1, c2 = st.columns(2)
    with c1:
        med_val = st.text_input("Medicine Name", value=extraction.medicine_name or "", key=f"bt_scan_med_{nonce}")
        batch_val = st.text_input("Batch Number *", value=extraction.batch_number or "", key=f"bt_scan_batch_{nonce}")
        mfg_val = st.text_input("Manufacturer", value=extraction.manufacturer or "", key=f"bt_scan_mfg_{nonce}")
    with c2:
        mfg_date_val = st.text_input("Manufacturing Date", value=extraction.manufacturing_date or "", key=f"bt_scan_mfg_date_{nonce}")
        exp_date_val = st.text_input("Expiry Date", value=extraction.expiry_date or "", key=f"bt_scan_exp_date_{nonce}")

    del mfg_date_val  # Preserved for user review; search uses normalized batch number.
    norm_batch = normalize_batch_number(batch_val)
    if norm_batch is None:
        st.warning("A valid Batch Number is required before verification can run.")

    confirm_chk = st.checkbox(
        "I have reviewed the scanned label details above and confirm they match the medicine strip or box.",
        key=f"bt_scan_confirm_chk_{nonce}",
    )

    can_verify = bool(
        confirm_chk
        and norm_batch is not None
        and services is not None
        and services.is_available
        and services.search is not None
    )
    if st.button(
        "Confirm & Verify Batch",
        key=f"bt_scan_verify_btn_{nonce}",
        type="primary",
        disabled=not can_verify,
    ):
        edited = (
            med_val != (extraction.medicine_name or "")
            or batch_val != (extraction.batch_number or "")
            or mfg_val != (extraction.manufacturer or "")
            or exp_date_val != (extraction.expiry_date or "")
        )
        try:
            with st.spinner("Searching indexed regulatory records..."):
                v_res = verify_scanned_label(
                    medicine_name=med_val,
                    batch_number=batch_val,
                    manufacturer=mfg_val,
                    expiry_date=exp_date_val,
                    raw_ocr_text=extraction.raw_ocr_text,
                    ocr_confidence=extraction.ocr_confidence,
                    search_service=services.search,  # type: ignore[arg-type]
                    confirmed=True,
                    edited=edited,
                )
            st.session_state[KEY_SCAN_VERIFICATION] = v_res
        except Exception as exc:
            render_error_panel("Batch verification failed", safe_error_message(exc))

    v_res = st.session_state.get(KEY_SCAN_VERIFICATION)
    if isinstance(v_res, BulkVerificationBatchResult):
        _render_verification_results(v_res)
