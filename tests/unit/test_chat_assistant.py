"""Unit & UI tests for Milestone 3.3 Evidence-Based BatchTrace Chat Assistant."""

from __future__ import annotations

from backend.core.config import AppConfig, AppMode
from backend.repositories.demo import DemoBatchTraceRepository
from backend.services.chat_assistant import (
    ASSISTANT_DISCLAIMER,
    BatchTraceChatAssistant,
    MAX_CHAT_QUERY_CHARS,
)
from backend.services.search import SearchService


def test_relevant_batch_question_unknown_batch_and_missing_evidence() -> None:
    demo_repo = DemoBatchTraceRepository()
    search_svc = SearchService(demo_repo, data_mode=AppMode.DEMO)
    sample = demo_repo.search_batches("SYN").items[0]
    assistant = BatchTraceChatAssistant(search_svc)

    # 1. Relevant batch question
    res = assistant.answer_question(f"Check indexed records for batch {sample.batch_number_original}")
    assert res.evidence_available is True
    assert len(res.indexed_facts) >= 1
    assert sample.document_id in res.indexed_facts[0]
    assert res.indicators_summary is not None
    assert res.safety_disclaimer == ASSISTANT_DISCLAIMER

    # 2. Unknown batch -> honest no-match without fabrication
    res_unknown = assistant.answer_question("Check batch ZZZ-99999")
    assert res_unknown.evidence_available is False
    assert res_unknown.indexed_facts == ()
    assert "no indexed evidence was found" in res_unknown.explanation.lower()
    assert "not establish that a medicine is counterfeit" in res_unknown.explanation.lower()

    # 3. Missing evidence / unavailable backend
    unavail = BatchTraceChatAssistant(None).answer_question("Check batch SYN-402")
    assert unavail.evidence_available is False
    assert unavail.refused_reason == "BACKEND_UNAVAILABLE"


def test_safety_disclaimers_medical_refusal_and_query_validation() -> None:
    demo_repo = DemoBatchTraceRepository()
    assistant = BatchTraceChatAssistant(SearchService(demo_repo, data_mode=AppMode.DEMO))

    # Empty query
    empty_res = assistant.answer_question("   ")
    assert empty_res.refused_reason == "EMPTY_QUERY"

    # Overlong query
    long_res = assistant.answer_question("A" * (MAX_CHAT_QUERY_CHARS + 1))
    assert long_res.refused_reason == "QUERY_TOO_LONG"

    # Medical diagnosis / dosage refusal
    med_res = assistant.answer_question("What dosage should I take for my fever?")
    assert med_res.refused_reason == "MEDICAL_ADVICE_REFUSED"
    assert "cannot provide medical diagnosis, dosage, or treatment advice" in med_res.explanation.lower()

    # Status / mismatch explanation
    ind_res = assistant.answer_question("How should I interpret a manufacturer mismatch?")
    assert ind_res.refused_reason is None
    assert "not proof of counterfeit" in ind_res.explanation.lower()


def test_chat_assistant_ui_suggested_question_and_session_reset() -> None:
    from streamlit.testing.v1 import AppTest

    from app.state import (
        KEY_CHAT_HISTORY,
        KEY_NAV,
        NAV_CHAT,
        ServiceBundle,
    )
    import app.main as _app_main

    demo_repo = DemoBatchTraceRepository()
    search_svc = SearchService(demo_repo, data_mode=AppMode.DEMO)
    _app_main._TEST_CFG_CHAT = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)  # type: ignore[attr-defined]
    _app_main._TEST_SVC_CHAT = ServiceBundle(search=search_svc)  # type: ignore[attr-defined]
    try:
        at = AppTest.from_string(
            "import app.main as m\n"
            "m.render_app(config_override=m._TEST_CFG_CHAT, services_override=m._TEST_SVC_CHAT)\n"
        )
        at.session_state[KEY_NAV] = NAV_CHAT
        at.run(timeout=20)
        assert not at.exception

        # Click first suggested question
        suggest_btn = next(b for b in at.main.button if b.key == "bt_chat_suggest_0")
        suggest_btn.click().run(timeout=20)
        assert not at.exception
        assert len(at.session_state[KEY_CHAT_HISTORY]) == 1

        # Clear Chat wipes session history
        clear_btn = next(b for b in at.main.button if b.key == "bt_chat_clear_btn")
        clear_btn.click().run(timeout=20)
        assert not at.exception
        assert at.session_state[KEY_CHAT_HISTORY] == []
    finally:
        delattr(_app_main, "_TEST_CFG_CHAT")
        delattr(_app_main, "_TEST_SVC_CHAT")
