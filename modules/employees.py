from datetime import date

import pandas as pd
import streamlit as st
from sqlalchemy import select

from database.models import (Department, Designation, Document, Employee, OnboardingTask, SalaryStructure)
from database.session import get_session
from services import document_service as docs
from services import employee_service as svc
from utils.permissions import ADMIN_ROLES, MANAGER, ROLES, visible_employee_ids
from utils.ui import header, show_df

STATUSES = ["Active", "On Notice", "Inactive", "Exited"]
GENDERS = ["", "Female", "Male", "Other"]


def _opts(s):
    deps = {d.name: d.id for d in s.scalars(select(Department).order_by(Department.name))}
    des = {d.title: d.id for d in s.scalars(select(Designation).order_by(Designation.title))}
    mgrs = {f"{e.emp_code} - {e.full_name}": e.id for e in s.scalars(select(Employee).where(Employee.status == "Active").order_by(Employee.emp_code))}
    return deps, des, mgrs


def _directory(s, user):
    ids = visible_employee_ids(s, user)
    deps, _, _ = _opts(s)
    c = st.columns([3, 2, 2])
    q = c[0].text_input("Search name / ID / email", key="emp_q")
    dep = c[1].selectbox("Department", ["All"] + list(deps), key="emp_dep")
    stt = c[2].selectbox("Status", ["All"] + STATUSES, key="emp_stt")
    qry = select(Employee).order_by(Employee.emp_code)
    if ids is not None:
        qry = qry.where(Employee.id.in_(ids))
    rows = []
    for e in s.scalars(qry):
        if q and q.lower() not in f"{e.full_name} {e.emp_code} {e.email}".lower():
            continue
        if dep != "All" and (not e.department or e.department.name != dep):
            continue
        if stt != "All" and e.status != stt:
            continue
        rows.append({"Emp ID": e.emp_code, "Name": e.full_name, "Department": e.department.name if e.department else "",
                     "Designation": e.designation.title if e.designation else "", "Manager": e.manager.full_name if e.manager else "",
                     "Joined": e.joining_date, "Status": e.status, "Email": e.email})
    st.caption(f"{len(rows)} employee(s)")
    show_df(pd.DataFrame(rows))


def _form(s, emp=None):
    deps, des, mgrs = _opts(s)
    g = lambda k, d="": getattr(emp, k) if emp is not None and getattr(emp, k) is not None else d
    c1, c2 = st.columns(2)
    fn = c1.text_input("First name *", g("first_name"))
    ln = c2.text_input("Last name", g("last_name"))
    email = c1.text_input("Work email *", g("email"))
    phone = c2.text_input("Phone", g("phone"))
    dob = c1.date_input("Date of birth", g("dob", date(1995, 1, 1)), min_value=date(1950, 1, 1), max_value=date.today())
    gender = c2.selectbox("Gender", GENDERS, index=GENDERS.index(g("gender")) if g("gender") in GENDERS else 0)
    addr = st.text_area("Address", g("address"))
    emerg = st.text_input("Emergency contact", g("emergency_contact"))
    st.markdown("**Work information**")
    c1, c2, c3 = st.columns(3)
    dnames, tnames, mnames = list(deps), list(des), ["(none)"] + list(mgrs)
    cur_d = next((k for k, v in deps.items() if v == g("department_id", None)), dnames[0])
    cur_t = next((k for k, v in des.items() if v == g("designation_id", None)), tnames[0])
    cur_m = next((k for k, v in mgrs.items() if v == g("manager_id", None)), "(none)")
    dep = c1.selectbox("Department", dnames, index=dnames.index(cur_d))
    dsg = c2.selectbox("Designation", tnames, index=tnames.index(cur_t))
    mgr = c3.selectbox("Reporting manager", mnames, index=mnames.index(cur_m) if cur_m in mnames else 0)
    c1, c2, c3 = st.columns(3)
    jd = c1.date_input("Joining date *", g("joining_date", date.today()))
    status = c2.selectbox("Status", STATUSES, index=STATUSES.index(g("status", "Active")))
    loc = c3.text_input("Work location", g("work_location", "Chennai"))
    st.markdown("**Statutory & bank (restricted - never shared with the AI assistant)**")
    c1, c2 = st.columns(2)
    pan = c1.text_input("PAN", g("pan"), max_chars=10)
    aad = c2.text_input("Aadhaar - last 4 digits only", g("aadhaar_last4"), max_chars=4)
    c1, c2, c3 = st.columns(3)
    bank = c1.text_input("Bank name", g("bank_name"))
    acct = c2.text_input("Account number", g("bank_account"))
    ifsc = c3.text_input("IFSC", g("ifsc"), max_chars=11)
    return dict(first_name=fn, last_name=ln, email=email, phone=phone, dob=dob, gender=gender, address=addr, emergency_contact=emerg,
                department_id=deps[dep], designation_id=des[dsg], manager_id=mgrs.get(mgr), joining_date=jd, status=status,
                work_location=loc, pan=pan, aadhaar_last4=aad, bank_name=bank, bank_account=acct, ifsc=ifsc)


def _add(user):
    st.subheader("Register new employee")
    with get_session() as s:
        with st.form("add_emp"):
            data = _form(s)
            make_login = st.checkbox("Create a login account", value=True)
            role = st.selectbox("Login role", ROLES, index=3)
            ok = st.form_submit_button("Create employee")
        if ok:
            emp, errs, cred = svc.create_employee(s, user, data, role if make_login else None)
            if errs:
                for e in errs:
                    st.error(e)
            else:
                s.commit()
                st.success(f"Employee created: {emp.emp_code} - {emp.full_name}. Add a salary structure next.")
                if cred:
                    st.info(f"One-time login (share securely, ask them to change it): `{cred}`")


def _edit(user):
    with get_session() as s:
        emps = {f"{e.emp_code} - {e.full_name}": e.id for e in s.scalars(select(Employee).order_by(Employee.emp_code))}
        sel = st.selectbox("Select employee", list(emps), key="edit_sel")
        emp = s.get(Employee, emps[sel])
        st.caption("Masked on screen: PAN " + ("*" * 6 + emp.pan[-4:] if emp.pan else "-"))
        with st.form("edit_emp"):
            data = _form(s, emp)
            ok = st.form_submit_button("Save changes")
        if ok:
            errs = svc.update_employee(s, user, emp.id, data)
            if errs:
                for e in errs:
                    st.error(e)
            else:
                st.success("Employee updated.")
        with st.expander("Deactivate employee (soft delete - records are retained)"):
            confirm = st.checkbox("I confirm I want to mark this employee as Exited and disable their login", key="deact_c")
            if st.button("Deactivate", disabled=not confirm):
                svc.deactivate_employee(s, user, emp.id)
                st.success("Employee deactivated.")
        st.markdown("**Onboarding checklist**")
        for t in s.scalars(select(OnboardingTask).where(OnboardingTask.employee_id == emp.id)):
            done = st.checkbox(t.task, value=t.is_done, key=f"ob_{t.id}")
            if done != t.is_done:
                t.is_done = done
                from datetime import datetime
                t.completed_at = datetime.now() if done else None


def _salary(user):
    with get_session() as s:
        emps = {f"{e.emp_code} - {e.full_name}": e.id for e in s.scalars(select(Employee).order_by(Employee.emp_code))}
        sel = st.selectbox("Employee", list(emps), key="sal_sel")
        eid = emps[sel]
        cur = svc.current_salary(s, eid, date.today())
        hist = s.scalars(select(SalaryStructure).where(SalaryStructure.employee_id == eid).order_by(SalaryStructure.effective_from.desc())).all()
        if hist:
            show_df(pd.DataFrame([{"Effective from": h.effective_from, "Basic": h.basic, "HRA": h.hra, "Special": h.special_allowance,
                                   "Other": h.other_allowance, "Fixed gross": h.fixed_gross, "PF": h.pf_applicable, "ESI": h.esi_applicable,
                                   "PT": h.pt_applicable, "Monthly TDS": h.monthly_tds} for h in hist]))
        with st.form("sal_form"):
            st.markdown("**New salary structure (effective-dated)**")
            c = st.columns(4)
            eff = c[0].date_input("Effective from", date.today().replace(day=1))
            basic = c[1].number_input("Basic", min_value=0.0, value=float(cur.basic if cur else 0), step=500.0)
            hra = c[2].number_input("HRA", min_value=0.0, value=float(cur.hra if cur else 0), step=500.0)
            sp = c[3].number_input("Special allowance", min_value=0.0, value=float(cur.special_allowance if cur else 0), step=500.0)
            c = st.columns(5)
            oth = c[0].number_input("Other allowance", min_value=0.0, value=float(cur.other_allowance if cur else 0), step=500.0)
            tds = c[1].number_input("Monthly TDS (HR-entered)", min_value=0.0, value=float(cur.monthly_tds if cur else 0), step=100.0)
            pf = c[2].checkbox("PF applicable", value=cur.pf_applicable if cur else True)
            esi = c[3].checkbox("ESI applicable", value=cur.esi_applicable if cur else True)
            pt = c[4].checkbox("Prof. tax applicable", value=cur.pt_applicable if cur else True)
            ok = st.form_submit_button("Save salary structure")
        if ok:
            err = svc.add_salary_structure(s, user, eid, eff, basic=basic, hra=hra, special_allowance=sp, other_allowance=oth,
                                           pf_applicable=pf, esi_applicable=esi, pt_applicable=pt, monthly_tds=tds)
            st.error(err) if err else st.success(f"Saved. Fixed gross: ₹{basic + hra + sp + oth:,.2f}")


def _documents(user):
    with get_session() as s:
        emps = {f"{e.emp_code} - {e.full_name}": e.id for e in s.scalars(select(Employee).order_by(Employee.emp_code))}
        sel = st.selectbox("Employee", list(emps), key="doc_sel")
        eid = emps[sel]
        with st.form("doc_up", clear_on_submit=True):
            dtype = st.selectbox("Document type", docs.DOC_TYPES)
            f = st.file_uploader("File (PDF, PNG, JPG, DOCX - max 5 MB)", type=["pdf", "png", "jpg", "jpeg", "docx"])
            ok = st.form_submit_button("Upload")
        if ok and f:
            doc, err = docs.save_document(s, user, eid, dtype, f.name, f.getvalue())
            st.error(err) if err else st.success("Document uploaded.")
        for d in s.scalars(select(Document).where(Document.employee_id == eid).order_by(Document.uploaded_at.desc())):
            c = st.columns([3, 2, 2])
            c[0].write(f"📄 {d.doc_type} - {d.original_name}")
            c[1].caption(f"{d.uploaded_at:%d %b %Y} · {d.size_bytes // 1024} KB")
            name, data, err = docs.read_document(s, user, d.id)
            if data:
                c[2].download_button("Download", data, file_name=name, key=f"dl_doc_{d.id}")


def render(user):
    if user.role == MANAGER:
        header("My Team", "Your direct reports")
        with get_session() as s:
            _directory(s, user)
        return
    header("Employee Management", "Directory, registration, salary structures and documents")
    tabs = st.tabs(["Directory", "Add employee", "Edit / Profile", "Salary structure", "Documents"])
    with tabs[0]:
        with get_session() as s:
            _directory(s, user)
    with tabs[1]:
        _add(user)
    with tabs[2]:
        _edit(user)
    with tabs[3]:
        _salary(user)
    with tabs[4]:
        _documents(user)
