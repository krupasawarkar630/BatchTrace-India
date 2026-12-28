"""Evidence-based, deterministic BatchTrace Chat Assistant (Milestone 3.3).

Grounds every factual claim in `SearchService` and `SuspiciousIndicatorService`
results, separates indexed facts from explanations, refuses medical advice,
never declares a medicine counterfeit, and keeps all state in session memory.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional

from backend.core.normalization import normalize_batch_number, normalize_whitespace
from backend.repositories.contracts import BatchSearchItem, PaginationParams
from backend.repositories.exceptions import RepositoryError
from backend.services.search import (
    BatchSearchFilters,
    DocumentSearchFilters,
    INDEXED_SOURCE_NOTICE,
    SearchService,
)
from backend.services.suspicious_indicators import (
    SuspiciousIndicatorSummary,
    evaluate_batch_records,
)

MAX_CHAT_QUERY_CHARS = 500
MAX_CHAT_RESPONSE_CHARS = 2500
MAX_CHAT_HISTORY_TURNS = 20

ASSISTANT_DISCLAIMER = (
    "Informational evidence summary only. BatchTrace India does not provide medical "
    "diagnosis, dosage, or treatment advice, and never declares a medicine counterfeit "
    "or safe. Always verify important findings with official regulatory sources."
)

SUGGESTED_QUESTIONS: tuple[str, ...] = (
    "Check indexed records for batch SYN-402",
    "What does NO_INDEXED_MATCH mean?",
    "How should I interpret a medicine or manufacturer mismatch?",
    "What are the limitations of BatchTrace indexed evidence?",
)

_MEDICAL_ADVICE_RE = re.compile(
    r"(?i)\b(?:"
    r"dosage|dose|how\s+much\s+to\s+take|should\s+i\s+take|can\s+i\s+take|"
    r"treat(?:ment)?|cure|diagnos(?:e|is)|prescrib(?:e|ed)|symptom(?:s)?|"
    r"side\s+effect(?:s)?|pregnant|pregnancy|fever|headache|infection"
    r")\b"
)

_EXPLICIT_BATCH_RE = re.compile(
    r"(?i)\b(?:batch(?:\s*(?:no|number))?|b\.?\s*no\.?|lot)\s*[:.#-]?\s*([A-Za-z0-9][A-Za-z0-9\-/_.]{1,30})"
)
_ALNUM_BATCH_TOKEN_RE = re.compile(r"\b([A-Za-z]{1,8}[-_/]?\d{2,10}[A-Za-z0-9\-_/]*|\d{2,6}[-_/][A-Za-z0-9]+)\b")


@dataclass(frozen=True)
class ChatEvidenceReference:
    """Traceable reference to an indexed batch or document record."""

    batch_record_id: Optional[str]
    document_id: str
    page_number: Optional[int]
    batch_number: Optional[str]
    product_name: Optional[str]
    manufacturer: Optional[str]
    failure_reason: Optional[str]
    is_synthetic: bool


@dataclass(frozen=True)
class ChatAssistantResponse:
    """Structured, evidence-grounded response from the BatchTrace Chat Assistant."""

    query: str
    indexed_facts: tuple[str, ...]
    explanation: str
    evidence_references: tuple[ChatEvidenceReference, ...]
    indicators_summary: Optional[SuspiciousIndicatorSummary]
    evidence_available: bool
    safety_disclaimer: str
    data_mode: str
    refused_reason: Optional[str] = None


def _extract_batch_candidates(query: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    for pattern in (_EXPLICIT_BATCH_RE, _ALNUM_BATCH_TOKEN_RE):
        for match in pattern.finditer(query):
            raw = match.group(1).strip(".,;:?!")
            norm = normalize_batch_number(raw)
            if norm and len(norm) >= 3 and norm not in seen:
                seen.add(norm)
                candidates.append(raw)
    return candidates[:3]


def _is_status_or_concept_question(lower_q: str) -> Optional[str]:
    if any(tok in lower_q for tok in ("no_indexed_match", "no match", "not found", "missing")):
        return (
            "**Verification Status Explanation (`NO_INDEXED_MATCH`):**\n"
            "`NO_INDEXED_MATCH` means no currently indexed regulatory notice matched the confirmed batch number. "
            "Because indexed records may be incomplete or delayed, absence of a match does **not** prove that a "
            "medicine is genuine, safe, or counterfeit."
        )
    if any(tok in lower_q for tok in ("mismatch", "discrepancy", "indicator", "high_concern", "review_required")):
        return (
            "**Discrepancy & Indicator Explanation:**\n"
            "- **Medicine / Manufacturer Mismatch (`HIGH_CONCERN`):** The product name or manufacturer on your bill/label "
            "differs from indexed record(s) for that batch number.\n"
            "- **Expiry Inconsistency (`REVIEW_REQUIRED`):** Submitted and indexed expiry dates disagree.\n"
            "- **Conflicting Records (`HIGH_CONCERN`):** Multiple indexed notices share the same batch number with differing details.\n"
            "These indicators highlight discrepancies for **human review** — they are not proof of counterfeit medicine."
        )
    if any(tok in lower_q for tok in ("limitation", "reliable", "trust", "synthetic", "demo", "scope")):
        return (
            "**Source & Evidence Limitations:**\n"
            f"{INDEXED_SOURCE_NOTICE} Machine-extracted text may contain OCR or parsing errors; "
            "always verify important findings against the linked regulatory document and official authorities."
        )
    if any(tok in lower_q for tok in ("match_found", "status", "verification status")):
        return (
            "**Verification Statuses:**\n"
            "- `MATCH_FOUND`: One or more indexed records matched the normalized batch number (not proof of safety or fraud).\n"
            "- `NO_INDEXED_MATCH`: No indexed record matched (not proof of authenticity or safety).\n"
            "- `SKIPPED_MISSING_BATCH`: Entry lacked a valid batch number.\n"
            "- `SKIPPED_NOT_CONFIRMED`: Entry was not explicitly confirmed by the user.\n"
            "- `ERROR`: Temporary lookup failure."
        )
    return None


class BatchTraceChatAssistant:
    """Deterministic, evidence-grounded assistant over BatchTrace services."""

    def __init__(self, search_service: Optional[SearchService]) -> None:
        self._search_service = search_service

    def answer_question(self, raw_query: str) -> ChatAssistantResponse:
        """Answer a user question using only verified BatchTrace data and safe rules."""
        data_mode = (
            getattr(getattr(self._search_service, "data_mode", None), "value", "UNKNOWN")
            if self._search_service is not None
            else "UNAVAILABLE"
        )
        cleaned = normalize_whitespace(raw_query)
        if not cleaned:
            return ChatAssistantResponse(
                query="",
                indexed_facts=(),
                explanation="Please enter a question about a batch number, verification status, or discrepancy indicator.",
                evidence_references=(),
                indicators_summary=None,
                evidence_available=False,
                safety_disclaimer=ASSISTANT_DISCLAIMER,
                data_mode=data_mode,
                refused_reason="EMPTY_QUERY",
            )

        if len(cleaned) > MAX_CHAT_QUERY_CHARS:
            return ChatAssistantResponse(
                query=cleaned[:MAX_CHAT_QUERY_CHARS],
                indexed_facts=(),
                explanation=f"Query exceeds the {MAX_CHAT_QUERY_CHARS}-character limit. Please ask a shorter, focused question.",
                evidence_references=(),
                indicators_summary=None,
                evidence_available=False,
                safety_disclaimer=ASSISTANT_DISCLAIMER,
                data_mode=data_mode,
                refused_reason="QUERY_TOO_LONG",
            )

        if _MEDICAL_ADVICE_RE.search(cleaned):
            return ChatAssistantResponse(
                query=cleaned,
                indexed_facts=(),
                explanation=(
                    "I cannot provide medical diagnosis, dosage, or treatment advice. "
                    "Please consult a licensed doctor or pharmacist for clinical guidance. "
                    "I can help explain BatchTrace batch records, evidence pages, and discrepancy indicators."
                ),
                evidence_references=(),
                indicators_summary=None,
                evidence_available=False,
                safety_disclaimer=ASSISTANT_DISCLAIMER,
                data_mode=data_mode,
                refused_reason="MEDICAL_ADVICE_REFUSED",
            )

        batch_candidates = _extract_batch_candidates(cleaned)
        lower_q = cleaned.lower()

        if not batch_candidates:
            concept_answer = _is_status_or_concept_question(lower_q)
            if concept_answer is not None:
                return ChatAssistantResponse(
                    query=cleaned,
                    indexed_facts=(),
                    explanation=concept_answer[:MAX_CHAT_RESPONSE_CHARS],
                    evidence_references=(),
                    indicators_summary=None,
                    evidence_available=False,
                    safety_disclaimer=ASSISTANT_DISCLAIMER,
                    data_mode=data_mode,
                )

        if self._search_service is None:
            return ChatAssistantResponse(
                query=cleaned,
                indexed_facts=(),
                explanation="The BatchTrace search backend is currently unavailable, so indexed records cannot be queried right now.",
                evidence_references=(),
                indicators_summary=None,
                evidence_available=False,
                safety_disclaimer=ASSISTANT_DISCLAIMER,
                data_mode=data_mode,
                refused_reason="BACKEND_UNAVAILABLE",
            )

        matched_items: list[BatchSearchItem] = []
        queried_batches: list[str] = []
        try:
            for cand in batch_candidates:
                queried_batches.append(cand)
                b_res = self._search_service.search_batches(
                    BatchSearchFilters(batch_query=cand),
                    pagination=PaginationParams(limit=10, offset=0),
                )
                matched_items.extend(b_res.items)

            if not matched_items and not batch_candidates:
                doc_res = self._search_service.search_documents(
                    DocumentSearchFilters(query=cleaned),
                    pagination=PaginationParams(limit=5, offset=0),
                )
                if doc_res.items:
                    facts = tuple(
                        f"Document `{d.document_id}`: {d.title or 'Untitled'} "
                        f"(Agency: {d.agency or 'Unavailable'}, Published: {d.publication_date or 'Unavailable'}"
                        f"{', Synthetic' if d.is_synthetic else ''})"
                        for d in doc_res.items
                    )
                    refs = tuple(
                        ChatEvidenceReference(
                            batch_record_id=None,
                            document_id=d.document_id,
                            page_number=d.snippet_source_page,
                            batch_number=None,
                            product_name=d.title,
                            manufacturer=None,
                            failure_reason=None,
                            is_synthetic=d.is_synthetic,
                        )
                        for d in doc_res.items
                    )
                    return ChatAssistantResponse(
                        query=cleaned,
                        indexed_facts=facts,
                        explanation=(
                            f"Found {len(doc_res.items)} indexed document(s) matching your query. "
                            "Open Document Details / Evidence to inspect page-level extracted text."
                        )[:MAX_CHAT_RESPONSE_CHARS],
                        evidence_references=refs,
                        indicators_summary=None,
                        evidence_available=True,
                        safety_disclaimer=ASSISTANT_DISCLAIMER,
                        data_mode=doc_res.data_mode,
                    )
        except RepositoryError:
            return ChatAssistantResponse(
                query=cleaned,
                indexed_facts=(),
                explanation="The indexed data backend could not be reached to retrieve evidence for this question.",
                evidence_references=(),
                indicators_summary=None,
                evidence_available=False,
                safety_disclaimer=ASSISTANT_DISCLAIMER,
                data_mode=data_mode,
                refused_reason="REPOSITORY_ERROR",
            )

        if not matched_items:
            target_note = (
                f" for batch query {', '.join(queried_batches)}" if queried_batches else ""
            )
            return ChatAssistantResponse(
                query=cleaned,
                indexed_facts=(),
                explanation=(
                    f"No indexed evidence was found{target_note}. "
                    "Absence of an indexed record does not establish that a medicine is counterfeit, genuine, or safe. "
                    "Verify with official regulatory authorities or the manufacturer."
                )[:MAX_CHAT_RESPONSE_CHARS],
                evidence_references=(),
                indicators_summary=None,
                evidence_available=False,
                safety_disclaimer=ASSISTANT_DISCLAIMER,
                data_mode=data_mode,
            )

        facts = tuple(
            f"Batch `{m.batch_number_original}` (`{m.batch_record_id}`): {m.product_name} | "
            f"Mfg: {m.manufacturer} | Doc `{m.document_id}` (Page {m.page_number})"
            + (f" | Reason: {m.failure_reason}" if m.failure_reason else "")
            + (" | Synthetic" if m.is_synthetic else "")
            for m in matched_items[:10]
        )
        refs = tuple(
            ChatEvidenceReference(
                batch_record_id=m.batch_record_id,
                document_id=m.document_id,
                page_number=m.page_number,
                batch_number=m.batch_number_original,
                product_name=m.product_name,
                manufacturer=m.manufacturer,
                failure_reason=m.failure_reason,
                is_synthetic=m.is_synthetic,
            )
            for m in matched_items[:10]
        )
        ind_summary = evaluate_batch_records(
            matched_items,
            submitted_batch_number=queried_batches[0] if queried_batches else None,
        )
        expl = (
            f"Retrieved {len(matched_items)} indexed batch record(s) from {data_mode} data. "
            f"Indicator status: **{ind_summary.summary_label}** (`{ind_summary.highest_level}`). "
            "Review the linked document IDs and page numbers below before making any decision."
        )
        return ChatAssistantResponse(
            query=cleaned,
            indexed_facts=facts,
            explanation=expl[:MAX_CHAT_RESPONSE_CHARS],
            evidence_references=refs,
            indicators_summary=ind_summary,
            evidence_available=True,
            safety_disclaimer=ASSISTANT_DISCLAIMER,
            data_mode=data_mode,
        )


__all__ = [
    "ASSISTANT_DISCLAIMER",
    "BatchTraceChatAssistant",
    "ChatAssistantResponse",
    "ChatEvidenceReference",
    "MAX_CHAT_HISTORY_TURNS",
    "MAX_CHAT_QUERY_CHARS",
    "MAX_CHAT_RESPONSE_CHARS",
    "SUGGESTED_QUESTIONS",
]
