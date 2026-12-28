"""Upload Medicine Bill page (Milestone 2A + 2B.3 end-to-end review & bulk verification)."""

from __future__ import annotations

import hashlib
import html
import json
from typing import Optional

import pandas as pd
import streamlit as st

from app.components import (
    infer_status_tone,
    render_empty_state,
    render_error_panel,
    render_indicator_summary,
    render_kv_panel,
    render_metric_row,
    render_section_header,
    render_unavailable_state,
    safe_error_message,
    status_badge_html,
)
from app.state import (
    KEY_BILL_EXTRACTION,
    KEY_BILL_PARSED,
    KEY_BILL_REVIEW_SIG,
    KEY_BILL_UPLOAD_SIG,
    KEY_BILL_UPLOADER_NONCE,
    KEY_BILL_VERIFICATION,
    ServiceBundle,
    clear_bill_upload_state,
)
from backend.core.config import AppConfig, AppMode
from backend.core.normalization import (
    normalize_batch_number,
    normalize_date,
    normalize_whitespace,
)
from backend.services.bill_parser import (
    AI_STATUS_APPLIED,
    AI_STATUS_NOT_NEEDED,
    AI_STATUS_UNAVAILABLE,
    BillExtractionBatchResult,
    ExtractedBillLineItem,
    METHOD_USER_EDITED,
    parse_bill_extraction_result,
)
from backend.services.bill_upload import (
    BillExtractionResult,
    MAX_BILL_UPLOAD_BYTES,
    STATUS_CORRUPTED,
    STATUS_EMPTY,
    STATUS_ENCRYPTED,
    STATUS_ERROR,
    STATUS_EXTRACTED,
    STATUS_OCR_COMPLETED,
    STATUS_OCR_PENDING,
    STATUS_OCR_UNAVAILABLE,
    extract_bill_from_bytes,
)
from backend.services.bill_verification import (
    BulkBillVerificationService,
    BulkVerificationBatchResult,
    BulkVerificationRow,
    VERIFY_ERROR,
    VERIFY_MATCH_FOUND,
    VERIFY_NO_INDEXED_MATCH,
    VERIFY_SKIPPED_MISSING_BATCH,
    VERIFY_SKIPPED_NOT_CONFIRMED,
)
from backend.services.suspicious_indicators import (
    evaluate_verification_row,
    summarize_indicator_summaries,
)

MAX_PREVIEW_CHARS = 2000


def _method_label(method: str) -> str:
    return {
        "digital_pdf": "Digital PDF Text (pypdf)",
        "local_ocr": "Local OCR (RapidOCR)",
        "mixed": "Mixed (Digital PDF + Local OCR)",
        "none": "None",
    }.get(method, method)


def _status_tone(status: str) -> str:
    if status in (STATUS_EXTRACTED, STATUS_OCR_COMPLETED, VERIFY_MATCH_FOUND):
        return "ok"
    if status in (
        STATUS_OCR_PENDING,
        STATUS_OCR_UNAVAILABLE,
        STATUS_EMPTY,
        VERIFY_NO_INDEXED_MATCH,
        VERIFY_SKIPPED_MISSING_BATCH,
        VERIFY_SKIPPED_NOT_CONFIRMED,
    ):
        return "warn"
    if status in (STATUS_ENCRYPTED, STATUS_CORRUPTED, STATUS_ERROR, VERIFY_ERROR):
        return "err"
    return infer_status_tone(status)


def _preview_text(text: str, max_chars: int = MAX_PREVIEW_CHARS) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def _build_review_dataframe(parsed: BillExtractionBatchResult) -> pd.DataFrame:
    """Build the editable review DataFrame preserving stable entry_id and read-only metadata."""
    rows = []
    for item in parsed.entries:
        has_batch = normalize_batch_number(item.batch_number) is not None
        rows.append(
            {
                "entry_id": item.entry_id,
                "Verify": has_batch,
                "Medicine Name": item.medicine_name or "",
                "Batch Number": item.batch_number or "",
                "Manufacturer": item.manufacturer or "",
                "Expiry Date": item.expiry_date or "",
                "Quantity": item.quantity or "",
                "Page": item.page_number,
                "Method": item.extraction_method,
                "Confidence": f"{item.confidence:.0%}",
                "Flags": ", ".join(item.uncertainty_flags) if item.uncertainty_flags else "None",
            }
        )
    return pd.DataFrame(rows)


def _review_table_signature(df: pd.DataFrame) -> str:
    """Compute deterministic signature of editable columns to detect post-confirmation edits."""
    records = []
    for _, row in df.iterrows():
        records.append(
            {
                "id": str(row.get("entry_id") or ""),
                "v": bool(row.get("Verify")),
                "m": str(row.get("Medicine Name") or ""),
                "b": str(row.get("Batch Number") or ""),
                "mfg": str(row.get("Manufacturer") or ""),
                "e": str(row.get("Expiry Date") or ""),
                "q": str(row.get("Quantity") or ""),
            }
        )
    canonical = json.dumps(records, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _clean_cell(val: object) -> Optional[str]:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    cleaned = normalize_whitespace(str(val))
    return cleaned if cleaned else None


def _apply_review_edits(
    parsed: BillExtractionBatchResult,
    edited_df: pd.DataFrame,
) -> tuple[BillExtractionBatchResult, list[str], int]:
    """Merge user review edits into `BillExtractionBatchResult` without inventing values."""
    by_id = {item.entry_id: item for item in parsed.entries}
    updated_entries: list[ExtractedBillLineItem] = []
    confirmed_ids: list[str] = []
    blocked_missing_batch = 0

    for _, row in edited_df.iterrows():
        eid = str(row.get("entry_id") or "").strip()
        orig = by_id.get(eid)
        if orig is None:
            continue

        new_med = _clean_cell(row.get("Medicine Name"))
        new_batch = _clean_cell(row.get("Batch Number"))
        new_mfg = _clean_cell(row.get("Manufacturer"))
        new_exp = _clean_cell(row.get("Expiry Date"))
        new_qty = _clean_cell(row.get("Quantity"))

        edited = (
            new_med != orig.medicine_name
            or new_batch != orig.batch_number
            or new_mfg != orig.manufacturer
            or new_exp != orig.expiry_date
            or new_qty != orig.quantity
        )

        batch_norm = normalize_batch_number(new_batch)
        exp_norm = normalize_date(new_exp).normalized if new_exp else None
        method = METHOD_USER_EDITED if edited else orig.extraction_method

        flags = set(orig.uncertainty_flags)
        if batch_norm is None:
            flags.add("MISSING_BATCH_NUMBER")
        else:
            flags.discard("MISSING_BATCH_NUMBER")
        if new_med:
            flags.discard("MISSING_MEDICINE_NAME")
        if new_mfg:
            flags.discard("MISSING_MANUFACTURER")
        if new_exp:
            flags.discard("MISSING_EXPIRY_DATE")
            if exp_norm is None:
                flags.add("AMBIGUOUS_EXPIRY_DATE")
            else:
                flags.discard("AMBIGUOUS_EXPIRY_DATE")

        updated_entries.append(
            ExtractedBillLineItem(
                entry_id=orig.entry_id,
                page_number=orig.page_number,
                source_text=orig.source_text,
                medicine_name=new_med,
                manufacturer=new_mfg,
                batch_number=new_batch,
                batch_number_normalized=batch_norm,
                expiry_date=new_exp,
                expiry_date_normalized=exp_norm,
                quantity=new_qty,
                extraction_method=method,
                confidence=orig.confidence,
                field_confidence=dict(orig.field_confidence),
                uncertainty_flags=tuple(sorted(flags)),
                field_evidence=dict(orig.field_evidence),
            )
        )

        wants_verify = bool(row.get("Verify"))
        if wants_verify:
            if batch_norm is None:
                blocked_missing_batch += 1
            else:
                confirmed_ids.append(orig.entry_id)

    updated_batch = BillExtractionBatchResult(
        entries=tuple(updated_entries),
        total_candidates_detected=parsed.total_candidates_detected,
        truncated_count=parsed.truncated_count,
        ai_fallback_status=parsed.ai_fallback_status,
        ai_model=parsed.ai_model,
        notes=parsed.notes,
    )
    return updated_batch, confirmed_ids, blocked_missing_batch


def _render_verification_results(v_res: BulkVerificationBatchResult) -> None:
    """Render consolidated per-medicine bulk verification results with strict honesty."""
    st.subheader("Bulk Batch Verification Results")
    st.info(v_res.verification_disclaimer)

    render_metric_row(
        [
            ("Entries Evaluated", str(v_res.total_entries_evaluated), "Up to 50 per bill", "slate"),
            ("Confirmed", str(v_res.confirmed_count), "Explicitly confirmed rows", "lavender"),
            ("Unique Batch Queries", str(v_res.unique_batch_queries_executed), "Deduplicated lookups", "champagne"),
            ("Matches Found", str(v_res.match_found_count), f"Mode: {v_res.data_mode}", "sage" if v_res.match_found_count else "peach"),
        ]
    )

    row_summaries = [evaluate_verification_row(r) for r in v_res.rows]
    consolidated = summarize_indicator_summaries(row_summaries)
    render_indicator_summary(consolidated, title="Consolidated Verification Indicators")

    for row, row_summary in zip(v_res.rows, row_summaries):
        _render_verification_row_card(row, row_summary)

    st.caption(v_res.indexed_scope_notice)


def _render_verification_row_card(row: BulkVerificationRow, row_summary=None) -> None:
    badge = status_badge_html(row.match_status, _status_tone(row.match_status))
    med_label = html.escape(row.medicine_name or "Unknown Medicine")
    batch_label = html.escape(row.batch_number_original or "Missing Batch")
    mfg_label = html.escape(row.manufacturer or "Unavailable")
    norm_note = f" (Normalized: `{row.batch_number_normalized}`)" if row.batch_number_normalized else ""

    with st.container(border=True):
        st.markdown(
            f"<strong>{med_label}</strong> &nbsp; {badge}<br>"
            f"<span style='font-size:0.85rem;color:#5A606D;'>"
            f"Entry: <code>{html.escape(row.entry_id)}</code> | Page {row.page_number} | "
            f"Batch: <code>{batch_label}</code>{norm_note} | "
            f"Manufacturer: {mfg_label} | Matches: {row.match_count}"
            f"</span>",
            unsafe_allow_html=True,
        )

        if row.matches_truncated:
            st.warning(
                "More than 100 indexed records matched this batch number; showing the first 100 matches."
            )
        if row.medicine_name_mismatch:
            st.warning(
                "Medicine name discrepancy requiring review: the bill medicine name differs from indexed batch record(s). A discrepancy is not proof of fraud."
            )
        if row.manufacturer_mismatch:
            st.warning(
                "Manufacturer discrepancy requiring review: the bill manufacturer differs from indexed batch record(s). A discrepancy is not proof of fraud."
            )
        if row.missing_information:
            st.caption(f"Missing fields: {', '.join(row.missing_information)}")
        if row.error_detail:
            st.error(f"{row.error_code or 'Error'}: {row.error_detail}")

        st.markdown(f"**Recommended next step:** {html.escape(row.recommended_next_step)}")

        if row_summary is not None and row_summary.indicators:
            render_indicator_summary(row_summary, title="Entry Indicators")

        if row.matches:
            with st.expander(f"View {len(row.matches)} matching indexed record(s)", expanded=False):
                for m in row.matches:
                    st.markdown(
                        f"- **{html.escape(m.product_name)}** | Batch `{html.escape(m.batch_number_original)}` | "
                        f"Mfg: {html.escape(m.manufacturer)} | Doc: `{html.escape(m.document_id)}` (Page {m.page_number})"
                        + (f" | Failure: {html.escape(m.failure_reason)}" if m.failure_reason else "")
                        + (f" | Lab: {html.escape(m.reporting_lab)}" if m.reporting_lab else "")
                        + (" | *Synthetic*" if m.is_synthetic else "")
                    )


def render_bill_upload_page(
    *,
    config: Optional[AppConfig] = None,
    services: Optional[ServiceBundle] = None,
) -> None:
    """Render the Upload Medicine Bill workflow (upload, OCR, review, confirm, verify)."""
    render_section_header(
        "Upload Medicine Bill",
        "Upload a digital or scanned pharmacy bill (PDF, JPG, JPEG, PNG) for in-memory extraction, review, and bulk batch verification.",
        eyebrow="Medicine Traceability",
    )

    if config is not None and config.mode is AppMode.DATABRICKS and services is not None and not services.is_available:
        render_unavailable_state(
            "Databricks verification backend UNAVAILABLE",
            services.init_error
            or "Databricks SQL backend is unavailable; in-memory bill upload and local OCR remain available.",
        )

    st.markdown(
        '<div class="bt-trust-box">'
        '<div class="bt-trust-title">Privacy &amp; In-Memory Processing Notice</div>'
        '<ul class="bt-trust-list">'
        "<li><strong>In-memory only:</strong> Uploaded bills are processed strictly in memory and are <strong>not</strong> stored in Databricks, disk, or persistent storage.</li>"
        "<li><strong>Temporary session state:</strong> Extracted text remains temporarily in Streamlit session memory only until you click Clear / Reset, upload a new file, or your session expires.</li>"
        "<li><strong>Local OCR only:</strong> Scanned PDFs and images are processed locally with RapidOCR — no external or cloud OCR services are used.</li>"
        "<li><strong>Supported formats &amp; limit:</strong> PDF, JPG, JPEG, PNG — maximum <strong>10 MiB</strong> per file (up to 50 medicine entries).</li>"
        "<li><strong>Confirmation required:</strong> Unconfirmed entries never reach batch verification, and neither a match nor absence of a match proves authenticity or safety.</li>"
        "</ul>"
        "</div>",
        unsafe_allow_html=True,
    )

    nonce = int(st.session_state.get(KEY_BILL_UPLOADER_NONCE, 0))
    ctrl_left, ctrl_right = st.columns([3.5, 1.0], vertical_alignment="bottom")
    with ctrl_left:
        uploaded = st.file_uploader(
            "Select Medicine Bill (PDF, JPG, JPEG, PNG — max 10 MiB)",
            type=["pdf", "jpg", "jpeg", "png"],
            accept_multiple_files=False,
            key=f"bt_bill_uploader_{nonce}",
            help="Files are validated by signature and processed in memory only.",
        )
    with ctrl_right:
        if st.button("Clear / Reset", key="bt_bill_clear_btn", width="stretch"):
            clear_bill_upload_state(reset_uploader=True)
            st.rerun()

    if uploaded is not None:
        st.session_state["bt_bill_from_uploader"] = True
        raw_bytes = uploaded.getvalue()
        file_sig = (
            uploaded.name,
            len(raw_bytes),
            hashlib.sha256(raw_bytes).hexdigest() if raw_bytes else "",
        )

        if st.session_state.get(KEY_BILL_UPLOAD_SIG) != file_sig:
            clear_bill_upload_state(reset_uploader=False)
            with st.spinner("Validating file and running in-memory extraction / local RapidOCR..."):
                result = extract_bill_from_bytes(uploaded.name, raw_bytes)
            parsed_result = parse_bill_extraction_result(result)
            st.session_state[KEY_BILL_UPLOAD_SIG] = file_sig
            st.session_state[KEY_BILL_EXTRACTION] = result
            st.session_state[KEY_BILL_PARSED] = parsed_result
        else:
            result = st.session_state.get(KEY_BILL_EXTRACTION)
            parsed_result = st.session_state.get(KEY_BILL_PARSED)
    else:
        if st.session_state.pop("bt_bill_from_uploader", False):
            clear_bill_upload_state(reset_uploader=False)
        result = st.session_state.get(KEY_BILL_EXTRACTION)
        parsed_result = st.session_state.get(KEY_BILL_PARSED)
        if result is None:
            render_empty_state(
                "No medicine bill uploaded",
                "Upload a PDF, JPG, JPEG, or PNG pharmacy bill (up to 10 MiB) to extract medicine entries, review them, and verify batch numbers.",
            )
            return

    if not isinstance(result, BillExtractionResult):
        render_error_panel("Extraction state invalid", "Please click Clear / Reset and upload the file again.")
        return
    if not isinstance(parsed_result, BillExtractionBatchResult):
        parsed_result = parse_bill_extraction_result(result)
        st.session_state[KEY_BILL_PARSED] = parsed_result

    if result.extraction_status == STATUS_OCR_UNAVAILABLE:
        st.warning(
            result.error_detail
            or "Local OCR (RapidOCR) is unavailable in this environment. Digital PDFs remain supported."
        )
    elif result.extraction_status in (STATUS_ENCRYPTED, STATUS_CORRUPTED, STATUS_ERROR):
        render_error_panel(
            f"Bill extraction failed ({result.extraction_status})",
            result.error_detail or "The uploaded file could not be validated or extracted.",
        )

    status_badge = status_badge_html(result.extraction_status, _status_tone(result.extraction_status))
    method_badge = status_badge_html(_method_label(result.extraction_method), "info")
    ai_badge_tone = "ok" if parsed_result.ai_fallback_status == AI_STATUS_APPLIED else ("warn" if parsed_result.ai_fallback_status == AI_STATUS_UNAVAILABLE else "info")
    ai_badge = status_badge_html(f"AI Fallback: {parsed_result.ai_fallback_status}", ai_badge_tone)
    st.markdown(
        '<div class="bt-mode-banner bt-mode-dbx">'
        f"{status_badge} {method_badge} {ai_badge}"
        f"<span><strong>{html.escape(result.filename)}</strong> "
        f"({result.file_size_bytes:,} bytes / max {MAX_BILL_UPLOAD_BYTES // (1024 * 1024)} MiB)</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    conf_str = (
        f"{result.average_confidence:.1%}"
        if result.average_confidence is not None
        else "N/A (Digital PDF or unavailable)"
    )
    render_kv_panel(
        [
            ("Filename", result.filename),
            ("Detected Type", result.file_type.upper()),
            ("Extraction Status", result.extraction_status),
            ("Extraction Method", _method_label(result.extraction_method)),
            ("Pages Processed", str(result.page_count)),
            ("Average OCR Confidence", conf_str),
            ("Detected Medicine Entries", f"{len(parsed_result.entries)} (Truncated: {parsed_result.truncated_count})"),
            ("AI Fallback Status", parsed_result.ai_fallback_status),
        ],
        title="Extraction Summary (In-Memory Session Only)",
        subtle=True,
    )

    if parsed_result.truncated_count > 0:
        st.warning(
            f"Bill extraction is capped at 50 medicine entries ({parsed_result.truncated_count} additional candidate lines were truncated)."
        )

    # Editable Medicine Review Table + Explicit Confirmation Gate.
    st.subheader("Review Extracted Medicine Entries")
    if not parsed_result.entries:
        render_empty_state(
            "No medicine entries detected",
            "No structured medicine lines were detected in the extracted text. You can inspect the page preview below.",
        )
    else:
        review_df = _build_review_dataframe(parsed_result)
        edited_df = st.data_editor(
            review_df,
            key=f"bt_bill_review_editor_{nonce}",
            width="stretch",
            hide_index=True,
            column_config={
                "entry_id": None,
                "Verify": st.column_config.CheckboxColumn("Verify", default=False),
                "Medicine Name": st.column_config.TextColumn("Medicine Name"),
                "Batch Number": st.column_config.TextColumn("Batch Number"),
                "Manufacturer": st.column_config.TextColumn("Manufacturer"),
                "Expiry Date": st.column_config.TextColumn("Expiry Date"),
                "Quantity": st.column_config.TextColumn("Quantity"),
                "Page": st.column_config.NumberColumn("Page", disabled=True),
                "Method": st.column_config.TextColumn("Method", disabled=True),
                "Confidence": st.column_config.TextColumn("Confidence", disabled=True),
                "Flags": st.column_config.TextColumn("Flags", disabled=True),
            },
            disabled=["Page", "Method", "Confidence", "Flags"],
        )

        updated_parsed, selected_ids, blocked_missing = _apply_review_edits(parsed_result, edited_df)
        current_sig = _review_table_signature(edited_df)
        prev_sig = st.session_state.get(KEY_BILL_REVIEW_SIG)
        confirm_key = f"bt_bill_confirm_chk_{nonce}"

        if prev_sig is not None and prev_sig != current_sig:
            st.session_state.pop(KEY_BILL_VERIFICATION, None)
            st.session_state.pop(KEY_BILL_REVIEW_SIG, None)
            st.session_state[confirm_key] = False
            st.info("Review table changed — previous verification cleared. Please confirm again before verifying.")

        if blocked_missing > 0:
            st.warning(
                f"{blocked_missing} selected row(s) have a missing batch number and cannot be verified until a valid batch number is entered."
            )

        confirm_checked = st.checkbox(
            "I have reviewed the extracted medicine entries above and confirm they match my bill.",
            key=confirm_key,
        )

        can_verify = bool(
            confirm_checked
            and selected_ids
            and services is not None
            and services.is_available
            and services.search is not None
        )
        if st.button(
            f"Confirm & Verify Selected Batches ({len(selected_ids)})",
            key=f"bt_bill_verify_btn_{nonce}",
            type="primary",
            disabled=not can_verify,
        ):
            try:
                verifier = BulkBillVerificationService(services.search)  # type: ignore[arg-type]
                with st.spinner("Verifying confirmed batch numbers against indexed records..."):
                    v_res = verifier.verify_bill_entries(
                        updated_parsed,
                        confirmed_entry_ids=selected_ids,
                    )
                st.session_state[KEY_BILL_VERIFICATION] = v_res
                st.session_state[KEY_BILL_REVIEW_SIG] = current_sig
            except Exception as exc:
                render_error_panel("Bulk verification failed", safe_error_message(exc))

    v_res = st.session_state.get(KEY_BILL_VERIFICATION)
    if isinstance(v_res, BulkVerificationBatchResult):
        _render_verification_results(v_res)

    if result.pages:
        with st.expander("Page-Wise Extracted Text Preview", expanded=False):
            for page in result.pages:
                page_badge = status_badge_html(page.extraction_status, _status_tone(page.extraction_status))
                page_method = status_badge_html(_method_label(page.extraction_method), "info")
                conf_note = (
                    f" | OCR confidence: {page.confidence_score:.1%}"
                    if page.confidence_score is not None
                    else ""
                )
                with st.container(border=True):
                    st.markdown(
                        f"<strong>Page {page.page_number}</strong> &nbsp; {page_badge} {page_method}"
                        f"<span style='font-size:0.82rem;color:#5A606D;'> &nbsp; {page.char_count} chars{conf_note}</span>",
                        unsafe_allow_html=True,
                    )
                    if page.error_detail:
                        st.caption(page.error_detail)
                    if page.extracted_text:
                        preview, preview_truncated = _preview_text(page.extracted_text)
                        st.text_area(
                            f"Extracted text (Page {page.page_number})",
                            value=preview,
                            height=160,
                            disabled=True,
                            key=f"bt_bill_preview_p{page.page_number}_{nonce}",
                            label_visibility="collapsed",
                        )
                        if preview_truncated or page.truncated:
                            st.caption(f"Preview safely truncated to {MAX_PREVIEW_CHARS} characters.")
                    else:
                        st.caption("No readable text extracted for this page.")
