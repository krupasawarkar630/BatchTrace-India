"""Centralized, explainable suspicious batch indicator service (Milestone 3.2).

Evaluates only actual indexed records and user-confirmed inputs without
inventing alerts, contacting vendors, or labeling medicines counterfeit.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Optional, Sequence

from backend.core.normalization import (
    normalize_batch_number,
    normalize_date,
    normalize_whitespace,
)
from backend.repositories.contracts import BatchSearchItem
from backend.services.bill_verification import (
    BatchMatchEvidence,
    BulkVerificationRow,
    VERIFY_MATCH_FOUND,
    VERIFY_NO_INDEXED_MATCH,
    _texts_compatible,
)

LEVEL_INFO = "INFO"
LEVEL_REVIEW_REQUIRED = "REVIEW_REQUIRED"
LEVEL_HIGH_CONCERN = "HIGH_CONCERN"

_LEVEL_RANK = {
    LEVEL_INFO: 0,
    LEVEL_REVIEW_REQUIRED: 1,
    LEVEL_HIGH_CONCERN: 2,
}

IND_MEDICINE_NAME_MISMATCH = "MEDICINE_NAME_MISMATCH"
IND_MANUFACTURER_MISMATCH = "MANUFACTURER_MISMATCH"
IND_BATCH_NUMBER_MISMATCH = "BATCH_NUMBER_MISMATCH"
IND_EXPIRY_DATE_INCONSISTENCY = "EXPIRY_DATE_INCONSISTENCY"
IND_CONFLICTING_BATCH_RECORDS = "CONFLICTING_BATCH_RECORDS"
IND_MULTIPLE_INCONSISTENT_RECORDS = "MULTIPLE_INCONSISTENT_RECORDS"
IND_MISSING_VERIFICATION_EVIDENCE = "MISSING_VERIFICATION_EVIDENCE"

INDICATOR_SAFETY_DISCLAIMER = (
    "Indicators highlight potential discrepancies or incomplete evidence for human review. "
    "Indexed data may be incomplete; a discrepancy or missing record is NOT proof of counterfeit or safety."
)


@dataclass(frozen=True)
class SuspiciousIndicator:
    """Single explainable indicator with evidence source and recommended next action."""

    indicator_type: str
    level: str  # INFO | REVIEW_REQUIRED | HIGH_CONCERN
    title: str
    reason: str
    evidence_source: str
    compared_values: dict[str, Optional[str]]
    recommended_next_action: str


@dataclass(frozen=True)
class SuspiciousIndicatorSummary:
    """Consolidated indicator summary for a verification row, batch, or result set."""

    indicators: tuple[SuspiciousIndicator, ...]
    highest_level: str
    high_concern_count: int
    review_required_count: int
    info_count: int
    summary_label: str
    safety_disclaimer: str = INDICATOR_SAFETY_DISCLAIMER


def _norm_str(val: Optional[str]) -> Optional[str]:
    cleaned = normalize_whitespace(val)
    return cleaned if cleaned else None


def _norm_expiry(val: Optional[str]) -> Optional[str]:
    cleaned = _norm_str(val)
    if not cleaned:
        return None
    parsed = normalize_date(cleaned)
    return parsed.normalized or cleaned.lower()


def _build_summary(indicators: Sequence[SuspiciousIndicator]) -> SuspiciousIndicatorSummary:
    high = sum(1 for i in indicators if i.level == LEVEL_HIGH_CONCERN)
    review = sum(1 for i in indicators if i.level == LEVEL_REVIEW_REQUIRED)
    info = sum(1 for i in indicators if i.level == LEVEL_INFO)

    if high > 0:
        highest = LEVEL_HIGH_CONCERN
        label = "Potential Discrepancy — Needs Review"
    elif review > 0:
        highest = LEVEL_REVIEW_REQUIRED
        label = "Needs Review"
    elif info > 0:
        highest = LEVEL_INFO
        label = "Incomplete Indexed Evidence"
    else:
        highest = LEVEL_INFO
        label = "No Discrepancies Detected"

    return SuspiciousIndicatorSummary(
        indicators=tuple(indicators),
        highest_level=highest,
        high_concern_count=high,
        review_required_count=review,
        info_count=info,
        summary_label=label,
    )


def _evaluate_match_set(
    *,
    matches: Sequence[BatchSearchItem | BatchMatchEvidence],
    submitted_medicine_name: Optional[str],
    submitted_manufacturer: Optional[str],
    submitted_batch_number: Optional[str],
    submitted_expiry_date: Optional[str],
) -> list[SuspiciousIndicator]:
    indicators: list[SuspiciousIndicator] = []
    if not matches:
        return indicators

    sources_str = ", ".join(
        f"{m.document_id} (p.{m.page_number})" for m in matches[:5]
    )
    if len(matches) > 5:
        sources_str += f" (+{len(matches) - 5} more)"

    # 1. Batch number mismatch (e.g., partial-only match or normalized mismatch)
    norm_sub_batch = normalize_batch_number(submitted_batch_number)
    if norm_sub_batch:
        exact_norm = any(m.batch_number_normalized == norm_sub_batch for m in matches)
        if not exact_norm:
            indicators.append(
                SuspiciousIndicator(
                    indicator_type=IND_BATCH_NUMBER_MISMATCH,
                    level=LEVEL_HIGH_CONCERN,
                    title="Potential Batch Number Discrepancy",
                    reason="Submitted batch number did not match any indexed batch number exactly (partial match only).",
                    evidence_source=sources_str,
                    compared_values={
                        "submitted": submitted_batch_number,
                        "indexed": ", ".join(m.batch_number_original for m in matches[:3]),
                    },
                    recommended_next_action="Verify the exact batch number characters on the physical strip against the linked regulatory notice.",
                )
            )

    # 2. Medicine name mismatch
    if _norm_str(submitted_medicine_name) and not _texts_compatible(
        submitted_medicine_name, (m.product_name for m in matches)
    ):
        indicators.append(
            SuspiciousIndicator(
                indicator_type=IND_MEDICINE_NAME_MISMATCH,
                level=LEVEL_HIGH_CONCERN,
                title="Potential Medicine Name Discrepancy",
                reason="Submitted medicine name differs from the product name(s) in indexed records for this batch.",
                evidence_source=sources_str,
                compared_values={
                    "submitted": submitted_medicine_name,
                    "indexed": ", ".join(sorted({m.product_name for m in matches})[:3]),
                },
                recommended_next_action="Needs review: compare the full generic/brand name against the linked regulatory notice.",
            )
        )

    # 3. Manufacturer mismatch
    if _norm_str(submitted_manufacturer) and not _texts_compatible(
        submitted_manufacturer, (m.manufacturer for m in matches)
    ):
        indicators.append(
            SuspiciousIndicator(
                indicator_type=IND_MANUFACTURER_MISMATCH,
                level=LEVEL_HIGH_CONCERN,
                title="Potential Manufacturer Discrepancy",
                reason="Submitted manufacturer differs from the manufacturer(s) in indexed records for this batch.",
                evidence_source=sources_str,
                compared_values={
                    "submitted": submitted_manufacturer,
                    "indexed": ", ".join(sorted({m.manufacturer for m in matches})[:3]),
                },
                recommended_next_action="Needs review: verify the licensed manufacturer name printed on the medicine strip/box.",
            )
        )

    # 4. Expiry date inconsistency (submitted vs indexed)
    sub_exp_norm = _norm_expiry(submitted_expiry_date)
    indexed_expiries = [_norm_expiry(getattr(m, "expiry_date", None)) for m in matches]
    valid_indexed_exp = [e for e in indexed_expiries if e is not None]
    if sub_exp_norm and valid_indexed_exp and sub_exp_norm not in valid_indexed_exp:
        indicators.append(
            SuspiciousIndicator(
                indicator_type=IND_EXPIRY_DATE_INCONSISTENCY,
                level=LEVEL_REVIEW_REQUIRED,
                title="Expiry Date Inconsistency",
                reason="Submitted expiry date does not match the expiry date recorded in indexed batch record(s).",
                evidence_source=sources_str,
                compared_values={
                    "submitted": submitted_expiry_date,
                    "indexed": ", ".join(
                        sorted({str(getattr(m, "expiry_date", "")) for m in matches if getattr(m, "expiry_date", None)})[:3]
                    ),
                },
                recommended_next_action="Needs review: inspect the printed expiry date and the linked regulatory document.",
            )
        )

    # 5. Conflicting indexed records for the same normalized batch
    by_batch: dict[str, list[BatchSearchItem | BatchMatchEvidence]] = defaultdict(list)
    for m in matches:
        by_batch[m.batch_number_normalized].append(m)

    for bnorm, group in by_batch.items():
        if len(group) < 2:
            continue
        distinct_products = {m.product_name.strip().lower() for m in group if m.product_name}
        distinct_mfgs = {m.manufacturer.strip().lower() for m in group if m.manufacturer}
        if len(distinct_products) > 1 or len(distinct_mfgs) > 1:
            indicators.append(
                SuspiciousIndicator(
                    indicator_type=IND_CONFLICTING_BATCH_RECORDS,
                    level=LEVEL_HIGH_CONCERN,
                    title="Conflicting Indexed Records for Same Batch",
                    reason=(
                        f"Multiple indexed records for normalized batch '{bnorm}' report different "
                        "product names or manufacturers."
                    ),
                    evidence_source=", ".join(f"{m.document_id} (p.{m.page_number})" for m in group[:4]),
                    compared_values={
                        "products": ", ".join(sorted({m.product_name for m in group})[:3]),
                        "manufacturers": ", ".join(sorted({m.manufacturer for m in group})[:3]),
                    },
                    recommended_next_action="Open each linked document evidence page to distinguish separate notices sharing a batch number.",
                )
            )
        distinct_exp = {e for e in (_norm_expiry(getattr(m, "expiry_date", None)) for m in group) if e}
        distinct_reasons = {
            (m.failure_reason or "").strip().lower()
            for m in group
            if (m.failure_reason or "").strip()
        }
        if len(distinct_exp) > 1 or len(distinct_reasons) > 1:
            indicators.append(
                SuspiciousIndicator(
                    indicator_type=IND_MULTIPLE_INCONSISTENT_RECORDS,
                    level=LEVEL_REVIEW_REQUIRED,
                    title="Multiple Inconsistent Indexed Records",
                    reason=(
                        f"Multiple indexed records for batch '{bnorm}' show differing expiry dates or failure reasons."
                    ),
                    evidence_source=", ".join(f"{m.document_id} (p.{m.page_number})" for m in group[:4]),
                    compared_values={
                        "expiries": ", ".join(sorted(distinct_exp)[:3]) or None,
                        "failure_reasons": ", ".join(sorted(distinct_reasons)[:2]) or None,
                    },
                    recommended_next_action="Review all linked regulatory pages before drawing any conclusion.",
                )
            )

    # 6. Incomplete verification evidence
    if any(not getattr(m, "failure_reason", None) or not getattr(m, "source_url", None) for m in matches):
        indicators.append(
            SuspiciousIndicator(
                indicator_type=IND_MISSING_VERIFICATION_EVIDENCE,
                level=LEVEL_INFO,
                title="Incomplete Indexed Evidence Metadata",
                reason="One or more matched indexed records are missing optional source URL or failure-reason details.",
                evidence_source=sources_str,
                compared_values={},
                recommended_next_action="Consult official regulator portals to confirm full notice details.",
            )
        )

    return indicators


def evaluate_verification_row(row: BulkVerificationRow) -> SuspiciousIndicatorSummary:
    """Evaluate transparent suspicious indicators for one bill/scan verification row."""
    if row.match_status == VERIFY_NO_INDEXED_MATCH:
        return _build_summary(
            [
                SuspiciousIndicator(
                    indicator_type=IND_MISSING_VERIFICATION_EVIDENCE,
                    level=LEVEL_INFO,
                    title="No Indexed Record Found",
                    reason="No currently indexed regulatory record matched this batch number.",
                    evidence_source="Indexed search (0 matches)",
                    compared_values={"submitted_batch": row.batch_number_original},
                    recommended_next_action=(
                        "Indexed data may be incomplete; absence of a match is not proof of safety or counterfeit. "
                        "Verify with official regulatory or manufacturer sources."
                    ),
                )
            ]
        )

    if row.match_status != VERIFY_MATCH_FOUND:
        return _build_summary([])

    indicators = _evaluate_match_set(
        matches=row.matches,
        submitted_medicine_name=row.medicine_name,
        submitted_manufacturer=row.manufacturer,
        submitted_batch_number=row.batch_number_original,
        submitted_expiry_date=row.expiry_date,
    )
    return _build_summary(indicators)


def evaluate_batch_records(
    items: Sequence[BatchSearchItem],
    *,
    submitted_medicine_name: Optional[str] = None,
    submitted_manufacturer: Optional[str] = None,
    submitted_batch_number: Optional[str] = None,
    submitted_expiry_date: Optional[str] = None,
) -> SuspiciousIndicatorSummary:
    """Evaluate transparent indicators across a set of `BatchSearchItem` records."""
    if not items:
        return _build_summary([])
    indicators = _evaluate_match_set(
        matches=items,
        submitted_medicine_name=submitted_medicine_name,
        submitted_manufacturer=submitted_manufacturer,
        submitted_batch_number=submitted_batch_number,
        submitted_expiry_date=submitted_expiry_date,
    )
    return _build_summary(indicators)


def summarize_indicator_summaries(
    summaries: Sequence[SuspiciousIndicatorSummary],
) -> SuspiciousIndicatorSummary:
    """Aggregate multiple per-entry summaries into one consolidated dashboard summary."""
    all_ind: list[SuspiciousIndicator] = []
    for s in summaries:
        all_ind.extend(s.indicators)
    return _build_summary(all_ind)


__all__ = [
    "INDICATOR_SAFETY_DISCLAIMER",
    "IND_BATCH_NUMBER_MISMATCH",
    "IND_CONFLICTING_BATCH_RECORDS",
    "IND_EXPIRY_DATE_INCONSISTENCY",
    "IND_MANUFACTURER_MISMATCH",
    "IND_MEDICINE_NAME_MISMATCH",
    "IND_MISSING_VERIFICATION_EVIDENCE",
    "IND_MULTIPLE_INCONSISTENT_RECORDS",
    "LEVEL_HIGH_CONCERN",
    "LEVEL_INFO",
    "LEVEL_REVIEW_REQUIRED",
    "SuspiciousIndicator",
    "SuspiciousIndicatorSummary",
    "evaluate_batch_records",
    "evaluate_verification_row",
    "summarize_indicator_summaries",
]
