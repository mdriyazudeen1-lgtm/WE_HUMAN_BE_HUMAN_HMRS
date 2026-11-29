import calendar
from datetime import date

import pandas as pd
import streamlit as st
from sqlalchemy import select

from database.models import Employee, Holiday, LeaveBalance, LeaveRequest, LeaveType
from database.session import get_session
from services import leave_service as svc
from services.attendance_service import holidays_in_month
from utils.config import WEEKLY_OFF_WEEKDAYS
from utils.permissions import ADMIN_ROLES, MANAGER, can_approve_for, visible_employee_ids
from utils.ui import header, month_picker, show_df


def _apply(user):
    if not user.employee_id:
        st.info("Your account is not linked to an employee record.")
        return
    with get_session() as s:
        svc.ensure_balances(s, user.employee_id, date.today().year)
        s.commit()
        bals = s.scalars(select(LeaveBalance).where(LeaveBalance.employee_id == user.employee_id, LeaveBalance.year == date.today().year)).all()
        cols = st.columns(max(len(bals), 1))
        for col, b in zip(cols, bals):
            col.metric(b.leave_type.name, f"{b.available:g} left", f"used {b.used:g} of {b.allotted:g}", delta_color="off")
        types = {t.name: t.id for t in s.scalars(select(LeaveType))}
        with st.form("leave_form", clear_on_submit=True):
            c = st.columns(3)
            lt = c[0].selectbox("Leave type", list(types))
            start = c[1].date_input("From", date.today())
            end = c[2].date_input("To", date.today())
            half = st.checkbox("Half day (single date)")
            reason = st.text_input("Reason", max_chars=300)
            ok = st.form_submit_button("Apply")
        if ok:
            lr, err = svc.apply_leave(s, user, user.employee_id, types[lt], start, end, half, reason)
            st.error(err) if err else st.success(f"Applied for {lr.days:g} working day(s). Awaiting approval.")
        st.subheader("My leave history")
        hist = s.scalars(select(LeaveRequest).where(LeaveRequest.employee_id == user.employee_id).order_by(LeaveRequest.created_at.desc())).all()
        for r in hist[:15]:
            c = st.columns([3, 2, 1, 2, 1])
            c[0].write(f"{r.leave_type.name}: {r.start_date:%d %b} - {r.end_date:%d %b %Y}")
            c[1].caption(r.reason or "-")
            c[2].write(f"{r.days:g} d")
            c[3].write(r.status + (f" ({r.decision_remarks})" if r.decision_remarks else ""))
            if r.status in ("Pending", "Approved") and r.end_date >= date.today() and c[4].button("Cancel", key=f"cx_{r.id}"):
                err = svc.cancel_leave(s, user, r.id)
                s.commit()
                st.error(err) if err else st.rerun()


def _approvals(user):
    with get_session() as s:
        ids = visible_employee_ids(s, user)
        q = select(LeaveRequest).where(LeaveRequest.status == "Pending").order_by(LeaveRequest.created_at)
        if ids is not None:
            q = q.where(LeaveRequest.employee_id.in_(ids))
        pend = [r for r in s.scalars(q) if can_approve_for(s, user, r.employee_id)]
        if not pend:
            st.info("No pending leave requests for you to action.")
        for r in pend:
            with st.container(border=True):
                st.write(f"**{r.employee.full_name}** - {r.leave_type.name}, {r.start_date:%d %b} to {r.end_date:%d %b %Y} ({r.days:g} day(s))")
                st.caption(f"Reason: {r.reason or '-'}")
                rem = st.text_input("Remarks", key=f"lrem_{r.id}")
                b = st.columns([1, 1, 6])
                if b[0].button("Approve", key=f"lok_{r.id}"):
                    err = svc.decide_leave(s, user, r.id, True, rem)
                    s.commit()
                    st.error(err) if err else st.rerun()
                if b[1].button("Reject", key=f"lno_{r.id}"):
                    err = svc.decide_leave(s, user, r.id, False, rem)
                    s.commit()
                    st.error(err) if err else st.rerun()


def _calendar(user):
    with get_session() as s:
        y, m = month_picker("lcal")
        ids = visible_employee_ids(s, user)
        q = select(Employee).where(Employee.status.in_(["Active", "On Notice"])).order_by(Employee.emp_code)
        if ids is not None:
            q = q.where(Employee.id.in_(ids))
        emps = s.scalars(q).all()
        hol = holidays_in_month(s, y, m)
        days = range(1, calendar.monthrange(y, m)[1] + 1)
        grid = []
        for e in emps:
            row = {"Employee": e.full_name}
            for d in days:
                dt = date(y, m, d)
                row[str(d)] = "H" if dt in hol else ("·" if dt.weekday() in WEEKLY_OFF_WEEKDAYS else "")
            for r in s.scalars(select(LeaveRequest).where(LeaveRequest.employee_id == e.id, LeaveRequest.status == "Approved")):
                for d in days:
                    dt = date(y, m, d)
                    if r.start_date <= dt <= r.end_date and dt.weekday() not in WEEKLY_OFF_WEEKDAYS and dt not in hol:
                        row[str(d)] = r.leave_type.code
            grid.append(row)
        st.caption("CL/SL/EL/LOP = approved leave · H = holiday · · = weekly off")
        show_df(pd.DataFrame(grid))
        if hol:
            st.caption("Holidays: " + ", ".join(f"{d:%d %b} {n}" for d, n in sorted(hol.items())))


def _balances_admin(user):
    with get_session() as s:
        emps = {f"{e.emp_code} - {e.full_name}": e.id for e in s.scalars(select(Employee).order_by(Employee.emp_code))}
        sel = st.selectbox("Employee", list(emps), key="bal_emp")
        eid, yr = emps[sel], date.today().year
        svc.ensure_balances(s, eid, yr)
        for b in s.scalars(select(LeaveBalance).where(LeaveBalance.employee_id == eid, LeaveBalance.year == yr)):
            c = st.columns([2, 2, 1, 1])
            c[0].write(b.leave_type.name)
            new = c[1].number_input("Allotted", min_value=0.0, value=float(b.allotted), step=0.5, key=f"al_{b.id}")
            c[2].write(f"used {b.used:g}")
            if c[3].button("Save", key=f"sv_{b.id}"):
                if new < b.used:
                    st.error("Allotted cannot be below used days.")
                else:
                    b.allotted = new
                    from services.audit_service import log_action
                    log_action(s, user, "LEAVE_BALANCE_ADJUST", "leave_balance", b.id, f"allotted={new}")
                    st.success("Saved.")


def render(user):
    header("Leave Management", "Apply, approve, track balances and view the leave calendar")
    names = ["Apply & history"]
    if user.role in ADMIN_ROLES or user.role == MANAGER:
        names.append("Approvals")
    names.append("Leave calendar")
    if user.role in ADMIN_ROLES:
        names.append("Balances (HR)")
    t = st.tabs(names)
    for tab, n in zip(t, names):
        with tab:
            {"Apply & history": _apply, "Approvals": _approvals, "Leave calendar": _calendar, "Balances (HR)": _balances_admin}[n](user)
