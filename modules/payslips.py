import calendar

import streamlit as st
from sqlalchemy import select

from database.models import Employee, Payslip, PayrollItem, PayrollRun
from database.session import get_session
from services import payroll_service as svc
from utils.permissions import ADMIN_ROLES
from utils.ui import header, show_df
import pandas as pd


def render(user):
    header("Payslips", "Download your PDF payslips" if user.role not in ADMIN_ROLES else "Download payslips for any employee")
    with get_session() as s:
        eid = user.employee_id
        if user.role in ADMIN_ROLES:
            emps = {f"{e.emp_code} - {e.full_name}": e.id for e in s.scalars(select(Employee).order_by(Employee.emp_code))}
            eid = emps[st.selectbox("Employee", list(emps))]
        if not eid:
            st.info("Your account is not linked to an employee record.")
            return
        rows = s.execute(select(Payslip, PayrollRun).join(PayrollRun, PayrollRun.id == Payslip.run_id)
                         .where(Payslip.employee_id == eid, PayrollRun.status == "Locked")
                         .order_by(PayrollRun.year.desc(), PayrollRun.month.desc())).all()
        if not rows:
            st.info("No payslips are available yet. They appear after payroll is approved and locked.")
            return
        for ps, run in rows:
            it = s.scalar(select(PayrollItem).where(PayrollItem.run_id == run.id, PayrollItem.employee_id == eid))
            with st.container(border=True):
                c = st.columns([2, 1, 1, 1, 1])
                c[0].markdown(f"**{calendar.month_name[run.month]} {run.year}**")
                c[1].metric("Gross", f"₹{it.gross:,.0f}")
                c[2].metric("Deductions", f"₹{it.total_deductions:,.0f}")
                c[3].metric("Net pay", f"₹{it.net_pay:,.0f}")
                data, err = svc.read_payslip(s, user, eid, run.id)
                if data:
                    c[4].download_button("Download PDF", data, file_name=f"payslip_{run.year}-{run.month:02d}.pdf", mime="application/pdf", key=f"ps_{ps.id}")
                else:
                    c[4].error(err)
