"""Evidence-Based BatchTrace Chat Assistant page (Milestone 3.3)."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from app.components import (
    render_empty_state,
    render_indicator_summary,
    render_section_header,
    render_unavailable_state,
)
from app.state import (
    KEY_CHAT_HISTORY,
    ServiceBundle,
    clear_chat_history,
)
from backend.core.config import AppConfig, AppMode
from backend.services.chat_assistant import (
    ASSISTANT_DISCLAIMER,
    BatchTraceChatAssistant,
    ChatAssistantResponse,
    MAX_CHAT_HISTORY_TURNS,
    MAX_CHAT_QUERY_CHARS,
    SUGGESTED_QUESTIONS,
)


def _submit_chat_question(question: str, services: Optional[ServiceBundle]) -> None:
    search_svc = services.search if (services is not None and services.is_available) else None
    assistant = BatchTraceChatAssistant(search_svc)
    response = assistant.answer_question(question)
    history: list[tuple[str, ChatAssistantResponse]] = list(
        st.session_state.get(KEY_CHAT_HISTORY) or []
    )
    history.append((question, response))
    st.session_state[KEY_CHAT_HISTORY] = history[-MAX_CHAT_HISTORY_TURNS:]


def render_chat_assistant_page(
    *,
    config: Optional[AppConfig] = None,
    services: Optional[ServiceBundle] = None,
) -> None:
    """Render the dedicated evidence-grounded Ask BatchTrace chat interface."""
    render_section_header(
        "Ask BatchTrace",
        "Evidence-grounded assistant for indexed batch records, discrepancy indicators, and verification statuses.",
        eyebrow="Regulatory Intelligence Assistant",
    )

    if config is not None and config.mode is AppMode.DATABRICKS and services is not None and not services.is_available:
        render_unavailable_state(
            "Databricks chat backend UNAVAILABLE",
            services.init_error
            or "Databricks SQL backend is unavailable; indexed record queries cannot run.",
        )

    st.markdown(
        '<div class="bt-trust-box">'
        '<div class="bt-trust-title">Assistant Scope &amp; Safety Notice</div>'
        '<ul class="bt-trust-list">'
        "<li><strong>Evidence-grounded only:</strong> Answers use only indexed BatchTrace records and documented rules — never invented batches or statistics.</li>"
        "<li><strong>Session-only history:</strong> Chat history stays strictly in Streamlit session memory and clears on reset or session expiration.</li>"
        "<li><strong>No medical advice or counterfeit verdicts:</strong> Does not provide dosage/treatment guidance or declare a medicine counterfeit.</li>"
        "</ul>"
        "</div>",
        unsafe_allow_html=True,
    )

    top_left, top_right = st.columns([3.5, 1.0], vertical_alignment="center")
    with top_left:
        st.caption("Suggested Questions")
    with top_right:
        if st.button("Clear Chat", key="bt_chat_clear_btn", width="stretch"):
            clear_chat_history()
            st.rerun()

    sq_cols = st.columns(2, gap="small")
    for idx, q in enumerate(SUGGESTED_QUESTIONS):
        with sq_cols[idx % 2]:
            if st.button(q, key=f"bt_chat_suggest_{idx}", width="stretch"):
                _submit_chat_question(q, services)
                st.rerun()

    history: list[tuple[str, ChatAssistantResponse]] = list(
        st.session_state.get(KEY_CHAT_HISTORY) or []
    )
    if not history:
        render_empty_state(
            "Ask a question about a batch or verification result",
            "Select a suggested question above or type a batch number or status question below.",
        )
    else:
        for user_q, resp in history:
            with st.chat_message("user"):
                st.write(user_q)
            with st.chat_message("assistant"):
                if resp.indexed_facts:
                    st.markdown("**Indexed Facts**")
                    for fact in resp.indexed_facts:
                        st.markdown(f"- {fact}")
                elif not resp.refused_reason:
                    st.caption("Indexed Facts: No matching indexed records retrieved.")

                st.markdown("**Explanation**")
                st.markdown(resp.explanation)

                if resp.indicators_summary is not None and resp.indicators_summary.indicators:
                    render_indicator_summary(resp.indicators_summary, title="Indicators")

                st.caption(resp.safety_disclaimer)

    user_prompt = st.chat_input(
        f"Ask about a batch number, mismatch, or verification status (max {MAX_CHAT_QUERY_CHARS} chars)...",
        max_chars=MAX_CHAT_QUERY_CHARS,
        key="bt_chat_input",
    )
    if user_prompt is not None:
        _submit_chat_question(user_prompt, services)
        st.rerun()
