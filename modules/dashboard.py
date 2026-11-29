import calendar
from datetime import date

import pandas as pd
import streamlit as st
from sqlalchemy import func, select

from database.models import (Attendance, AttendanceCorrection, Department, Employee, LeaveRequest, PayrollItem,
                             PayrollRun, Reimbursement, Notification)
from database.session import get_session
from services.attendance_service import daily_status, month_summary
from services.leave_service import ensure_balances
from utils.permissions import ADMIN_ROLES, MANAGER, visible_employee_ids
from utils.ui import header, show_df


def _admin(s, user):
    today = date.today()
    first = today.replace(day=1)
    total = s.scalar(select(func.count(Employee.id)))
    active = s.scalar(select(func.count(Employee.id)).where(Employee.status == "Active"))
    new30 = s.scalar(select(func.count(Employee.id)).where(Employee.joining_date >= date.fromordinal(today.toordinal() - 30)))
    on_leave = s.scalar(select(func.count(func.distinct(LeaveRequest.employee_id))).where(
        LeaveRequest.status == "Approved", LeaveRequest.start_date <= today, LeaveRequest.end_date >= today))
    present = s.scalar(select(func.count(Attendance.id)).where(Attendance.work_date == today))
    pend_leave = s.scalar(select(func.count(LeaveRequest.id)).where(LeaveRequest.status == "Pending"))
    pend_corr = s.scalar(select(func.count(AttendanceCorrection.id)).where(AttendanceCorrection.status == "Pending"))
    pend_reimb = s.scalar(select(func.count(Reimbursement.id)).where(Reimbursement.status.in_(["Submitted", "Manager Approved", "HR Verified"]),
                                                                    Reimbursement.payroll_run_id.is_(None)))
    last = s.scalars(select(PayrollRun).order_by(PayrollRun.year.desc(), PayrollRun.month.desc())).first()
    payroll_cost, pr_label = 0.0, "No payroll yet"
    if last:
        payroll_cost = s.scalar(select(func.coalesce(func.sum(PayrollItem.net_pay), 0.0)).where(PayrollItem.run_id == last.id))
        pr_label = f"Net payroll {calendar.month_abbr[last.month]} {last.year} ({last.status})"
    r1 = st.columns(4)
    r1[0].metric("Total employees", total)
    r1[1].metric("Active employees", active)
    r1[2].metric("New joiners (30 days)", new30)
    r1[3].metric("On leave today", on_leave)
    r2 = st.columns(4)
    r2[0].metric("Today's attendance", f"{present}/{active}")
    r2[1].metric("Pending leave requests", pend_leave)
    r2[2].metric(pr_label, f"₹{payroll_cost:,.0f}")
    r2[3].metric("Pending reimbursements", pend_reimb)
    if pend_corr:
        st.info(f"{pend_corr} attendance correction request(s) pending.")
    c1, c2 = st.columns(2)
    rows = s.execute(select(Department.name, func.count(Employee.id)).join(Employee, Employee.department_id == Department.id)
                     .where(Employee.status == "Active").group_by(Department.name)).all()
    c1.subheader("Employees by department")
    if rows:
        c1.bar_chart(pd.DataFrame(rows, columns=["Department", "Employees"]).set_index("Department"))
    c2.subheader(f"Attendance - {calendar.month_name[today.month]}")
    att = s.execute(select(Attendance.work_date, func.count(Attendance.id)).where(Attendance.work_date >= first)
                    .group_by(Attendance.work_date).order_by(Attendance.work_date)).all()
    if att:
        c2.bar_chart(pd.DataFrame(att, columns=["Date", "Present"]).set_index("Date"))
    else:
        c2.caption("No attendance recorded this month yet.")


def _manager(s, user):
    today = date.today()
    team = [i for i in visible_employee_ids(s, user) if i != user.employee_id]
    on_leave = s.scalar(select(func.count(func.distinct(LeaveRequest.employee_id))).where(
        LeaveRequest.employee_id.in_(team), LeaveRequest.status == "Approved", LeaveRequest.start_date <= today, LeaveRequest.end_date >= today)) if team else 0
    pend = s.scalar(select(func.count(LeaveRequest.id)).where(LeaveRequest.employee_id.in_(team), LeaveRequest.status == "Pending")) if team else 0
    corr = s.scalar(select(func.count(AttendanceCorrection.id)).where(AttendanceCorrection.employee_id.in_(team), AttendanceCorrection.status == "Pending")) if team else 0
    rb = s.scalar(select(func.count(Reimbursement.id)).where(Reimbursement.employee_id.in_(team), Reimbursement.status == "Submitted")) if team else 0
    present = s.scalar(select(func.count(Attendance.id)).where(Attendance.employee_id.in_(team), Attendance.work_date == today)) if team else 0
    c = st.columns(5)
    c[0].metric("Team size", len(team)); c[1].metric("Present today", present); c[2].metric("On leave today", on_leave)
    c[3].metric("Leave approvals", pend); c[4].metric("Other approvals", corr + rb)
    _employee_panel(s, user)


def _employee_panel(s, user):
    today = date.today()
    if not user.employee_id:
        return
    ensure_balances(s, user.employee_id, today.year)
    rows = daily_status(s, user.employee_id, today.year, today.month)
    sm = month_summary(rows)
    st.subheader("My month")
    c = st.columns(5)
    for col, (k, v) in zip(c, [("Present", sm["Present"]), ("WFH", sm["WFH"]), ("Absent", sm["Absent"]), ("Late marks", sm["Late"]), ("Hours", sm["Hours"])]):
        col.metric(k, v)
    from database.models import LeaveBalance
    bals = s.scalars(select(LeaveBalance).where(LeaveBalance.employee_id == user.employee_id, LeaveBalance.year == today.year)).all()
    st.subheader("My leave balances")
    cols = st.columns(max(len(bals), 1))
    for col, b in zip(cols, bals):
        col.metric(b.leave_type.name, f"{b.available:g} / {b.allotted:g}")
    hours = pd.DataFrame([{"Date": r["Date"], "Hours": r["Hours"]} for r in rows if r["Hours"]]).set_index("Date") if any(r["Hours"] for r in rows) else None
    if hours is not None:
        st.subheader("Hours worked this month")
        st.bar_chart(hours)


def render(user):
    header(f"Welcome, {user.display_name.split()[0]}", f"{user.role} dashboard - {date.today():%A, %d %B %Y}")
    with get_session() as s:
        if user.role in ADMIN_ROLES:
            _admin(s, user)
        elif user.role == MANAGER:
            _manager(s, user)
        else:
            _employee_panel(s, user)
        notes = s.scalars(select(Notification).where(Notification.user_id == user.user_id).order_by(Notification.created_at.desc()).limit(5)).all()
        if notes:
            st.subheader("Recent notifications")
            for n in notes:
                st.caption(f"{n.created_at:%d %b %H:%M} - {n.message}")
