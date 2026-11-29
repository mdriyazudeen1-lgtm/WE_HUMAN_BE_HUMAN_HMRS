import calendar
from datetime import date, datetime, time

import pandas as pd
import streamlit as st
from sqlalchemy import select

from database.models import Attendance, AttendanceCorrection, Employee
from database.session import get_session
from services import attendance_service as svc
from utils.permissions import ADMIN_ROLES, MANAGER, can_approve_for, visible_employee_ids
from utils.ui import header, month_picker, show_df


def _my(user):
    if not user.employee_id:
        st.info("Your account is not linked to an employee record.")
        return
    today = date.today()
    with get_session() as s:
        rec = s.scalar(select(Attendance).where(Attendance.employee_id == user.employee_id, Attendance.work_date == today))
        st.subheader(f"Today - {today:%A, %d %B}")
        if rec and rec.check_in:
            st.success(f"Checked in at {rec.check_in:%H:%M}" + (f" · checked out at {rec.check_out:%H:%M} · {rec.work_hours:g} h" if rec.check_out else "")
                       + (" · late" if rec.is_late else "") + (" · early departure" if rec.is_early_departure else ""))
        c = st.columns([1, 1, 2])
        wfh = c[2].checkbox("Work from home today", key="wfh_flag", disabled=bool(rec and rec.check_in))
        if c[0].button("Check in", disabled=bool(rec and rec.check_in)):
            _, err = svc.check_in(s, user, user.employee_id, wfh=wfh)
            s.commit()
            st.error(err) if err else st.rerun()
        if c[1].button("Check out", disabled=not (rec and rec.check_in) or bool(rec and rec.check_out)):
            _, err = svc.check_out(s, user, user.employee_id)
            s.commit()
            st.error(err) if err else st.rerun()
        st.divider()
        y, m = month_picker("att_my")
        rows = svc.daily_status(s, user.employee_id, y, m)
        sm = svc.month_summary(rows)
        cols = st.columns(len(sm))
        for col, (k, v) in zip(cols, sm.items()):
            col.metric(k, v)
        show_df(pd.DataFrame(rows))
        st.subheader("Request attendance correction")
        with st.form("corr_form", clear_on_submit=True):
            c = st.columns(4)
            d = c[0].date_input("Date", today, max_value=today)
            cin = c[1].time_input("Check-in", time(9, 30))
            cout = c[2].time_input("Check-out", time(18, 0))
            wf = c[3].checkbox("Was WFH")
            reason = st.text_input("Reason *", max_chars=300)
            ok = st.form_submit_button("Submit request")
        if ok:
            _, err = svc.request_correction(s, user, user.employee_id, d, cin, cout, wf, reason)
            st.error(err) if err else st.success("Request submitted for approval.")
        mine = s.scalars(select(AttendanceCorrection).where(AttendanceCorrection.employee_id == user.employee_id).order_by(AttendanceCorrection.created_at.desc()).limit(10)).all()
        if mine:
            show_df(pd.DataFrame([{"Date": c.work_date, "Requested": f"{c.requested_check_in:%H:%M}-{c.requested_check_out:%H:%M}", "Reason": c.reason,
                                   "Status": c.status, "Remarks": c.decision_remarks} for c in mine]))


def _approvals(user):
    with get_session() as s:
        ids = visible_employee_ids(s, user)
        q = select(AttendanceCorrection).where(AttendanceCorrection.status == "Pending").order_by(AttendanceCorrection.created_at)
        if ids is not None:
            q = q.where(AttendanceCorrection.employee_id.in_(ids))
        pend = [c for c in s.scalars(q) if can_approve_for(s, user, c.employee_id)]
        if not pend:
            st.info("No pending correction requests.")
        for c in pend:
            emp = s.get(Employee, c.employee_id)
            with st.container(border=True):
                st.write(f"**{emp.full_name}** ({emp.emp_code}) - {c.work_date:%d %b %Y}: {c.requested_check_in:%H:%M} to {c.requested_check_out:%H:%M}"
                         + (" (WFH)" if c.is_wfh else ""))
                st.caption(f"Reason: {c.reason}")
                rem = st.text_input("Remarks", key=f"corr_rem_{c.id}")
                b = st.columns([1, 1, 6])
                if b[0].button("Approve", key=f"corr_ok_{c.id}"):
                    err = svc.decide_correction(s, user, c.id, True, rem)
                    s.commit()
                    st.error(err) if err else st.rerun()
                if b[1].button("Reject", key=f"corr_no_{c.id}"):
                    err = svc.decide_correction(s, user, c.id, False, rem)
                    s.commit()
                    st.error(err) if err else st.rerun()


def _team(user):
    with get_session() as s:
        y, m = month_picker("att_team")
        ids = visible_employee_ids(s, user)
        q = select(Employee).where(Employee.status.in_(["Active", "On Notice"])).order_by(Employee.emp_code)
        if ids is not None:
            q = q.where(Employee.id.in_(ids))
        emps = s.scalars(q).all()
        rows = []
        for e in emps:
            sm = svc.month_summary(svc.daily_status(s, e.id, y, m))
            rows.append({"Emp ID": e.emp_code, "Name": e.full_name, **sm})
        show_df(pd.DataFrame(rows))
        if emps:
            sel = st.selectbox("Daily detail for", [f"{e.emp_code} - {e.full_name}" for e in emps])
            e = emps[[f"{x.emp_code} - {x.full_name}" for x in emps].index(sel)]
            show_df(pd.DataFrame(svc.daily_status(s, e.id, y, m)))


def render(user):
    header("Attendance", "Check in/out, monthly records, corrections and approvals")
    tabs = ["My attendance"]
    if user.role in ADMIN_ROLES or user.role == MANAGER:
        tabs += ["Correction approvals", "Team attendance" if user.role == MANAGER else "Organisation attendance"]
    t = st.tabs(tabs)
    with t[0]:
        _my(user)
    if len(t) > 1:
        with t[1]:
            _approvals(user)
        with t[2]:
            _team(user)
