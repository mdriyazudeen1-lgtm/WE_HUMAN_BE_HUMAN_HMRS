import calendar

import pandas as pd
import streamlit as st
from sqlalchemy import select

from database.models import Employee, PayrollItem, PayrollRun, StatutoryRule
from database.session import get_session
from services import payroll_service as svc
from utils.permissions import PAYROLL_APPROVER_ROLES
from utils.ui import header, month_picker, show_df

STEPS = ["Draft", "Validated", "HR Reviewed", "Approved", "Locked"]


def _progress(status):
    idx = STEPS.index(status)
    st.markdown(" → ".join(f"**{x}**" if i == idx else (f"~~{x}~~" if i < idx else x) for i, x in enumerate(STEPS)))


def render(user):
    header("Payroll Management", "Preview → validate → HR review → approval → payslips → lock")
    st.caption("Statutory rates below are configurable, effective-dated parameters. Seeded values are illustrative defaults - "
               "verify them against current regulations with your compliance advisor before real use. TDS is an HR-entered amount.")
    y, m = month_picker("pay", default_back=1)
    with get_session() as s:
        run = svc.get_run(s, y, m)
        c = st.columns([2, 1, 3])
        c[0].markdown(f"### {calendar.month_name[m]} {y}")
        if run:
            c[1].markdown(f"**Status:** {run.status}")
            _progress(run.status)
        can_regen = (not run) or run.status in ("Draft", "Validated", "HR Reviewed")
        if st.button("Generate / refresh payroll preview", disabled=not can_regen):
            r, skipped = svc.create_or_refresh_preview(s, user, y, m)
            s.commit()
            if r is None:
                st.error(skipped)
            else:
                st.success("Preview generated from salary structures, attendance and approved leave.")
                for k in skipped:
                    st.warning("Not included - " + k)
                st.rerun()
        run = svc.get_run(s, y, m)
        if not run:
            st.info("No payroll run for this month yet.")
            return
        items = s.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id).order_by(PayrollItem.employee_id)).all()
        df = pd.DataFrame([{"employee_id": i.employee_id, "Emp ID": i.employee.emp_code, "Name": i.employee.full_name, "Working": i.working_days,
                            "Paid days": i.paid_days, "LOP days": i.lop_days, "Basic": i.basic, "HRA": i.hra, "Allow.": i.allowances,
                            "Bonus": i.bonus, "Incentive": i.incentive, "Gross": i.gross, "PF": i.pf, "ESI": i.esi, "PT": i.professional_tax,
                            "TDS": i.tds, "LOP ₹": i.lop_amount, "Other ded.": i.other_deductions, "Reimb.": i.reimbursements,
                            "Net pay": i.net_pay, "Notes": i.warnings} for i in items])
        t = st.columns(4)
        t[0].metric("Employees", len(df))
        t[1].metric("Total gross", f"₹{df['Gross'].sum():,.0f}" if len(df) else "-")
        t[2].metric("Total deductions", f"₹{(df['PF'] + df['ESI'] + df['PT'] + df['TDS'] + df['LOP ₹'] + df['Other ded.']).sum():,.0f}" if len(df) else "-")
        t[3].metric("Total net pay", f"₹{df['Net pay'].sum():,.0f}" if len(df) else "-")

        if run.status == "Draft" and len(df):
            st.markdown("**Manual adjustments** (Draft only): edit bonus, incentive or other deductions, then save.")
            edit = st.data_editor(df[["employee_id", "Emp ID", "Name", "Bonus", "Incentive", "Other ded."]], disabled=["employee_id", "Emp ID", "Name"],
                                  hide_index=True, key=f"adj_{run.id}")
            if st.button("Save adjustments & recalculate"):
                adj = {int(r.employee_id): (float(r.Bonus), float(r.Incentive), float(r["Other ded."])) for _, r in edit.iterrows()}
                err = svc.update_manual_adjustments(s, user, run.id, adj)
                s.commit()
                st.error(err) if err else st.rerun()
        show_df(df.drop(columns=["employee_id"]))

        st.markdown("### Workflow actions")
        a = st.columns(5)
        if a[0].button("1. Validate", disabled=run.status != "Draft"):
            errs, warns = svc.validate_run(s, user, run.id)
            s.commit()
            for e in errs:
                st.error(e)
            for w in warns:
                st.warning(w)
            if not errs:
                st.success("Validation passed.")
        if a[1].button("2. HR review complete", disabled=run.status != "Validated"):
            err = svc.hr_review(s, user, run.id)
            s.commit()
            st.error(err) if err else st.rerun()
        can_approve = user.role in PAYROLL_APPROVER_ROLES
        ok_app = st.checkbox("I confirm this payroll is correct and authorise approval", key="ap_conf", disabled=not can_approve)
        if a[2].button("3. Approve payroll", disabled=run.status != "HR Reviewed" or not can_approve):
            err = svc.approve_run(s, user, run.id, ok_app)
            s.commit()
            st.error(err) if err else st.rerun()
        if not can_approve:
            st.caption("Approval and locking are restricted to the Super Admin (authorised payroll approver).")
        if a[3].button("4. Generate PDF payslips", disabled=run.status != "Approved"):
            n, err = svc.generate_payslips(s, user, run.id)
            s.commit()
            st.error(err) if err else st.success(f"{n} payslip(s) generated and employees notified.")
        ok_lock = st.checkbox("I confirm locking this period (attendance and leave for this month become read-only)", key="lk_conf", disabled=not can_approve)
        if a[4].button("5. Lock period", disabled=run.status != "Approved" or not run.payslips_generated or not can_approve):
            err = svc.lock_run(s, user, run.id, ok_lock)
            s.commit()
            st.error(err) if err else st.rerun()
        if run.payslips_generated:
            z = svc.payslips_zip(s, user, run.id)
            if z:
                st.download_button("Download all payslips (ZIP)", z, file_name=f"payslips_{y}-{m:02d}.zip")

        with st.expander("Statutory parameters in force (effective-dated)"):
            show_df(pd.DataFrame([{"Key": r.key, "Value": r.value, "Effective from": r.effective_from, "Note": r.description}
                                  for r in s.scalars(select(StatutoryRule).order_by(StatutoryRule.key, StatutoryRule.effective_from.desc()))]))
