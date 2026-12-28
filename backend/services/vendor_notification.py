"""Evidence-based Vendor Notification Draft System (Milestone 3.4).

Generates editable, strictly session-only clarification request drafts from
existing verification results and indexed evidence. Never invents vendor emails,
never declares a medicine counterfeit, never includes raw bill/OCR text or PII,
and never automatically contacts vendors or authorities.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from backend.services.bill_verification import BulkVerificationRow
from backend.services.suspicious_indicators import (
    SuspiciousIndicatorSummary,
    evaluate_verification_row,
)

STATUS_NOT_SENT = "NOT_SENT"

NOTIFICATION_SAFETY_DISCLAIMER = (
    "DRAFT ONLY — NOT SENT. BatchTrace India never contacts vendors or authorities "
    "automatically and never declares a medicine counterfeit. Review and verify all "
    "evidence before sending any manual clarification request."
)


@dataclass(frozen=True)
class VendorNotificationDraft:
    """Editable, session-only vendor clarification draft grounded in indexed evidence."""

    draft_id: str
    status: str  # Always NOT_SENT
    subject: str
    body: str
    medicine_name: str
    batch_number: str
    manufacturer: str
    observed_discrepancies: tuple[str, ...]
    evidence_references: tuple[str, ...]
    recommended_clarification_request: str
    safety_disclaimer: str


def generate_vendor_notification_draft(
    row: BulkVerificationRow,
    *,
    summary: Optional[SuspiciousIndicatorSummary] = None,
) -> VendorNotificationDraft:
    """Build a professional NOT_SENT clarification draft from `BulkVerificationRow` only."""
    ind_summary = summary if summary is not None else evaluate_verification_row(row)

    med_name = (row.medicine_name or "").strip() or "Unavailable (not recorded)"
    batch_num = (row.batch_number_original or "").strip() or "Unavailable (not recorded)"
    mfg_name = (row.manufacturer or "").strip() or "Unavailable (not recorded)"

    discrepancies: list[str] = []
    if row.medicine_name_mismatch:
        discrepancies.append("Medicine name discrepancy between bill/label and indexed record(s).")
    if row.manufacturer_mismatch:
        discrepancies.append("Manufacturer discrepancy between bill/label and indexed record(s).")
    for ind in ind_summary.indicators:
        line = f"[{ind.level}] {ind.title}: {ind.reason}"
        if line not in discrepancies:
            discrepancies.append(line)
    if not discrepancies:
        discrepancies.append(
            f"Verification status: {row.match_status} (no automated discrepancy flags raised)."
        )

    evidence_refs: list[str] = []
    for m in row.matches[:10]:
        ref = (
            f"Doc {m.document_id} (Page {m.page_number}) | "
            f"Batch Record {m.batch_record_id} | "
            f"Product: {m.product_name} | Mfg: {m.manufacturer}"
        )
        if m.failure_reason:
            ref += f" | Stated Reason: {m.failure_reason}"
        if m.is_synthetic:
            ref += " [SYNTHETIC DEMO]"
        evidence_refs.append(ref)
    if not evidence_refs:
        evidence_refs.append("No indexed regulatory records matched this batch number.")

    clarification_req = (
        "Please confirm the batch manufacturing details, licensed manufacturer name, "
        "and distribution provenance for the batch referenced above, and clarify any "
        "apparent discrepancy against the cited public regulatory notice(s)."
    )

    subject = f"[DRAFT — NOT SENT] Batch Clarification Request: {med_name} (Batch {batch_num})"
    body_lines = [
        "STATUS: DRAFT — NOT SENT (Manual review required before external use)",
        "Recipient: [Enter verified vendor / manufacturer contact manually]",
        "",
        "Dear Quality & Regulatory Compliance Team,",
        "",
        "We are requesting clarification regarding the following medicine batch entry:",
        f"- Medicine Name: {med_name}",
        f"- Batch Number: {batch_num}",
        f"- Manufacturer (as recorded): {mfg_name}",
        f"- Verification Status: {row.match_status}",
        "",
        "Observed Discrepancy / Indicators:",
        *[f"- {d}" for d in discrepancies],
        "",
        "Indexed Evidence References:",
        *[f"- {r}" for r in evidence_refs],
        "",
        "Recommended Clarification Request:",
        clarification_req,
        "",
        "Notice: This draft is based solely on indexed public records, which may be "
        "incomplete. A discrepancy or indexed match is not a determination of counterfeit "
        "status or product safety.",
    ]

    return VendorNotificationDraft(
        draft_id=f"draft-{row.entry_id}",
        status=STATUS_NOT_SENT,
        subject=subject,
        body="\n".join(body_lines),
        medicine_name=med_name,
        batch_number=batch_num,
        manufacturer=mfg_name,
        observed_discrepancies=tuple(discrepancies),
        evidence_references=tuple(evidence_refs),
        recommended_clarification_request=clarification_req,
        safety_disclaimer=NOTIFICATION_SAFETY_DISCLAIMER,
    )


__all__ = [
    "NOTIFICATION_SAFETY_DISCLAIMER",
    "STATUS_NOT_SENT",
    "VendorNotificationDraft",
    "generate_vendor_notification_draft",
]
