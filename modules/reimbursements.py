from datetime import date

import pandas as pd
import streamlit as st
from sqlalchemy import select

from database.models import Employee, Reimbursement
from database.session import get_session
from services import document_service as docs
from services.audit_service import log_action, notify_employee
from utils.config import RECEIPT_REQUIRED_ABOVE
from utils.permissions import ADMIN_ROLES, MANAGER, can_approve_for, visible_employee_ids
from utils.ui import header, show_df

CATEGORIES = ["Travel", "Meals", "Internet", "Phone", "Office Supplies", "Training", "Medical", "Other"]


def _submit(user):
    if not user.employee_id:
        st.info("Your account is not linked to an employee record.")
        return
    with get_session() as s:
        with st.form("reimb_form", clear_on_submit=True):
            c = st.columns(3)
            cat = c[0].selectbox("Category", CATEGORIES)
            amt = c[1].number_input("Amount (INR)", min_value=0.0, step=50.0)
            d = c[2].date_input("Expense date", date.today(), max_value=date.today())
            desc = st.text_input("Description", max_chars=300)
            f = st.file_uploader(f"Receipt (required above ₹{RECEIPT_REQUIRED_ABOVE:g}) - PDF/PNG/JPG, max 5 MB", type=["pdf", "png", "jpg", "jpeg"])
            ok = st.form_submit_button("Submit claim")
        if ok:
            if amt <= 0:
                st.error("Amount must be greater than zero.")
            elif amt > RECEIPT_REQUIRED_ABOVE and not f:
                st.error("A receipt is required for this amount.")
            else:
                path, err = (None, None)
                if f:
                    path, err = docs.save_receipt(user.employee_id, f.name, f.getvalue())
                if err:
                    st.error(err)
                else:
                    r = Reimbursement(employee_id=user.employee_id, category=cat, amount=amt, expense_date=d, description=desc.strip(),
                                      receipt_path=path or "", receipt_name=f.name if f else "")
                    s.add(r)
                    s.flush()
                    emp = s.get(Employee, user.employee_id)
                    if emp.manager_id:
                        notify_employee(s, emp.manager_id, f"{emp.full_name} submitted a ₹{amt:,.0f} {cat} claim.")
                    log_action(s, user, "REIMBURSEMENT_SUBMIT", "reimbursement", r.id, f"{cat} {amt}")
                    st.success("Claim submitted.")
        mine = s.scalars(select(Reimbursement).where(Reimbursement.employee_id == user.employee_id).order_by(Reimbursement.created_at.desc())).all()
        if mine:
            show_df(pd.DataFrame([{"Date": r.expense_date, "Category": r.category, "Amount": r.amount, "Status": r.status, "Remarks": r.remarks} for r in mine]))


def _approve(user):
    with get_session() as s:
        ids = visible_employee_ids(s, user)
        q = select(Reimbursement).where(Reimbursement.status == "Submitted").order_by(Reimbursement.created_at)
        if ids is not None:
            q = q.where(Reimbursement.employee_id.in_(ids))
        pend = [r for r in s.scalars(q) if can_approve_for(s, user, r.employee_id)]
        if not pend:
            st.info("No claims awaiting manager approval.")
        for r in pend:
            with st.container(border=True):
                st.write(f"**{r.employee.full_name}** - {r.category} ₹{r.amount:,.2f} on {r.expense_date:%d %b %Y}")
                st.caption(r.description or "-")
                name, data, _ = docs.read_receipt(s, user, r.id)
                if data:
                    st.download_button("View receipt", data, file_name=name, key=f"rc_{r.id}")
                rem = st.text_input("Remarks", key=f"rr_{r.id}")
                b = st.columns([1, 1, 6])
                if b[0].button("Approve", key=f"ra_{r.id}"):
                    r.status, r.manager_user_id, r.remarks = "Manager Approved", user.user_id, rem[:300]
                    notify_employee(s, r.employee_id, "Your reimbursement was approved by your manager and sent to HR.")
                    log_action(s, user, "REIMBURSEMENT_MANAGER_APPROVE", "reimbursement", r.id)
                    s.commit()
                    st.rerun()
                if b[1].button("Reject", key=f"rj_{r.id}"):
                    r.status, r.manager_user_id, r.remarks = "Rejected", user.user_id, rem[:300] or "Rejected"
                    notify_employee(s, r.employee_id, "Your reimbursement was rejected.")
                    log_action(s, user, "REIMBURSEMENT_REJECT", "reimbursement", r.id)
                    s.commit()
                    st.rerun()


def _verify(user):
    with get_session() as s:
        pend = s.scalars(select(Reimbursement).where(Reimbursement.status == "Manager Approved").order_by(Reimbursement.created_at)).all()
        pend = [r for r in pend if r.employee_id != user.employee_id]
        if not pend:
            st.info("No claims awaiting HR verification.")
        for r in pend:
            with st.container(border=True):
                st.write(f"**{r.employee.full_name}** - {r.category} ₹{r.amount:,.2f} ({r.expense_date:%d %b %Y})")
                name, data, _ = docs.read_receipt(s, user, r.id)
                if data:
                    st.download_button("View receipt", data, file_name=name, key=f"hrc_{r.id}")
                rem = st.text_input("Remarks", key=f"hrr_{r.id}")
                b = st.columns([1, 1, 6])
                if b[0].button("Verify (include in next payroll)", key=f"hv_{r.id}"):
                    r.status, r.hr_user_id, r.remarks = "HR Verified", user.user_id, rem[:300]
                    notify_employee(s, r.employee_id, "Your reimbursement was verified and will be paid with payroll.")
                    log_action(s, user, "REIMBURSEMENT_HR_VERIFY", "reimbursement", r.id)
                    s.commit()
                    st.rerun()
                if b[1].button("Reject", key=f"hj_{r.id}"):
                    r.status, r.hr_user_id, r.remarks = "Rejected", user.user_id, rem[:300] or "Rejected by HR"
                    log_action(s, user, "REIMBURSEMENT_REJECT", "reimbursement", r.id)
                    s.commit()
                    st.rerun()


def _history(user):
    with get_session() as s:
        ids = visible_employee_ids(s, user)
        q = select(Reimbursement).order_by(Reimbursement.created_at.desc())
        if ids is not None:
            q = q.where(Reimbursement.employee_id.in_(ids))
        show_df(pd.DataFrame([{"Emp ID": r.employee.emp_code, "Name": r.employee.full_name, "Category": r.category, "Amount": r.amount,
                               "Expense date": r.expense_date, "Status": r.status, "Remarks": r.remarks} for r in s.scalars(q)]))


def render(user):
    header("Reimbursements", "Submit claims, manager approval, HR verification and history")
    names = ["My claims"]
    if user.role in ADMIN_ROLES or user.role == MANAGER:
        names.append("Manager approval")
    if user.role in ADMIN_ROLES:
        names.append("HR verification")
    if user.role != "Employee":
        names.append("History")
    t = st.tabs(names)
    fn = {"My claims": _submit, "Manager approval": _approve, "HR verification": _verify, "History": _history}
    for tab, n in zip(t, names):
        with tab:
            fn[n](user)
