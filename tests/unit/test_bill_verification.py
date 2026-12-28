"""Unit tests for Milestone 2B.2 BulkBillVerificationService."""

from __future__ import annotations

from typing import Optional

import pytest

from backend.core.config import AppMode
from backend.repositories.contracts import BatchSearchItem, PaginationParams
from backend.repositories.exceptions import WarehouseUnavailableError
from backend.services.bill_parser import (
    AI_STATUS_NOT_NEEDED,
    BillExtractionBatchResult,
    ExtractedBillLineItem,
    METHOD_RULE_BASED,
)
from backend.services.bill_verification import (
    BulkBillVerificationService,
    MAX_VERIFICATION_ENTRIES,
    VERIFY_ERROR,
    VERIFY_MATCH_FOUND,
    VERIFY_NO_INDEXED_MATCH,
    VERIFY_SKIPPED_MISSING_BATCH,
    VERIFY_SKIPPED_NOT_CONFIRMED,
)
from backend.services.search import (
    BatchSearchFilters,
    BatchSearchResult,
    INDEXED_SOURCE_NOTICE,
)


def _entry(
    entry_id: str,
    *,
    page: int = 1,
    med: Optional[str] = "Paracetamol 500mg Tab",
    batch: Optional[str] = "SYN-402",
    mfg: Optional[str] = "Synth Pharma",
    exp: Optional[str] = "2027-12",
) -> ExtractedBillLineItem:
    return ExtractedBillLineItem(
        entry_id=entry_id,
        page_number=page,
        source_text=f"{med or ''} Batch: {batch or ''} Mfg: {mfg or ''}",
        medicine_name=med,
        manufacturer=mfg,
        batch_number=batch,
        batch_number_normalized=batch.replace("-", "").upper() if batch else None,
        expiry_date=exp,
        expiry_date_normalized=exp,
        quantity="1 strip",
        extraction_method=METHOD_RULE_BASED,
        confidence=0.9,
    )


def _match_item(
    bid: str,
    *,
    product: str = "Paracetamol 500mg",
    mfg: str = "Synth Pharma",
    batch_orig: str = "SYN-402",
    batch_norm: str = "SYN402",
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
        expiry_date="2027-12",
        failure_reason="Dissolution failure",
        reporting_lab="Synth Lab",
        alert_month="2026-12",
        list_type="NSQ",
        document_id=doc_id,
        original_document_id=doc_id,
        source_id="SYNTH_REG",
        source_url="https://example.invalid/doc.pdf",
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


class _StubSearchService:
    def __init__(
        self,
        responses: dict[str, list[BatchSearchItem] | Exception],
        *,
        data_mode: AppMode = AppMode.DEMO,
    ) -> None:
        self._responses = responses
        self.data_mode = data_mode
        self.calls: list[BatchSearchFilters] = []

    def search_batches(
        self,
        filters: Optional[BatchSearchFilters] = None,
        *,
        pagination: Optional[PaginationParams] = None,
    ) -> BatchSearchResult:
        assert filters is not None
        self.calls.append(filters)
        # Ensure initial query is never filtered by medicine name or manufacturer.
        assert filters.product_name is None
        assert filters.manufacturer is None
        key = filters.batch_query or ""
        outcome = self._responses.get(key, [])
        if isinstance(outcome, Exception):
            raise outcome
        return BatchSearchResult(
            items=tuple(outcome),
            total_count=len(outcome),
            limit=pagination.limit if pagination else 25,
            offset=pagination.offset if pagination else 0,
            has_more=False,
            query_executed=True,
            normalized_batch_query=key,
            data_mode=self.data_mode.value,
            contains_synthetic=any(m.is_synthetic for m in outcome),
            indexed_scope_notice=INDEXED_SOURCE_NOTICE,
        )


def test_confirmed_unconfirmed_unknown_and_missing_batch_handling() -> None:
    parser_res = BillExtractionBatchResult(
        entries=(
            _entry("e1", batch="SYN-402"),
            _entry("e2", batch="SYN-999"),
            _entry("e3", batch=None),
        ),
        total_candidates_detected=3,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    stub = _StubSearchService({"SYN402": [_match_item("b1")]})
    svc = BulkBillVerificationService(stub)  # type: ignore[arg-type]

    res = svc.verify_bill_entries(parser_res, confirmed_entry_ids=["e1", "e3", "unknown-id"])
    assert len(stub.calls) == 1
    assert stub.calls[0].batch_query == "SYN402"
    assert res.unknown_confirmed_ids == ("unknown-id",)
    assert res.unique_batch_queries_executed == 1

    r1, r2, r3 = res.rows
    assert r1.match_status == VERIFY_MATCH_FOUND and r1.match_count == 1
    assert r2.match_status == VERIFY_SKIPPED_NOT_CONFIRMED
    assert r3.match_status == VERIFY_SKIPPED_MISSING_BATCH
    assert "batch_number" in r3.missing_information
    # Original parser_res remains untouched
    assert parser_res.entries[0].batch_number == "SYN-402"


def test_deduplication_shared_batch_multiple_matches_and_mismatches() -> None:
    parser_res = BillExtractionBatchResult(
        entries=(
            _entry("e1", page=1, med="Paracetamol 500mg", batch="SYN-402", mfg="Synth Pharma"),
            _entry("e2", page=2, med="Different Drug 10mg", batch="syn 402", mfg="Other Labs"),
        ),
        total_candidates_detected=2,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    matches = [
        _match_item("b1", product="Paracetamol 500mg", mfg="Synth Pharma", doc_id="doc-1", page=1),
        _match_item("b2", product="Paracetamol 500mg", mfg="Second Pharma", doc_id="doc-2", page=4),
    ]
    stub = _StubSearchService({"SYN402": matches}, data_mode=AppMode.DATABRICKS)
    svc = BulkBillVerificationService(stub)  # type: ignore[arg-type]

    res = svc.verify_bill_entries(parser_res, confirmed_entry_ids=["e1", "e2"])
    # Duplicate normalized batch called SearchService only once.
    assert len(stub.calls) == 1
    assert res.unique_batch_queries_executed == 1
    assert len(res.rows) == 2
    assert res.data_mode == "DATABRICKS"

    r1, r2 = res.rows
    assert r1.entry_id == "e1" and r1.match_count == 2
    assert r1.medicine_name_mismatch is False
    assert r1.manufacturer_mismatch is False

    # Second entry stays distinct and flags both medicine & manufacturer mismatch without discarding matches.
    assert r2.entry_id == "e2" and r2.match_count == 2
    assert r2.medicine_name_mismatch is True
    assert r2.manufacturer_mismatch is True


def test_no_match_and_per_entry_error_isolation() -> None:
    parser_res = BillExtractionBatchResult(
        entries=(
            _entry("e1", batch="ERR-001"),
            _entry("e2", batch="NONE-002"),
            _entry("e3", batch="OK-003"),
        ),
        total_candidates_detected=3,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    stub = _StubSearchService(
        {
            "ERR001": WarehouseUnavailableError("Warehouse stopped"),
            "NONE002": [],
            "OK003": [_match_item("b3", batch_orig="OK-003", batch_norm="OK003")],
        }
    )
    svc = BulkBillVerificationService(stub)  # type: ignore[arg-type]
    res = svc.verify_bill_entries(parser_res, confirmed_entry_ids=["e1", "e2", "e3"])

    assert res.error_count == 1
    assert res.no_match_count == 1
    assert res.match_found_count == 1
    assert res.rows[0].match_status == VERIFY_ERROR
    assert res.rows[0].error_code == "WarehouseUnavailableError"
    assert res.rows[1].match_status == VERIFY_NO_INDEXED_MATCH
    assert res.rows[2].match_status == VERIFY_MATCH_FOUND


def test_max_50_entries_and_invalid_limits() -> None:
    stub = _StubSearchService({})
    for bad in (0, -1, 51, True):
        with pytest.raises(ValueError):
            BulkBillVerificationService(stub, max_entries=bad)  # type: ignore[arg-type]

    svc = BulkBillVerificationService(stub, max_entries=MAX_VERIFICATION_ENTRIES)
    too_many = BillExtractionBatchResult(
        entries=tuple(_entry(f"e{i}", batch=f"B-{i:03d}") for i in range(51)),
        total_candidates_detected=51,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    with pytest.raises(ValueError):
        svc.verify_bill_entries(too_many, confirmed_entry_ids=[])

    # Exact 50-entry boundary succeeds.
    exact_50 = BillExtractionBatchResult(
        entries=tuple(_entry(f"e{i}", batch=f"B-{i:03d}") for i in range(50)),
        total_candidates_detected=50,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    res_50 = svc.verify_bill_entries(exact_50, confirmed_entry_ids=[e.entry_id for e in exact_50.entries])
    assert res_50.total_entries_evaluated == 50
    assert res_50.confirmed_count == 50


def test_generic_shared_tokens_still_flag_mismatch_and_missing_metadata_does_not() -> None:
    parser_res = BillExtractionBatchResult(
        entries=(
            _entry("e_dosage", med="Paracetamol 500mg", batch="SYN-402", mfg="Synth Pharma"),
            _entry("e_missing", med=None, batch="SYN-402", mfg=""),
        ),
        total_candidates_detected=2,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    stub = _StubSearchService(
        {
            "SYN402": [
                _match_item("b1", product="Amoxicillin 500mg", mfg="Apex Pharma"),
            ]
        }
    )
    svc = BulkBillVerificationService(stub)  # type: ignore[arg-type]
    res = svc.verify_bill_entries(parser_res, confirmed_entry_ids=["e_dosage", "e_missing"])

    r_dosage, r_missing = res.rows
    assert r_dosage.medicine_name_mismatch is True
    assert r_dosage.manufacturer_mismatch is True
    assert r_missing.medicine_name_mismatch is False
    assert r_missing.manufacturer_mismatch is False


def test_real_demo_search_service_integration_and_matches_truncated() -> None:
    from backend.repositories.demo import DemoBatchTraceRepository
    from backend.services.search import SearchService

    demo_repo = DemoBatchTraceRepository()
    real_search = SearchService(demo_repo, data_mode=AppMode.DEMO)
    sample_batch = demo_repo.search_batches("SYN", pagination=PaginationParams(limit=5, offset=0)).items[0]

    parser_res = BillExtractionBatchResult(
        entries=(
            _entry(
                "e_real",
                med=sample_batch.product_name,
                batch=sample_batch.batch_number_original,
                mfg=sample_batch.manufacturer,
            ),
            _entry("e_none", med="Other Med", batch="ZZZ-99999", mfg="Other Labs"),
        ),
        total_candidates_detected=2,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    svc = BulkBillVerificationService(real_search)
    res = svc.verify_bill_entries(parser_res, confirmed_entry_ids=["e_real", "e_none"])
    assert res.data_mode == "DEMO"
    assert res.rows[0].match_status == VERIFY_MATCH_FOUND
    assert res.rows[0].match_count >= 1
    assert res.rows[0].matches_truncated is False
    assert res.rows[1].match_status == VERIFY_NO_INDEXED_MATCH
