"""Unit & UI tests for Milestone 3.4 Vendor Notification Draft System."""

from __future__ import annotations

from backend.core.config import AppConfig, AppMode
from backend.services.bill_verification import (
    BatchMatchEvidence,
    BulkVerificationBatchResult,
    BulkVerificationRow,
    VERIFICATION_DISCLAIMER,
    VERIFY_MATCH_FOUND,
    VERIFY_NO_INDEXED_MATCH,
)
from backend.services.search import INDEXED_SOURCE_NOTICE
from backend.services.vendor_notification import (
    NOTIFICATION_SAFETY_DISCLAIMER,
    STATUS_NOT_SENT,
    generate_vendor_notification_draft,
)


def test_valid_discrepancy_draft_and_no_fabricated_values() -> None:
    row = BulkVerificationRow(
        entry_id="e1",
        page_number=1,
        medicine_name="Paracetamol 500mg",
        batch_number_original="SYN-402",
        batch_number_normalized="SYN402",
        manufacturer="Synth Pharma",
        expiry_date="2027-12",
        match_status=VERIFY_MATCH_FOUND,
        match_count=1,
        matches=(
            BatchMatchEvidence(
                batch_record_id="br-1",
                product_name="Amoxicillin 500mg",
                manufacturer="Apex Pharma",
                batch_number_original="SYN-402",
                batch_number_normalized="SYN402",
                document_id="doc-1",
                page_number=2,
                document_title="Synthetic Alert",
                document_agency="Synth Agency",
                failure_reason="Label discrepancy",
                reporting_lab="Synth Lab",
                alert_month="2026-12",
                source_url="https://example.invalid/doc.pdf",
                is_synthetic=True,
                match_rank=0,
                expiry_date="2027-12",
            ),
        ),
        medicine_name_mismatch=True,
        manufacturer_mismatch=True,
        missing_information=(),
        recommended_next_step="Review notice.",
    )
    draft = generate_vendor_notification_draft(row)
    assert draft.status == STATUS_NOT_SENT
    assert "NOT SENT" in draft.subject
    assert "NOT SENT" in draft.body
    assert "Paracetamol 500mg" in draft.body
    assert "SYN-402" in draft.body
    assert "doc-1 (Page 2)" in draft.body
    assert "@" not in draft.body  # Never invents vendor email addresses
    assert "counterfeit" in draft.body.lower()
    assert "not a determination of counterfeit" in draft.body.lower()
    assert draft.safety_disclaimer == NOTIFICATION_SAFETY_DISCLAIMER


def test_missing_vendor_details_and_missing_evidence_draft() -> None:
    row = BulkVerificationRow(
        entry_id="e2",
        page_number=1,
        medicine_name=None,
        batch_number_original="ZZZ-999",
        batch_number_normalized="ZZZ999",
        manufacturer=None,
        expiry_date=None,
        match_status=VERIFY_NO_INDEXED_MATCH,
        match_count=0,
        matches=(),
        medicine_name_mismatch=False,
        manufacturer_mismatch=False,
        missing_information=("medicine_name", "manufacturer"),
        recommended_next_step="Verify officially.",
    )
    draft = generate_vendor_notification_draft(row)
    assert draft.status == STATUS_NOT_SENT
    assert draft.manufacturer == "Unavailable (not recorded)"
    assert draft.medicine_name == "Unavailable (not recorded)"
    assert "No indexed regulatory records matched this batch number." in draft.body
    assert "@" not in draft.body


def test_vendor_notification_ui_copy_and_reset() -> None:
    from streamlit.testing.v1 import AppTest

    from app.state import (
        KEY_BILL_VERIFICATION,
        KEY_NAV,
        KEY_VENDOR_DRAFT_BODY,
        KEY_VENDOR_DRAFT_SUBJECT,
        NAV_VENDOR_NOTIFY,
    )
    import app.main as _app_main

    row = BulkVerificationRow(
        entry_id="e1",
        page_number=1,
        medicine_name="Paracetamol 500mg",
        batch_number_original="SYN-402",
        batch_number_normalized="SYN402",
        manufacturer="Synth Pharma",
        expiry_date="2027-12",
        match_status=VERIFY_NO_INDEXED_MATCH,
        match_count=0,
        matches=(),
        medicine_name_mismatch=False,
        manufacturer_mismatch=False,
        missing_information=(),
        recommended_next_step="Verify officially.",
    )
    v_res = BulkVerificationBatchResult(
        rows=(row,),
        total_entries_evaluated=1,
        confirmed_count=1,
        unique_batch_queries_executed=1,
        match_found_count=0,
        no_match_count=1,
        skipped_count=0,
        error_count=0,
        unknown_confirmed_ids=(),
        data_mode="DEMO",
        contains_synthetic=True,
        indexed_scope_notice=INDEXED_SOURCE_NOTICE,
        verification_disclaimer=VERIFICATION_DISCLAIMER,
    )

    _app_main._TEST_CFG_VN = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)  # type: ignore[attr-defined]
    try:
        at = AppTest.from_string(
            "import app.main as m\n"
            "m.render_app(config_override=m._TEST_CFG_VN)\n"
        )
        at.session_state[KEY_NAV] = NAV_VENDOR_NOTIFY
        at.session_state[KEY_BILL_VERIFICATION] = v_res
        at.run(timeout=20)
        assert not at.exception
        md = "\n".join(el.value for el in at.markdown)
        assert "NOT_SENT" in md
        assert KEY_VENDOR_DRAFT_SUBJECT in at.session_state
        assert KEY_VENDOR_DRAFT_BODY in at.session_state

        # Copy Notification button reveals copyable code block
        copy_btn = next(b for b in at.main.button if b.key == "bt_vendor_copy_btn")
        copy_btn.click().run(timeout=20)
        assert not at.exception
        assert len(at.code) >= 1

        # Reset Draft clears draft session state
        reset_btn = next(b for b in at.main.button if b.key == "bt_vendor_reset_btn")
        reset_btn.click().run(timeout=20)
        assert not at.exception
        assert "bt_vendor_show_copy_block" not in at.session_state
    finally:
        delattr(_app_main, "_TEST_CFG_VN")
