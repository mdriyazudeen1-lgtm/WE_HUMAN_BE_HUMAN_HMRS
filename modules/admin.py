from datetime import date

import pandas as pd
import streamlit as st
from sqlalchemy import select

from authentication.auth import hash_password, password_problems
from database.models import AIInteractionLog, AuditLog, Employee, Role, StatutoryRule, User
from database.session import get_session
from services import openai_service as ai
from services.audit_service import log_action
from utils.ui import header, show_df


def render(user):
    header("Administration", "Users, statutory parameters, audit trail and AI settings (Super Admin only)")
    if user.role != "Super Admin":
        st.error("Not authorised.")
        return
    t = st.tabs(["Users", "Statutory rules", "Audit log", "AI settings & usage"])
    with get_session() as s:
        with t[0]:
            rows = s.scalars(select(User).order_by(User.username)).all()
            show_df(pd.DataFrame([{"Username": u.username, "Role": u.role.name, "Employee": u.employee.full_name if u.employee else "",
                                   "Active": u.is_active, "Last login": u.last_login} for u in rows]))
            sel = st.selectbox("User", [u.username for u in rows])
            u = next(x for x in rows if x.username == sel)
            c = st.columns(3)
            newpw = c[0].text_input("New password", type="password", key="adm_pw")
            if c[1].button("Reset password"):
                probs = password_problems(newpw)
                if probs:
                    st.error("Password needs " + ", ".join(probs))
                else:
                    u.password_hash = hash_password(newpw)
                    u.failed_attempts, u.locked_until = 0, None
                    log_action(s, user, "PASSWORD_RESET", "user", u.id)
                    st.success("Password reset.")
            if c[2].button("Disable" if u.is_active else "Enable"):
                if u.id == user.user_id:
                    st.error("You cannot disable your own account.")
                else:
                    u.is_active = not u.is_active
                    log_action(s, user, "USER_TOGGLE", "user", u.id, f"active={u.is_active}")
                    s.commit()
                    st.rerun()
        with t[1]:
            show_df(pd.DataFrame([{"Key": r.key, "Value": r.value, "Effective from": r.effective_from, "Note": r.description}
                                  for r in s.scalars(select(StatutoryRule).order_by(StatutoryRule.key, StatutoryRule.effective_from.desc()))]))
            keys = sorted({r.key for r in s.scalars(select(StatutoryRule))})
            with st.form("rule_form"):
                c = st.columns(4)
                k = c[0].selectbox("Parameter", keys)
                v = c[1].number_input("New value", value=0.0, format="%.4f")
                e = c[2].date_input("Effective from", date.today())
                n = c[3].text_input("Note / source")
                ok = st.form_submit_button("Add new effective-dated value")
            if ok:
                s.add(StatutoryRule(key=k, value=v, effective_from=e, description=n[:200]))
                log_action(s, user, "STATUTORY_RULE_ADD", "statutory_rule", None, f"{k}={v} from {e}")
                st.success("Added. Older periods keep using older values.")
        with t[2]:
            logs = s.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(300)).all()
            show_df(pd.DataFrame([{"Time": l.created_at, "User": l.username, "Action": l.action, "Entity": l.entity, "ID": l.entity_id, "Details": l.details} for l in logs]))
        with t[3]:
            st.write(f"**Model:** `{ai.current_model()}` · **API key configured:** {'yes' if ai.is_configured() else 'no'} (the key is never displayed)")
            if st.button("Test OpenAI connection"):
                with st.spinner("Contacting OpenAI..."):
                    ok, msg = ai.test_connection()
                (st.success if ok else st.error)(msg)
            st.caption("AI usage log stores metadata only - question and answer text are not stored.")
            lg = s.scalars(select(AIInteractionLog).order_by(AIInteractionLog.created_at.desc()).limit(100)).all()
            show_df(pd.DataFrame([{"Time": l.created_at, "User ID": l.user_id, "Role": l.role, "Intent": l.intent, "Question chars": l.question_chars,
                                   "Context sections": l.context_sections, "Outcome": l.outcome, "Model": l.model} for l in lg]))
