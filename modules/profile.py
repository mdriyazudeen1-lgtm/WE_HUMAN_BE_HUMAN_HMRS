import streamlit as st

from authentication.auth import change_password
from database.models import Employee
from database.session import get_session
from utils.ui import header


def render(user):
    header("My Profile", "Your details and account security")
    with get_session() as s:
        e = s.get(Employee, user.employee_id) if user.employee_id else None
        if e:
            c = st.columns(2)
            c[0].write(f"**Name:** {e.full_name}")
            c[0].write(f"**Employee ID:** {e.emp_code}")
            c[0].write(f"**Department:** {e.department.name if e.department else '-'}")
            c[0].write(f"**Designation:** {e.designation.title if e.designation else '-'}")
            c[1].write(f"**Reporting manager:** {e.manager.full_name if e.manager else '-'}")
            c[1].write(f"**Joined:** {e.joining_date:%d %b %Y}")
            c[1].write(f"**Email:** {e.email}")
            c[1].write(f"**Status:** {e.status}")
        st.write(f"**Login:** {user.username} · **Role:** {user.role}")
    st.subheader("Change password")
    with st.form("pw_form", clear_on_submit=True):
        cur = st.text_input("Current password", type="password")
        new = st.text_input("New password", type="password")
        conf = st.text_input("Confirm new password", type="password")
        ok = st.form_submit_button("Update password")
    if ok:
        if new != conf:
            st.error("New passwords do not match.")
        else:
            good, msg = change_password(user.user_id, cur, new)
            (st.success if good else st.error)(msg)
