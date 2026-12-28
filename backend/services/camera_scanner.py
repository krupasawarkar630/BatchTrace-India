"""In-memory camera medicine label scanner and verification helper (Milestone 3.1).

Reuses `bill_upload` image validation + `LocalRapidOcrAdapter` and
`BulkBillVerificationService` / `SearchService` without any cloud OCR,
external AI APIs, or disk/Databricks persistence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Optional

from backend.core.normalization import (
    normalize_batch_number,
    normalize_date,
    normalize_whitespace,
)
from backend.services.bill_parser import (
    AI_STATUS_NOT_NEEDED,
    BillExtractionBatchResult,
    ExtractedBillLineItem,
    METHOD_RULE_BASED,
    METHOD_USER_EDITED,
)
from backend.services.bill_upload import (
    ALLOWED_BILL_EXTENSIONS,
    BillExtractionConfig,
    LocalRapidOcrAdapter,
    STATUS_EMPTY,
    STATUS_ERROR,
    STATUS_OCR_COMPLETED,
    STATUS_OCR_UNAVAILABLE,
    extract_bill_from_bytes,
)
from backend.services.bill_verification import (
    BulkBillVerificationService,
    BulkVerificationBatchResult,
)
from backend.services.search import SearchService

_BATCH_RE = re.compile(
    r"(?i)\b(?:batch\s*(?:no|num|number)?|b\.?\s*no\.?|lot\s*(?:no|number)?|b#)\s*[:.#-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9\-/_.]{1,30})"
)

_MFG_DATE_RE = re.compile(
    r"(?i)\b(?:mfg\.?\s*date|mfd\.?\s*date|date\s+of\s+mfg|mfd\.?|mfg\.?)\s*[:.#-]?\s*"
    r"((?:\d{1,2}[/\-.])?\d{1,2}[/\-.]\d{2,4}|[A-Za-z]{3,9}[\s\-/]+\d{2,4}|\d{4}[/\-.]\d{1,2}(?:[/\-.]\d{1,2})?)"
)

_EXP_DATE_RE = re.compile(
    r"(?i)\b(?:exp(?:iry)?(?:\s*date)?|e\.?\s*d\.?)\s*[:.#-]?\s*"
    r"((?:\d{1,2}[/\-.])?\d{1,2}[/\-.]\d{2,4}|[A-Za-z]{3,9}[\s\-/]+\d{2,4}|\d{4}[/\-.]\d{1,2}(?:[/\-.]\d{1,2})?)"
)

_MFG_COMPANY_RE = re.compile(
    r"(?i)\b(?:mfg\.?\s*by|mfd\.?\s*by|mkd\.?\s*by|manufactured\s+by|manufacturer|mfr)\s*[:.#-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9&.,'\-\s]{1,60})"
)

_DOSAGE_LINE_RE = re.compile(
    r"(?i)\b(?:\d+\s*(?:mg|mcg|g|gm|ml|iu)|tab(?:let)?s?|cap(?:sule)?s?|syp|syrup|inj(?:ection)?|cream|ointment|drops?|gel)\b"
)

_NOISE_HEAD_RE = re.compile(
    r"(?i)^(?:batch|b\.?\s*no|lot|mfg|mfd|exp|expiry|mrp|rs\.?|price|incl|store|keep\s+out|schedule|warning|caution|dosage)\b"
)


@dataclass(frozen=True)
class CameraLabelExtraction:
    """Structured in-memory extraction result from a medicine strip/box photo."""

    filename: str
    source_kind: str  # "camera" | "upload_fallback"
    extraction_status: str
    raw_ocr_text: str
    ocr_available: bool
    ocr_confidence: Optional[float]
    medicine_name: Optional[str] = None
    batch_number: Optional[str] = None
    batch_number_normalized: Optional[str] = None
    manufacturer: Optional[str] = None
    manufacturing_date: Optional[str] = None
    manufacturing_date_normalized: Optional[str] = None
    expiry_date: Optional[str] = None
    expiry_date_normalized: Optional[str] = None
    uncertainty_flags: tuple[str, ...] = ()
    field_evidence: dict[str, str] = field(default_factory=dict)
    error_detail: Optional[str] = None


def _clean_opt(val: Optional[str]) -> Optional[str]:
    cleaned = normalize_whitespace(val)
    return cleaned if cleaned else None


def parse_label_ocr_text(
    raw_text: str,
    *,
    filename: str,
    source_kind: str,
    extraction_status: str,
    ocr_available: bool,
    ocr_confidence: Optional[float],
    error_detail: Optional[str] = None,
) -> CameraLabelExtraction:
    """Parse OCR text from a medicine label without inventing missing fields."""
    lines = [normalize_whitespace(ln) or "" for ln in raw_text.splitlines()]
    lines = [ln for ln in lines if ln]

    evidence: dict[str, str] = {}
    flags: list[str] = []

    batch_orig: Optional[str] = None
    batch_norm: Optional[str] = None
    mfg_date_orig: Optional[str] = None
    mfg_date_norm: Optional[str] = None
    exp_date_orig: Optional[str] = None
    exp_date_norm: Optional[str] = None
    mfg_company: Optional[str] = None
    med_name: Optional[str] = None

    for ln in lines:
        if batch_orig is None:
            m = _BATCH_RE.search(ln)
            if m:
                cand = _clean_opt(m.group(1))
                bn = normalize_batch_number(cand)
                if cand and bn:
                    batch_orig = cand
                    batch_norm = bn
                    evidence["batch_number"] = m.group(0).strip()

        if mfg_date_orig is None:
            m = _MFG_DATE_RE.search(ln)
            if m:
                cand = _clean_opt(m.group(1))
                if cand:
                    mfg_date_orig = cand
                    mfg_date_norm = normalize_date(cand).normalized
                    if mfg_date_norm is None:
                        flags.append("AMBIGUOUS_MFG_DATE")
                    evidence["manufacturing_date"] = m.group(0).strip()

        if exp_date_orig is None:
            m = _EXP_DATE_RE.search(ln)
            if m:
                cand = _clean_opt(m.group(1))
                if cand:
                    exp_date_orig = cand
                    exp_date_norm = normalize_date(cand).normalized
                    if exp_date_norm is None:
                        flags.append("AMBIGUOUS_EXPIRY_DATE")
                    evidence["expiry_date"] = m.group(0).strip()

        if mfg_company is None:
            m = _MFG_COMPANY_RE.search(ln)
            if m:
                cand = _clean_opt(m.group(1).strip(" ,;:-"))
                if cand:
                    mfg_company = cand
                    evidence["manufacturer"] = m.group(0).strip()

    # Medicine name: prefer first line with dosage/form or first non-label alphabetic line.
    for ln in lines:
        if _DOSAGE_LINE_RE.search(ln) and not _NOISE_HEAD_RE.search(ln):
            head = _BATCH_RE.split(ln)[0].strip(" ,;:-")
            med_name = _clean_opt(head) or ln
            evidence["medicine_name"] = ln
            break
    if med_name is None:
        for ln in lines:
            if not _NOISE_HEAD_RE.search(ln) and any(ch.isalpha() for ch in ln):
                med_name = ln
                evidence["medicine_name"] = ln
                break

    if batch_orig is None:
        flags.append("MISSING_BATCH_NUMBER")
    if med_name is None:
        flags.append("MISSING_MEDICINE_NAME")
    if mfg_company is None:
        flags.append("MISSING_MANUFACTURER")
    if mfg_date_orig is None:
        flags.append("MISSING_MFG_DATE")
    if exp_date_orig is None:
        flags.append("MISSING_EXPIRY_DATE")
    if ocr_confidence is not None and ocr_confidence < 0.75:
        flags.append("LOW_OCR_CONFIDENCE")

    return CameraLabelExtraction(
        filename=filename,
        source_kind=source_kind,
        extraction_status=extraction_status,
        raw_ocr_text=raw_text,
        ocr_available=ocr_available,
        ocr_confidence=ocr_confidence,
        medicine_name=med_name,
        batch_number=batch_orig,
        batch_number_normalized=batch_norm,
        manufacturer=mfg_company,
        manufacturing_date=mfg_date_orig,
        manufacturing_date_normalized=mfg_date_norm,
        expiry_date=exp_date_orig,
        expiry_date_normalized=exp_date_norm,
        uncertainty_flags=tuple(sorted(set(flags))),
        field_evidence=evidence,
        error_detail=error_detail,
    )


def scan_medicine_label_bytes(
    filename: str,
    data: bytes,
    *,
    source_kind: str = "camera",
    config: Optional[BillExtractionConfig] = None,
    ocr_adapter: Optional[LocalRapidOcrAdapter] = None,
) -> CameraLabelExtraction:
    """Validate an image capture/upload and extract medicine label fields via local RapidOCR."""
    dot_idx = (filename or "").rfind(".")
    ext = (filename or "")[dot_idx:].lower() if dot_idx != -1 else ""
    if ext not in ALLOWED_BILL_EXTENSIONS or ext == ".pdf":
        return CameraLabelExtraction(
            filename=filename or "invalid",
            source_kind=source_kind,
            extraction_status=STATUS_ERROR,
            raw_ocr_text="",
            ocr_available=False,
            ocr_confidence=None,
            error_detail="Only JPG, JPEG, and PNG images are supported for camera/label scanning.",
        )

    ext_res = extract_bill_from_bytes(
        filename,
        data,
        config=config,
        ocr_adapter=ocr_adapter,
    )
    if ext_res.extraction_status in (STATUS_OCR_UNAVAILABLE, STATUS_ERROR, STATUS_EMPTY):
        return CameraLabelExtraction(
            filename=ext_res.filename,
            source_kind=source_kind,
            extraction_status=ext_res.extraction_status,
            raw_ocr_text="",
            ocr_available=ext_res.ocr_available,
            ocr_confidence=ext_res.average_confidence,
            uncertainty_flags=("MISSING_BATCH_NUMBER",),
            error_detail=ext_res.error_detail,
        )

    raw_text = ext_res.pages[0].extracted_text if ext_res.pages else ""
    return parse_label_ocr_text(
        raw_text,
        filename=ext_res.filename,
        source_kind=source_kind,
        extraction_status=ext_res.extraction_status or STATUS_OCR_COMPLETED,
        ocr_available=ext_res.ocr_available,
        ocr_confidence=ext_res.average_confidence,
        error_detail=ext_res.error_detail,
    )


def verify_scanned_label(
    *,
    medicine_name: Optional[str],
    batch_number: Optional[str],
    manufacturer: Optional[str],
    expiry_date: Optional[str],
    raw_ocr_text: str,
    ocr_confidence: Optional[float],
    search_service: SearchService,
    confirmed: bool,
    edited: bool = False,
) -> BulkVerificationBatchResult:
    """Verify a user-confirmed scanned medicine label using BulkBillVerificationService."""
    if not confirmed:
        raise ValueError("Explicit user confirmation is required before verifying a scanned batch.")

    cleaned_med = _clean_opt(medicine_name)
    cleaned_batch = _clean_opt(batch_number)
    cleaned_mfg = _clean_opt(manufacturer)
    cleaned_exp = _clean_opt(expiry_date)
    batch_norm = normalize_batch_number(cleaned_batch)
    exp_norm = normalize_date(cleaned_exp).normalized if cleaned_exp else None

    item = ExtractedBillLineItem(
        entry_id="scan-001",
        page_number=1,
        source_text=raw_ocr_text,
        medicine_name=cleaned_med,
        manufacturer=cleaned_mfg,
        batch_number=cleaned_batch,
        batch_number_normalized=batch_norm,
        expiry_date=cleaned_exp,
        expiry_date_normalized=exp_norm,
        quantity=None,
        extraction_method=METHOD_USER_EDITED if edited else METHOD_RULE_BASED,
        confidence=ocr_confidence if ocr_confidence is not None else 0.0,
    )
    batch = BillExtractionBatchResult(
        entries=(item,),
        total_candidates_detected=1,
        truncated_count=0,
        ai_fallback_status=AI_STATUS_NOT_NEEDED,
    )
    verifier = BulkBillVerificationService(search_service)
    return verifier.verify_bill_entries(batch, confirmed_entry_ids=["scan-001"])


__all__ = [
    "CameraLabelExtraction",
    "parse_label_ocr_text",
    "scan_medicine_label_bytes",
    "verify_scanned_label",
]
