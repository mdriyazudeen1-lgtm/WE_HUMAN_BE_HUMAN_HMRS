"""WE HUMAN BE HUMAN - AI-powered HRMS & Payroll.   Run:  streamlit run app.py"""
import streamlit as st

st.set_page_config(page_title="WE HUMAN BE HUMAN - HRMS", page_icon="🧑‍🤝‍🧑", layout="wide")

from authentication import auth, session as sess  # noqa: E402
from database.seed import DEMO_ACCOUNTS, seed_if_empty  # noqa: E402
from modules import (admin, ai_assistant, attendance, dashboard, employees, leave, payroll, payslips,  # noqa: E402
                     profile, recruitment, reimbursements, reports)
from utils import ui  # noqa: E402
from utils.config import APP_NAME, APP_TAGLINE  # noqa: E402
from utils.permissions import MENU  # noqa: E402

ICONS = {"Dashboard": "📊", "Employees": "👥", "My Team": "👥", "Attendance": "🕒", "Leave": "🌴", "Payroll": "💰", "Payslips": "🧾",
         "Reimbursements": "💳", "Recruitment": "🧲", "Reports": "📈", "AI HR Assistant": "🤖", "My Profile": "👤", "Administration": "⚙️"}
PAGES = {"Dashboard": dashboard.render, "Employees": employees.render, "My Team": employees.render, "Attendance": attendance.render,
         "Leave": leave.render, "Payroll": payroll.render, "Payslips": payslips.render, "Reimbursements": reimbursements.render,
         "Recruitment": recruitment.render, "Reports": reports.render, "AI HR Assistant": ai_assistant.render,
         "My Profile": profile.render, "Administration": admin.render}


@st.cache_resource
def _bootstrap():
    return seed_if_empty()


def login_screen():
    c = st.columns([1, 1.2, 1])[1]
    with c:
        st.markdown(f"## 🧑‍🤝‍🧑 {APP_NAME}")
        st.caption(APP_TAGLINE)
        if st.session_state.pop("timeout_notice", False):
            st.warning("Your session expired. Please sign in again.")
        with st.form("login"):
            u = st.text_input("Username")
            p = st.text_input("Password", type="password")
            ok = st.form_submit_button("Sign in")
        if ok:
            user, msg = auth.authenticate(u, p)
            if user:
                sess.login(user)
                st.rerun()
            else:
                st.error(msg)
        with st.expander("Demo accounts (synthetic data)"):
            for name, (pw, role) in DEMO_ACCOUNTS.items():
                st.code(f"{name} / {pw}   ({role})", language=None)
            st.caption("Change or remove these accounts before any real deployment.")


def main():
    ui.inject_css()
    _bootstrap()
    user = sess.current_user()
    if not user:
        login_screen()
        return
    ui.brand_sidebar()
    st.sidebar.markdown(f"**{user.display_name}**  \n{user.role}")
    menu = MENU[user.role]
    labels = {f"{ICONS.get(x, '')}  {x}": x for x in menu}
    page = labels[st.sidebar.radio("Navigate", list(labels), label_visibility="collapsed")]
    st.sidebar.divider()
    if st.sidebar.button("Sign out"):
        sess.logout()
        st.rerun()
    try:
        PAGES[page](user)
    except Exception:  # never leak internals to the UI
        import logging
        logging.getLogger("whbh").exception("Page error: %s", page)
        st.error("Something went wrong while loading this page. The error was logged. Please try again or contact support.")


main()
