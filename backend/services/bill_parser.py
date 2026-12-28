"""Hybrid medicine-bill line-item extraction (rule-based primary + optional local Ollama fallback).

Milestone 2B.1:
- Rule-based parser runs first over `BillExtractionResult.pages` in memory.
- Preserves exact `page_number` and verbatim `source_text` without mutating input.
- Caps extracted medicine entries at 50 and records `truncated_count`.
- Optional local Ollama HTTP fallback (stdlib `urllib.request` only; localhost-only)
  assists only on entries with missing or uncertain fields.
- Strict JSON schema validation and same-page `source_text` evidence grounding:
  any AI-suggested value without verifiable evidence in the entry's `source_text`
  is rejected.
- Never logs raw bill text, patient info, or OCR content.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
import re
from typing import Any, Callable, Optional
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from backend.core.normalization import (
    normalize_batch_number,
    normalize_date,
    normalize_whitespace,
)
from backend.services.bill_upload import BillExtractionResult

logger = logging.getLogger("batchtrace.bill_parser")

MAX_BILL_LINE_ITEMS = 50
DEFAULT_OLLAMA_ENDPOINT = "http://localhost:11434/api/generate"
DEFAULT_OLLAMA_MODEL = "qwen2.5:1.5b"
DEFAULT_OLLAMA_TIMEOUT_SECONDS = 5.0

METHOD_RULE_BASED = "rule_based"
METHOD_LOCAL_AI_ASSISTED = "local_ai_assisted"
METHOD_USER_EDITED = "user_edited"

AI_STATUS_NOT_NEEDED = "NOT_NEEDED"
AI_STATUS_APPLIED = "APPLIED"
AI_STATUS_UNAVAILABLE = "UNAVAILABLE"

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

_UNCLEAR_TEXT_VALUES = frozenset(
    {
        "",
        "-",
        "--",
        "na",
        "n/a",
        "nil",
        "none",
        "null",
        "unknown",
        "not available",
        "not mentioned",
        "?",
    }
)

_NON_MEDICINE_LINE_RE = re.compile(
    r"(?i)\b(?:"
    r"invoice(?:\s*no)?|bill\s*(?:no|date)|gst(?:in)?|cgst|sgst|igst|"
    r"sub\s*-?\s*total|grand\s*total|net\s*(?:amount|payable)|total\s*(?:amount|rs)?|"
    r"discount|round\s*off|cash\s*received|balance\s*due|upi|thank\s*you|"
    r"phone|mob(?:ile)?|tel(?:ephone)?|e-?mail|address|pin\s*code|"
    r"dl\s*no|drug\s*lic|reg\s*no|patient\s*name|doctor\s*name"
    r")\b"
)

_DOSAGE_OR_FORM_RE = re.compile(
    r"(?i)\b(?:\d+\s*(?:mg|mcg|g|gm|ml|iu)|"
    r"tab(?:let)?s?|cap(?:sule)?s?|syp|syrup|inj(?:ection)?|"
    r"oint(?:ment)?|cream|gel|drops?|susp(?:ension)?|powder|inhaler)\b"
)

_BATCH_LABEL_RE = re.compile(
    r"(?i)\b(?:batch\s*(?:no|num|number)?|b\.?\s*no\.?|lot\s*(?:no|number)?|b#)\s*[:.#-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9\-/_.]{1,30})"
)

_EXPIRY_LABEL_RE = re.compile(
    r"(?i)\b(?:exp(?:iry)?(?:\s*date)?|e\.?\s*d\.?)\s*[:.#-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9/\-.\s]{2,20}?)"
    r"(?=\s+\b(?:batch|b\.?\s*no|lot|qty|quantity|mfg(?:\s*by)?|mfd(?:\s*by)?|mfr|mkd(?:\s*by)?|mrp|rs)\b|\s*$)"
)

_QTY_LABEL_RE = re.compile(
    r"(?i)\b(?:qty|quantity)\s*[:.#-]?\s*"
    r"(\d+(?:\s*(?:tabs?|tablets?|caps?|capsules?|strips?|bots?|bottles?|nos?|units?|pcs?))?)"
)

_STANDALONE_QTY_RE = re.compile(
    r"(?i)\b(\d+\s*(?:tabs?|tablets?|caps?|capsules?|strips?|bots?|bottles?|nos?|units?|pcs?))\b"
)

_MFG_LABEL_RE = re.compile(
    r"(?i)\b(?:mfg(?:\s*by)?|mfd(?:\s*by)?|mfr|manufacturer|mkd(?:\s*by)?)\s*[:.#-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9&.,'\-\s]{1,50}?)"
    r"(?=\s+\b(?:batch|b\.?\s*no|lot|exp|expiry|qty|quantity|mrp|rs)\b|\s*$)"
)

_FIRST_LABEL_CUTOFF_RE = re.compile(
    r"(?i)\s+(?:\b(?:batch\s*(?:no|num|number)?|b\.?\s*no\.?|lot|exp(?:iry)?|qty|quantity|mfg(?:\s*by)?|mfd(?:\s*by)?|mfr|mkd(?:\s*by)?|mrp|rs\.?)\b|b#)"
)

_SERIAL_PREFIX_RE = re.compile(r"^\s*\d{1,3}[.)]\s+")
_PHONE_OR_PIN_ONLY_RE = re.compile(r"^\s*(?:\+?\d[\d\s\-]{7,})\s*$")


@dataclass(frozen=True)
class FieldEvidence:
    """Provenance and grounding metadata for one extracted field."""

    field_name: str
    value: Optional[str]
    normalized_value: Optional[str]
    evidence_text: Optional[str]
    page_number: int
    source: str  # "rule_based" | "local_ai_assisted"
    confidence: float
    uncertain: bool = False


@dataclass(frozen=True)
class ExtractedBillLineItem:
    """Single medicine entry extracted from an uploaded pharmacy bill."""

    entry_id: str
    page_number: int
    source_text: str
    medicine_name: Optional[str]
    manufacturer: Optional[str]
    batch_number: Optional[str]
    batch_number_normalized: Optional[str]
    expiry_date: Optional[str]
    expiry_date_normalized: Optional[str]
    quantity: Optional[str]
    extraction_method: str
    confidence: float
    field_confidence: dict[str, float] = field(default_factory=dict)
    uncertainty_flags: tuple[str, ...] = ()
    field_evidence: dict[str, FieldEvidence] = field(default_factory=dict)


@dataclass(frozen=True)
class BillExtractionBatchResult:
    """Consolidated hybrid extraction output across all pages of an uploaded bill."""

    entries: tuple[ExtractedBillLineItem, ...]
    total_candidates_detected: int
    truncated_count: int
    ai_fallback_status: str  # NOT_NEEDED | APPLIED | UNAVAILABLE
    ai_model: Optional[str] = None
    notes: tuple[str, ...] = ()


def _clean_text(value: Optional[str]) -> Optional[str]:
    cleaned = normalize_whitespace(value)
    if cleaned is None or cleaned.lower() in _UNCLEAR_TEXT_VALUES:
        return None
    return cleaned


def _is_candidate_medicine_line(line: str) -> bool:
    cleaned = normalize_whitespace(line)
    if not cleaned or len(cleaned) < 4:
        return False
    if _PHONE_OR_PIN_ONLY_RE.fullmatch(cleaned):
        return False
    has_batch_marker = bool(_BATCH_LABEL_RE.search(cleaned))
    if _NON_MEDICINE_LINE_RE.search(cleaned) and not has_batch_marker:
        return False
    return bool(
        has_batch_marker
        or _EXPIRY_LABEL_RE.search(cleaned)
        or _QTY_LABEL_RE.search(cleaned)
        or _DOSAGE_OR_FORM_RE.search(cleaned)
    )


def _extract_medicine_name(line: str) -> Optional[str]:
    stripped = _SERIAL_PREFIX_RE.sub("", line).strip()
    cutoff = _FIRST_LABEL_CUTOFF_RE.search(stripped)
    head = stripped[: cutoff.start()] if cutoff else stripped
    cleaned = _clean_text(head.strip(" ,;:-"))
    if cleaned and not any(ch.isalpha() for ch in cleaned):
        return None
    return cleaned


def _parse_line_rule_based(
    *,
    line: str,
    entry_id: str,
    page_number: int,
    page_confidence: Optional[float],
) -> ExtractedBillLineItem:
    ocr_factor = 1.0 if page_confidence is None else max(0.3, min(1.0, float(page_confidence)))
    flags: list[str] = []
    field_conf: dict[str, float] = {}
    evidence: dict[str, FieldEvidence] = {}

    med_name = _extract_medicine_name(line)
    if med_name:
        conf = round(0.85 * ocr_factor, 4)
        field_conf["medicine_name"] = conf
        evidence["medicine_name"] = FieldEvidence(
            field_name="medicine_name",
            value=med_name,
            normalized_value=med_name,
            evidence_text=med_name,
            page_number=page_number,
            source=METHOD_RULE_BASED,
            confidence=conf,
        )
    else:
        flags.append("MISSING_MEDICINE_NAME")
        field_conf["medicine_name"] = 0.0

    batch_orig: Optional[str] = None
    batch_norm: Optional[str] = None
    batch_match = _BATCH_LABEL_RE.search(line)
    if batch_match:
        raw_batch = _clean_text(batch_match.group(1))
        norm = normalize_batch_number(raw_batch)
        if raw_batch and norm:
            batch_orig = raw_batch
            batch_norm = norm
            conf = round(0.92 * ocr_factor, 4)
            field_conf["batch_number"] = conf
            evidence["batch_number"] = FieldEvidence(
                field_name="batch_number",
                value=batch_orig,
                normalized_value=batch_norm,
                evidence_text=batch_match.group(0).strip(),
                page_number=page_number,
                source=METHOD_RULE_BASED,
                confidence=conf,
            )
    if batch_orig is None:
        flags.append("MISSING_BATCH_NUMBER")
        field_conf["batch_number"] = 0.0

    exp_orig: Optional[str] = None
    exp_norm: Optional[str] = None
    exp_match = _EXPIRY_LABEL_RE.search(line)
    if exp_match:
        raw_exp = _clean_text(exp_match.group(1))
        if raw_exp:
            exp_orig = raw_exp
            norm_res = normalize_date(raw_exp)
            exp_norm = norm_res.normalized
            uncertain_exp = exp_norm is None
            if uncertain_exp:
                flags.append("AMBIGUOUS_EXPIRY_DATE")
            conf = round((0.6 if uncertain_exp else 0.9) * ocr_factor, 4)
            field_conf["expiry_date"] = conf
            evidence["expiry_date"] = FieldEvidence(
                field_name="expiry_date",
                value=exp_orig,
                normalized_value=exp_norm,
                evidence_text=exp_match.group(0).strip(),
                page_number=page_number,
                source=METHOD_RULE_BASED,
                confidence=conf,
                uncertain=uncertain_exp,
            )
    if exp_orig is None:
        flags.append("MISSING_EXPIRY_DATE")
        field_conf["expiry_date"] = 0.0

    qty_val: Optional[str] = None
    qty_match = _QTY_LABEL_RE.search(line) or _STANDALONE_QTY_RE.search(line)
    if qty_match:
        qty_val = _clean_text(qty_match.group(1))
        if qty_val:
            conf = round(0.88 * ocr_factor, 4)
            field_conf["quantity"] = conf
            evidence["quantity"] = FieldEvidence(
                field_name="quantity",
                value=qty_val,
                normalized_value=qty_val,
                evidence_text=qty_match.group(0).strip(),
                page_number=page_number,
                source=METHOD_RULE_BASED,
                confidence=conf,
            )
    if qty_val is None:
        flags.append("MISSING_QUANTITY")
        field_conf["quantity"] = 0.0

    mfg_val: Optional[str] = None
    mfg_match = _MFG_LABEL_RE.search(line)
    if mfg_match:
        mfg_val = _clean_text(mfg_match.group(1).strip(" ,;:-"))
        if mfg_val:
            conf = round(0.85 * ocr_factor, 4)
            field_conf["manufacturer"] = conf
            evidence["manufacturer"] = FieldEvidence(
                field_name="manufacturer",
                value=mfg_val,
                normalized_value=mfg_val,
                evidence_text=mfg_match.group(0).strip(),
                page_number=page_number,
                source=METHOD_RULE_BASED,
                confidence=conf,
            )
    if mfg_val is None:
        flags.append("MISSING_MANUFACTURER")
        field_conf["manufacturer"] = 0.0

    if page_confidence is not None and page_confidence < 0.75:
        flags.append("LOW_OCR_CONFIDENCE")

    active_confs = [v for v in field_conf.values() if v > 0]
    overall_conf = round(sum(active_confs) / len(active_confs), 4) if active_confs else 0.0

    return ExtractedBillLineItem(
        entry_id=entry_id,
        page_number=page_number,
        source_text=line,
        medicine_name=med_name,
        manufacturer=mfg_val,
        batch_number=batch_orig,
        batch_number_normalized=batch_norm,
        expiry_date=exp_orig,
        expiry_date_normalized=exp_norm,
        quantity=qty_val,
        extraction_method=METHOD_RULE_BASED,
        confidence=overall_conf,
        field_confidence=field_conf,
        uncertainty_flags=tuple(flags),
        field_evidence=evidence,
    )


def _is_localhost_endpoint(url: str) -> bool:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and host in _LOCAL_HOSTS


class OllamaBillFallbackAdapter:
    """Optional localhost-only Ollama HTTP adapter with strict source-text grounding."""

    def __init__(
        self,
        *,
        endpoint: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: float = DEFAULT_OLLAMA_TIMEOUT_SECONDS,
        transport_fn: Optional[Callable[[str, dict[str, Any], float], dict[str, Any]]] = None,
    ) -> None:
        raw_ep = (endpoint or os.environ.get("BATCHTRACE_OLLAMA_ENDPOINT") or DEFAULT_OLLAMA_ENDPOINT).strip()
        if not _is_localhost_endpoint(raw_ep):
            raise ValueError("Ollama endpoint must target localhost/127.0.0.1 only (cloud AI is prohibited).")
        self._endpoint = raw_ep
        self._model = (model or os.environ.get("BATCHTRACE_OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL).strip()
        self._timeout_seconds = float(timeout_seconds)
        self._transport_fn = transport_fn or self._default_transport

    @property
    def model(self) -> str:
        return self._model

    @staticmethod
    def _default_transport(endpoint: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        req = Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def suggest_missing_fields(self, item: ExtractedBillLineItem) -> dict[str, tuple[str, str]]:
        """Query local Ollama for missing fields and return grounded `{field: (value, evidence)}`."""
        prompt = (
            "Extract ONLY values explicitly present in the line below. "
            "Return JSON with keys medicine_name, manufacturer, batch_number, expiry_date, quantity. "
            "Each value must be null or {\"value\": \"...\", \"evidence\": \"exact substring from line\"}. "
            "Never guess or invent missing values.\n"
            f"Line: {item.source_text}"
        )
        payload = {
            "model": self._model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
        }
        raw_resp = self._transport_fn(self._endpoint, payload, self._timeout_seconds)
        if not isinstance(raw_resp, dict) or "response" not in raw_resp:
            raise ValueError("Invalid Ollama response envelope.")
        raw_json = raw_resp["response"]
        parsed = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
        if not isinstance(parsed, dict):
            raise ValueError("AI response is not a JSON object.")

        return _validate_grounded_suggestions(parsed, item.source_text)


def _norm_ws_lower(text: str) -> str:
    return (normalize_whitespace(text) or "").lower()


def _has_token_boundary_match(value: str, evidence: str) -> bool:
    norm_val = normalize_whitespace(value) or ""
    norm_ev = normalize_whitespace(evidence) or ""
    if not norm_val or not norm_ev:
        return False
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(norm_val)}(?![A-Za-z0-9])", re.IGNORECASE)
    return bool(pattern.search(norm_ev))


def _validate_grounded_suggestions(
    parsed: dict[str, Any],
    source_text: str,
) -> dict[str, tuple[str, str]]:
    """Verify every AI suggestion has a verbatim evidence span and token-level grounding."""
    norm_source = _norm_ws_lower(source_text)
    accepted: dict[str, tuple[str, str]] = {}

    for field_name in ("medicine_name", "manufacturer", "batch_number", "expiry_date", "quantity"):
        entry = parsed.get(field_name)
        if entry is None or not isinstance(entry, dict):
            continue
        val = _clean_text(entry.get("value") if isinstance(entry.get("value"), str) else None)
        ev = _clean_text(entry.get("evidence") if isinstance(entry.get("evidence"), str) else None)
        if not val or not ev:
            continue

        # Evidence must appear verbatim (whitespace-insensitive) in this entry's source_text.
        norm_ev = _norm_ws_lower(ev)
        if not norm_ev or norm_ev not in norm_source:
            continue

        # Value must match at token boundaries inside the evidence span (no partial substrings).
        if field_name == "batch_number":
            norm_val_b = normalize_batch_number(val)
            if not norm_val_b or len(norm_val_b) < 2:
                continue
            ev_tokens = {
                normalize_batch_number(tok)
                for tok in re.split(r"[\s:;,()]+", ev)
                if tok
            }
            if norm_val_b not in ev_tokens and not _has_token_boundary_match(val, ev):
                continue
        elif field_name == "quantity":
            if not _has_token_boundary_match(val, ev):
                continue
        else:
            if len(val) < 2 or not _has_token_boundary_match(val, ev):
                continue

        accepted[field_name] = (val, ev)

    return accepted


def _needs_ai_assist(item: ExtractedBillLineItem) -> bool:
    return any(
        flag in item.uncertainty_flags
        for flag in ("MISSING_BATCH_NUMBER", "MISSING_MEDICINE_NAME", "MISSING_MANUFACTURER", "MISSING_EXPIRY_DATE")
    )


def _apply_grounded_suggestions(
    item: ExtractedBillLineItem,
    suggestions: dict[str, tuple[str, str]],
) -> ExtractedBillLineItem:
    if not suggestions:
        return item

    med_name = item.medicine_name
    mfg = item.manufacturer
    batch_orig = item.batch_number
    batch_norm = item.batch_number_normalized
    exp_orig = item.expiry_date
    exp_norm = item.expiry_date_normalized
    qty = item.quantity
    flags = set(item.uncertainty_flags)
    field_conf = dict(item.field_confidence)
    evidence = dict(item.field_evidence)
    applied_any = False

    def _record(fname: str, val: str, ev: str, norm_v: Optional[str], uncertain: bool = False) -> None:
        nonlocal applied_any
        applied_any = True
        conf = 0.72 if not uncertain else 0.55
        field_conf[fname] = conf
        evidence[fname] = FieldEvidence(
            field_name=fname,
            value=val,
            normalized_value=norm_v,
            evidence_text=ev,
            page_number=item.page_number,
            source=METHOD_LOCAL_AI_ASSISTED,
            confidence=conf,
            uncertain=uncertain,
        )

    if med_name is None and "medicine_name" in suggestions:
        val, ev = suggestions["medicine_name"]
        med_name = val
        flags.discard("MISSING_MEDICINE_NAME")
        _record("medicine_name", val, ev, val)

    if mfg is None and "manufacturer" in suggestions:
        val, ev = suggestions["manufacturer"]
        mfg = val
        flags.discard("MISSING_MANUFACTURER")
        _record("manufacturer", val, ev, val)

    if batch_orig is None and "batch_number" in suggestions:
        val, ev = suggestions["batch_number"]
        bn = normalize_batch_number(val)
        if bn:
            batch_orig = val
            batch_norm = bn
            flags.discard("MISSING_BATCH_NUMBER")
            _record("batch_number", val, ev, bn)

    if exp_orig is None and "expiry_date" in suggestions:
        val, ev = suggestions["expiry_date"]
        exp_orig = val
        norm_res = normalize_date(val)
        exp_norm = norm_res.normalized
        flags.discard("MISSING_EXPIRY_DATE")
        uncertain_e = exp_norm is None
        if uncertain_e:
            flags.add("AMBIGUOUS_EXPIRY_DATE")
        _record("expiry_date", val, ev, exp_norm, uncertain=uncertain_e)

    if qty is None and "quantity" in suggestions:
        val, ev = suggestions["quantity"]
        qty = val
        flags.discard("MISSING_QUANTITY")
        _record("quantity", val, ev, val)

    if not applied_any:
        return item

    active = [v for v in field_conf.values() if v > 0]
    overall = round(sum(active) / len(active), 4) if active else item.confidence
    return ExtractedBillLineItem(
        entry_id=item.entry_id,
        page_number=item.page_number,
        source_text=item.source_text,
        medicine_name=med_name,
        manufacturer=mfg,
        batch_number=batch_orig,
        batch_number_normalized=batch_norm,
        expiry_date=exp_orig,
        expiry_date_normalized=exp_norm,
        quantity=qty,
        extraction_method=METHOD_LOCAL_AI_ASSISTED,
        confidence=overall,
        field_confidence=field_conf,
        uncertainty_flags=tuple(sorted(flags)),
        field_evidence=evidence,
    )


def parse_bill_extraction_result(
    extraction_result: BillExtractionResult,
    *,
    max_items: int = MAX_BILL_LINE_ITEMS,
    enable_ai_fallback: bool = False,
    ai_adapter: Optional[OllamaBillFallbackAdapter] = None,
) -> BillExtractionBatchResult:
    """Parse uploaded bill pages into up to 50 medicine entries with optional local AI assist."""
    if max_items <= 0 or max_items > MAX_BILL_LINE_ITEMS:
        raise ValueError(f"max_items must be between 1 and {MAX_BILL_LINE_ITEMS}.")

    candidates: list[ExtractedBillLineItem] = []
    total_detected = 0

    for page in extraction_result.pages:
        if not page.extracted_text:
            continue
        for raw_line in page.extracted_text.splitlines():
            line = raw_line.strip()
            if not _is_candidate_medicine_line(line):
                continue
            total_detected += 1
            if len(candidates) >= max_items:
                continue
            entry_id = f"bill-p{page.page_number}-{len(candidates) + 1:03d}"
            candidates.append(
                _parse_line_rule_based(
                    line=line,
                    entry_id=entry_id,
                    page_number=page.page_number,
                    page_confidence=page.confidence_score,
                )
            )

    truncated_count = max(0, total_detected - len(candidates))

    ai_status = AI_STATUS_NOT_NEEDED
    ai_model: Optional[str] = None
    notes: list[str] = []

    if enable_ai_fallback and any(_needs_ai_assist(c) for c in candidates):
        adapter = ai_adapter or OllamaBillFallbackAdapter()
        ai_model = adapter.model
        updated: list[ExtractedBillLineItem] = []
        any_applied = False
        any_failed = False

        for item in candidates:
            if not _needs_ai_assist(item):
                updated.append(item)
                continue
            try:
                suggestions = adapter.suggest_missing_fields(item)
                new_item = _apply_grounded_suggestions(item, suggestions)
                if new_item.extraction_method == METHOD_LOCAL_AI_ASSISTED:
                    any_applied = True
                updated.append(new_item)
            except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
                any_failed = True
                logger.info("Local Ollama fallback unavailable/skipped (%s).", type(exc).__name__)
                updated.append(item)

        candidates = updated
        if any_applied:
            ai_status = AI_STATUS_APPLIED
        elif any_failed:
            ai_status = AI_STATUS_UNAVAILABLE
            notes.append("Local Ollama fallback was unavailable or returned ungrounded output; rule-based results preserved.")
        else:
            ai_status = AI_STATUS_NOT_NEEDED

    if truncated_count > 0:
        notes.append(f"Capped at {max_items} medicine entries ({truncated_count} additional candidates truncated).")

    return BillExtractionBatchResult(
        entries=tuple(candidates),
        total_candidates_detected=total_detected,
        truncated_count=truncated_count,
        ai_fallback_status=ai_status,
        ai_model=ai_model,
        notes=tuple(notes),
    )


__all__ = [
    "AI_STATUS_APPLIED",
    "AI_STATUS_NOT_NEEDED",
    "AI_STATUS_UNAVAILABLE",
    "BillExtractionBatchResult",
    "DEFAULT_OLLAMA_ENDPOINT",
    "DEFAULT_OLLAMA_MODEL",
    "DEFAULT_OLLAMA_TIMEOUT_SECONDS",
    "ExtractedBillLineItem",
    "FieldEvidence",
    "MAX_BILL_LINE_ITEMS",
    "METHOD_LOCAL_AI_ASSISTED",
    "METHOD_RULE_BASED",
    "METHOD_USER_EDITED",
    "OllamaBillFallbackAdapter",
    "UNKNOWN_VALUE",
    "parse_bill_extraction_result",
]
