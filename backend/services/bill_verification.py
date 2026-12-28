"""Bulk medicine batch verification service (Milestone 2B.2).

Connects confirmed `BillExtractionBatchResult` entries from Milestone 2B.1 to the
existing `SearchService.search_batches()` layer without touching Databricks directly.

Safety & honesty rules:
- Verifies ONLY entries whose `entry_id` is explicitly in `confirmed_entry_ids`.
- Skips entries with missing/empty normalized batch numbers.
- Deduplicates identical normalized batch-number queries within a single run while
  keeping every original bill entry distinct in the output.
- Never filters initial search by medicine name or manufacturer; compares them
  post-search and flags discrepancies without discarding matches.
- Never claims a match or non-match proves medicine authenticity, safety, or
  counterfeit status.
- Never persists uploaded bill data or logs raw bill text.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
from typing import Iterable, Optional

from backend.core.normalization import normalize_batch_number, normalize_whitespace
from backend.repositories.contracts import BatchSearchItem, MAX_PAGE_SIZE, PaginationParams
from backend.repositories.exceptions import RepositoryError
from backend.services.bill_parser import BillExtractionBatchResult, ExtractedBillLineItem
from backend.services.search import (
    BatchSearchFilters,
    BatchSearchResult,
    INDEXED_SOURCE_NOTICE,
    SearchService,
)

logger = logging.getLogger("batchtrace.bill_verification")

MAX_VERIFICATION_ENTRIES = 50

VERIFY_MATCH_FOUND = "MATCH_FOUND"
VERIFY_NO_INDEXED_MATCH = "NO_INDEXED_MATCH"
VERIFY_SKIPPED_MISSING_BATCH = "SKIPPED_MISSING_BATCH"
VERIFY_SKIPPED_NOT_CONFIRMED = "SKIPPED_NOT_CONFIRMED"
VERIFY_ERROR = "ERROR"

VERIFICATION_DISCLAIMER = (
    "Verification compares confirmed batch numbers only against indexed regulatory "
    "records currently in BatchTrace India. A matching record is NOT proof of "
    "counterfeit or safety, and no indexed match is NOT proof of authenticity."
)


@dataclass(frozen=True)
class BatchMatchEvidence:
    """Safe evidence reference for one indexed batch record match."""

    batch_record_id: str
    product_name: str
    manufacturer: str
    batch_number_original: str
    batch_number_normalized: str
    document_id: str
    page_number: int
    document_title: Optional[str]
    document_agency: Optional[str]
    failure_reason: Optional[str]
    reporting_lab: Optional[str]
    alert_month: Optional[str]
    source_url: Optional[str]
    is_synthetic: bool
    match_rank: Optional[int]
    expiry_date: Optional[str] = None


@dataclass(frozen=True)
class BulkVerificationRow:
    """Verification outcome for one bill line item (never merged across entries)."""

    entry_id: str
    page_number: int
    medicine_name: Optional[str]
    batch_number_original: Optional[str]
    batch_number_normalized: Optional[str]
    manufacturer: Optional[str]
    expiry_date: Optional[str]
    match_status: str
    match_count: int
    matches: tuple[BatchMatchEvidence, ...]
    medicine_name_mismatch: bool
    manufacturer_mismatch: bool
    missing_information: tuple[str, ...]
    recommended_next_step: str
    matches_truncated: bool = False
    error_code: Optional[str] = None
    error_detail: Optional[str] = None


@dataclass(frozen=True)
class BulkVerificationBatchResult:
    """Consolidated verification report for all entries in an uploaded bill."""

    rows: tuple[BulkVerificationRow, ...]
    total_entries_evaluated: int
    confirmed_count: int
    unique_batch_queries_executed: int
    match_found_count: int
    no_match_count: int
    skipped_count: int
    error_count: int
    unknown_confirmed_ids: tuple[str, ...]
    data_mode: str
    contains_synthetic: bool
    indexed_scope_notice: str
    verification_disclaimer: str


def _to_evidence(item: BatchSearchItem) -> BatchMatchEvidence:
    return BatchMatchEvidence(
        batch_record_id=item.batch_record_id,
        product_name=item.product_name,
        manufacturer=item.manufacturer,
        batch_number_original=item.batch_number_original,
        batch_number_normalized=item.batch_number_normalized,
        document_id=item.document_id,
        page_number=item.page_number,
        document_title=item.document_title,
        document_agency=item.document_agency,
        failure_reason=item.failure_reason,
        reporting_lab=item.reporting_lab,
        alert_month=item.alert_month,
        source_url=item.source_url,
        is_synthetic=item.is_synthetic,
        match_rank=item.match_rank,
        expiry_date=item.expiry_date,
    )


_GENERIC_COMPARE_TOKENS = frozenset(
    {
        "tab",
        "tabs",
        "tablet",
        "tablets",
        "cap",
        "caps",
        "capsule",
        "capsules",
        "syp",
        "syrup",
        "inj",
        "injection",
        "oint",
        "ointment",
        "cream",
        "gel",
        "drops",
        "susp",
        "suspension",
        "powder",
        "inhaler",
        "pharma",
        "pharmaceutical",
        "pharmaceuticals",
        "lab",
        "labs",
        "laboratory",
        "laboratories",
        "healthcare",
        "health",
        "care",
        "lifesciences",
        "biotech",
        "pvt",
        "private",
        "ltd",
        "limited",
        "llp",
        "inc",
        "corp",
        "company",
        "india",
        "industries",
        "usp",
    }
)
_DOSAGE_TOKEN_RE = re.compile(r"^\d+(?:\.\d+)?(?:mg|mcg|g|gm|ml|iu|%)?$")


def _norm_compare(value: Optional[str]) -> Optional[str]:
    cleaned = normalize_whitespace(value)
    return cleaned.lower() if cleaned else None


def _meaningful_tokens(norm_text: str) -> set[str]:
    raw_tokens = re.split(r"[\s\-/.,()]+", norm_text)
    return {
        tok
        for tok in raw_tokens
        if len(tok) >= 3 and tok not in _GENERIC_COMPARE_TOKENS and not _DOSAGE_TOKEN_RE.fullmatch(tok)
    }


def _texts_compatible(bill_value: Optional[str], indexed_values: Iterable[Optional[str]]) -> bool:
    """Return True if bill_value is absent or shares meaningful non-generic tokens with a match."""
    norm_bill = _norm_compare(bill_value)
    if norm_bill is None:
        return True
    bill_tokens = _meaningful_tokens(norm_bill)
    for cand in indexed_values:
        norm_cand = _norm_compare(cand)
        if not norm_cand:
            continue
        if norm_bill in norm_cand or norm_cand in norm_bill:
            return True
        cand_tokens = _meaningful_tokens(norm_cand)
        if bill_tokens and cand_tokens and (bill_tokens & cand_tokens):
            return True
    return False


def _missing_info_for_entry(entry: ExtractedBillLineItem) -> tuple[str, ...]:
    missing: list[str] = []
    if not entry.medicine_name:
        missing.append("medicine_name")
    if not normalize_batch_number(entry.batch_number):
        missing.append("batch_number")
    if not entry.manufacturer:
        missing.append("manufacturer")
    if not entry.expiry_date:
        missing.append("expiry_date")
    return tuple(missing)


class BulkBillVerificationService:
    """Verifies explicitly confirmed bill entries via `SearchService.search_batches()`."""

    def __init__(
        self,
        search_service: SearchService,
        *,
        max_entries: int = MAX_VERIFICATION_ENTRIES,
    ) -> None:
        if (
            isinstance(max_entries, bool)
            or not isinstance(max_entries, int)
            or not (1 <= max_entries <= MAX_VERIFICATION_ENTRIES)
        ):
            raise ValueError(
                f"max_entries must be an integer between 1 and {MAX_VERIFICATION_ENTRIES}."
            )
        self._search_service = search_service
        self._max_entries = max_entries

    @property
    def max_entries(self) -> int:
        return self._max_entries

    def verify_bill_entries(
        self,
        batch_result: BillExtractionBatchResult,
        *,
        confirmed_entry_ids: Iterable[str],
    ) -> BulkVerificationBatchResult:
        """Verify only explicitly confirmed entries using deduplicated batch queries."""
        if len(batch_result.entries) > self._max_entries:
            raise ValueError(
                f"Bill contains {len(batch_result.entries)} entries, exceeding max_entries={self._max_entries}."
            )

        confirmed_set = {
            str(eid).strip()
            for eid in confirmed_entry_ids
            if isinstance(eid, str) and eid.strip()
        }
        valid_ids = {e.entry_id for e in batch_result.entries}
        unknown_ids = tuple(sorted(confirmed_set - valid_ids))

        query_cache: dict[str, tuple[Optional[BatchSearchResult], Optional[tuple[str, str]]]] = {}
        rows: list[BulkVerificationRow] = []
        match_found_count = 0
        no_match_count = 0
        skipped_count = 0
        error_count = 0
        contains_synthetic = False
        data_mode = getattr(getattr(self._search_service, "data_mode", None), "value", "UNKNOWN")

        for entry in batch_result.entries:
            missing_info = _missing_info_for_entry(entry)
            norm_batch = normalize_batch_number(entry.batch_number)

            if entry.entry_id not in confirmed_set:
                skipped_count += 1
                rows.append(
                    BulkVerificationRow(
                        entry_id=entry.entry_id,
                        page_number=entry.page_number,
                        medicine_name=entry.medicine_name,
                        batch_number_original=entry.batch_number,
                        batch_number_normalized=norm_batch,
                        manufacturer=entry.manufacturer,
                        expiry_date=entry.expiry_date,
                        match_status=VERIFY_SKIPPED_NOT_CONFIRMED,
                        match_count=0,
                        matches=(),
                        medicine_name_mismatch=False,
                        manufacturer_mismatch=False,
                        missing_information=missing_info,
                        recommended_next_step="Confirm this entry in the review table before verification.",
                    )
                )
                continue

            if norm_batch is None:
                skipped_count += 1
                rows.append(
                    BulkVerificationRow(
                        entry_id=entry.entry_id,
                        page_number=entry.page_number,
                        medicine_name=entry.medicine_name,
                        batch_number_original=entry.batch_number,
                        batch_number_normalized=None,
                        manufacturer=entry.manufacturer,
                        expiry_date=entry.expiry_date,
                        match_status=VERIFY_SKIPPED_MISSING_BATCH,
                        match_count=0,
                        matches=(),
                        medicine_name_mismatch=False,
                        manufacturer_mismatch=False,
                        missing_information=missing_info,
                        recommended_next_step="Enter a valid batch number from the physical medicine strip or bill to verify.",
                    )
                )
                continue

            if norm_batch not in query_cache:
                try:
                    search_res = self._search_service.search_batches(
                        BatchSearchFilters(batch_query=norm_batch),
                        pagination=PaginationParams(limit=MAX_PAGE_SIZE, offset=0),
                    )
                    query_cache[norm_batch] = (search_res, None)
                except RepositoryError as exc:
                    logger.warning("Bulk verification batch query failed (%s).", type(exc).__name__)
                    query_cache[norm_batch] = (
                        None,
                        (type(exc).__name__, "Repository could not complete batch lookup."),
                    )
                except Exception as exc:
                    logger.warning("Unexpected bulk verification error (%s).", type(exc).__name__)
                    query_cache[norm_batch] = (
                        None,
                        (type(exc).__name__, "Unexpected error during batch verification."),
                    )

            search_res, err_pair = query_cache[norm_batch]
            if err_pair is not None or search_res is None:
                error_count += 1
                err_code, err_detail = err_pair or ("VerificationError", "Batch lookup failed.")
                rows.append(
                    BulkVerificationRow(
                        entry_id=entry.entry_id,
                        page_number=entry.page_number,
                        medicine_name=entry.medicine_name,
                        batch_number_original=entry.batch_number,
                        batch_number_normalized=norm_batch,
                        manufacturer=entry.manufacturer,
                        expiry_date=entry.expiry_date,
                        match_status=VERIFY_ERROR,
                        match_count=0,
                        matches=(),
                        medicine_name_mismatch=False,
                        manufacturer_mismatch=False,
                        missing_information=missing_info,
                        recommended_next_step="Retry verification later or run manual Batch Search.",
                        error_code=err_code,
                        error_detail=err_detail,
                    )
                )
                continue

            if search_res.data_mode:
                data_mode = search_res.data_mode
            if search_res.contains_synthetic:
                contains_synthetic = True

            if not search_res.items:
                no_match_count += 1
                rows.append(
                    BulkVerificationRow(
                        entry_id=entry.entry_id,
                        page_number=entry.page_number,
                        medicine_name=entry.medicine_name,
                        batch_number_original=entry.batch_number,
                        batch_number_normalized=norm_batch,
                        manufacturer=entry.manufacturer,
                        expiry_date=entry.expiry_date,
                        match_status=VERIFY_NO_INDEXED_MATCH,
                        match_count=0,
                        matches=(),
                        medicine_name_mismatch=False,
                        manufacturer_mismatch=False,
                        missing_information=missing_info,
                        recommended_next_step=(
                            "No indexed regulatory record matched this batch number. "
                            "Absence of a record does not prove safety or counterfeit status; verify with official sources."
                        ),
                    )
                )
                continue

            match_found_count += 1
            evidences = tuple(_to_evidence(m) for m in search_res.items)
            med_mismatch = bool(entry.medicine_name) and not _texts_compatible(
                entry.medicine_name, (m.product_name for m in search_res.items)
            )
            mfg_mismatch = bool(entry.manufacturer) and not _texts_compatible(
                entry.manufacturer, (m.manufacturer for m in search_res.items)
            )
            if med_mismatch or mfg_mismatch:
                next_step = (
                    "Indexed batch match found with product/manufacturer discrepancy; "
                    "review linked evidence documents and verify against official regulatory notices."
                )
            else:
                next_step = (
                    "Indexed batch match found; inspect the linked regulatory notice and page evidence "
                    "(a match alone does not prove authenticity or safety)."
                )

            rows.append(
                BulkVerificationRow(
                    entry_id=entry.entry_id,
                    page_number=entry.page_number,
                    medicine_name=entry.medicine_name,
                    batch_number_original=entry.batch_number,
                    batch_number_normalized=norm_batch,
                    manufacturer=entry.manufacturer,
                    expiry_date=entry.expiry_date,
                    match_status=VERIFY_MATCH_FOUND,
                    match_count=len(evidences),
                    matches=evidences,
                    medicine_name_mismatch=med_mismatch,
                    manufacturer_mismatch=mfg_mismatch,
                    missing_information=missing_info,
                    recommended_next_step=next_step,
                    matches_truncated=bool(search_res.has_more),
                )
            )

        return BulkVerificationBatchResult(
            rows=tuple(rows),
            total_entries_evaluated=len(batch_result.entries),
            confirmed_count=len(confirmed_set & valid_ids),
            unique_batch_queries_executed=len(query_cache),
            match_found_count=match_found_count,
            no_match_count=no_match_count,
            skipped_count=skipped_count,
            error_count=error_count,
            unknown_confirmed_ids=unknown_ids,
            data_mode=data_mode,
            contains_synthetic=contains_synthetic,
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
            verification_disclaimer=VERIFICATION_DISCLAIMER,
        )


__all__ = [
    "BatchMatchEvidence",
    "BulkBillVerificationService",
    "BulkVerificationBatchResult",
    "BulkVerificationRow",
    "MAX_VERIFICATION_ENTRIES",
    "VERIFICATION_DISCLAIMER",
    "VERIFY_ERROR",
    "VERIFY_MATCH_FOUND",
    "VERIFY_NO_INDEXED_MATCH",
    "VERIFY_SKIPPED_MISSING_BATCH",
    "VERIFY_SKIPPED_NOT_CONFIRMED",
]
