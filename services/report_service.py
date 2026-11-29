"""Report builders. Every report is scoped by the caller's permissions; no PAN/Aadhaar/bank data is exported."""
import io
from datetime import date

import pandas as pd
from sqlalchemy import select

from database.models import (Employee, LeaveRequest, PayrollItem, PayrollRun, Reimbursement)
from services.attendance_service import daily_status, month_summary
from utils.permissions import ADMIN_ROLES, MANAGER, visible_employee_ids

REPORTS = {
    "Employee report": "employee", "Attendance report": "attendance", "Leave report": "leave",
    "Payroll report": "payroll", "Department report": "department", "Reimbursement report": "reimbursement",
}


def available_reports(user):
    if user.role in ADMIN_ROLES:
        return list(REPORTS)
    return [r for r in REPORTS if REPORTS[r] in ("employee", "attendance", "leave", "reimbursement")] if user.role == MANAGER else []


def _emps(session, user, dept_id=None):
    ids = visible_employee_ids(session, user)
    q = select(Employee)
    if ids is not None:
        q = q.where(Employee.id.in_(ids))
    if dept_id:
        q = q.where(Employee.department_id == dept_id)
    return session.scalars(q.order_by(Employee.emp_code)).all()


def build_report(session, user, kind, year, month, dept_id=None) -> pd.DataFrame:
    emps = _emps(session, user, dept_id)
    if kind == "employee":
        return pd.DataFrame([{"Emp ID": e.emp_code, "Name": e.full_name, "Email": e.email,
                              "Department": e.department.name if e.department else "", "Designation": e.designation.title if e.designation else "",
                              "Manager": e.manager.full_name if e.manager else "", "Joined": e.joining_date, "Status": e.status} for e in emps])
    if kind == "attendance":
        rows = []
        for e in emps:
            sm = month_summary(daily_status(session, e.id, year, month))
            rows.append({"Emp ID": e.emp_code, "Name": e.full_name, **sm})
        return pd.DataFrame(rows)
    if kind == "leave":
        ids = [e.id for e in emps]
        q = select(LeaveRequest).where(LeaveRequest.employee_id.in_(ids)).order_by(LeaveRequest.start_date.desc())
        return pd.DataFrame([{"Emp ID": r.employee.emp_code, "Name": r.employee.full_name, "Type": r.leave_type.name, "From": r.start_date,
                              "To": r.end_date, "Days": r.days, "Status": r.status, "Reason": r.reason} for r in session.scalars(q)
                             if r.start_date.year == year])
    if kind == "payroll":
        if user.role not in ADMIN_ROLES:
            return pd.DataFrame()
        run = session.scalar(select(PayrollRun).where(PayrollRun.year == year, PayrollRun.month == month))
        if not run:
            return pd.DataFrame()
        ids = {e.id for e in emps}
        return pd.DataFrame([{"Emp ID": i.employee.emp_code, "Name": i.employee.full_name, "Working days": i.working_days,
                              "Paid days": i.paid_days, "LOP days": i.lop_days, "Basic": i.basic, "HRA": i.hra, "Allowances": i.allowances,
                              "Bonus": i.bonus, "Incentive": i.incentive, "Gross": i.gross, "PF": i.pf, "ESI": i.esi,
                              "Prof. Tax": i.professional_tax, "TDS": i.tds, "LOP amount": i.lop_amount, "Other ded.": i.other_deductions,
                              "Total deductions": i.total_deductions, "Reimbursements": i.reimbursements, "Net pay": i.net_pay,
                              "Run status": run.status}
                             for i in session.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id)) if i.employee_id in ids])
    if kind == "department":
        df = build_report(session, user, "employee", year, month, dept_id)
        if df.empty:
            return df
        out = df.groupby("Department").agg(Employees=("Emp ID", "count"),
                                           Active=("Status", lambda s: (s == "Active").sum())).reset_index()
        if user.role in ADMIN_ROLES:
            run = session.scalar(select(PayrollRun).where(PayrollRun.year == year, PayrollRun.month == month))
            if run:
                pr = build_report(session, user, "payroll", year, month, dept_id)
                if not pr.empty:
                    m = df[["Emp ID", "Department"]].merge(pr[["Emp ID", "Gross", "Net pay"]], on="Emp ID")
                    agg = m.groupby("Department")[["Gross", "Net pay"]].sum().reset_index()
                    out = out.merge(agg, on="Department", how="left")
        return out
    if kind == "reimbursement":
        ids = [e.id for e in emps]
        q = select(Reimbursement).where(Reimbursement.employee_id.in_(ids)).order_by(Reimbursement.created_at.desc())
        return pd.DataFrame([{"Emp ID": r.employee.emp_code, "Name": r.employee.full_name, "Category": r.category, "Amount": r.amount,
                              "Expense date": r.expense_date, "Status": r.status} for r in session.scalars(q)])
    return pd.DataFrame()


def to_csv(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8")


def to_excel(df: pd.DataFrame, sheet="Report") -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name=sheet[:31])
    return buf.getvalue()
