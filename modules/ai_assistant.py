import streamlit as st

from database.models import AIInteractionLog
from database.session import get_session
from services import ai_context_service as ctx
from services import openai_service as ai
from utils.permissions import ADMIN_ROLES, EMPLOYEE, MANAGER
from utils.ui import header

SUGGESTIONS = {
    EMPLOYEE: ["How many leave days do I have left?", "How do I download my payslip?", "Explain Loss of Pay in my payslip",
               "Summarise my attendance this month", "What is the late-arrival rule?"],
    MANAGER: ["Which leave requests are pending for my team?", "Summarise my team's attendance this month",
              "Explain the attendance correction process", "What reimbursements are pending in my team?"],
    "admin": ["Summarise department-wise headcount", "What approvals are pending?", "Explain last month's payroll summary",
              "Which payroll items have missing information?", "Summarise recruitment status"],
}


def _log(user, intent, sections, qlen, outcome):
    with get_session() as s:
        s.add(AIInteractionLog(user_id=user.user_id, role=user.role, intent=intent, question_chars=qlen,
                               context_sections=",".join(sections)[:200], outcome=outcome, model=ai.current_model()))


def _answer(user, question: str):
    hist = st.session_state.setdefault("ai_chat", [])
    hist.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        with get_session() as s:
            refusal = ctx.guard(s, user, question)
        if refusal:
            _log(user, "blocked", [], len(question), "blocked_by_guard")
            st.markdown(refusal)
            hist.append({"role": "assistant", "content": refusal})
            return
        with st.spinner("Thinking..."):
            try:
                with get_session() as s:
                    context_json, intent, sections = ctx.build_context(s, user, question)
                text = ai.generate(ctx.SYSTEM_INSTRUCTIONS, [m for m in hist[:-1]], ctx.render_user_message(question, context_json))
                _log(user, intent, sections, len(question), "ok")
                st.markdown(text)
                hist.append({"role": "assistant", "content": text})
            except ai.AIServiceError as e:
                _log(user, "error", [], len(question), f"error:{e.kind}")
                st.error(e.user_message)
                hist.append({"role": "assistant", "content": f"⚠️ {e.user_message}"})


def render(user):
    header("AI HR Assistant", "Ask about policies, leave, attendance, payroll and HR operations. It can explain and summarise - it cannot approve, change or delete anything.")
    if not ai.is_configured():
        st.warning("The AI assistant is not configured yet (OPENAI_API_KEY missing). All other HRMS features work normally. "
                   "See the README for setup.")
    top = st.columns([6, 1])
    top[0].caption(f"Signed in as **{user.display_name}** ({user.role}). The assistant only sees data you are authorised to view; "
                   "PAN, Aadhaar and bank details are never shared with it.")
    if top[1].button("Clear chat"):
        st.session_state["ai_chat"] = []
        st.rerun()
    hist = st.session_state.setdefault("ai_chat", [])
    for m in hist:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
    pending = st.session_state.pop("ai_pending", None)
    if not hist and not pending:
        st.markdown("**Suggested questions**")
        opts = SUGGESTIONS["admin"] if user.role in ADMIN_ROLES else SUGGESTIONS.get(user.role, SUGGESTIONS[EMPLOYEE])
        cols = st.columns(2)
        for i, q in enumerate(opts):
            if cols[i % 2].button(q, key=f"sugg_{i}"):
                st.session_state["ai_pending"] = q
                st.rerun()
    typed = st.chat_input("Ask the HR assistant...")
    q = typed or pending
    if q:
        _answer(user, q[:1500])
