from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select

from authentication.auth import authenticate, hash_password, verify_password
from database.models import (Attendance, Employee, LeaveBalance, LeaveRequest, LeaveType, PayrollItem,
                             PayrollRun, Payslip, Reimbursement)
from database.seed import DEMO_ACCOUNTS
from database.session import get_session
from services import attendance_service as att
from services import employee_service as emp_svc
from services import leave_service as lv
from services import payroll_service as pay
from services.pdf_service import amount_in_words, build_payslip_pdf
from tests.conftest import make_user


# ---- authentication -------------------------------------------------------------------------
@pytest.mark.parametrize("username", list(DEMO_ACCOUNTS))
def test_all_four_role_logins(username):
    pw, role = DEMO_ACCOUNTS[username]
    user, msg = authenticate(username, pw)
    assert user is not None and user.role == role


def test_bad_password_and_lockout():
    assert authenticate("employee", "wrong")[0] is None
    for _ in range(6):
        authenticate("hradmin", "bad")
    u, msg = authenticate("hradmin", DEMO_ACCOUNTS["hradmin"][0])
    assert u is None and "locked" in msg.lower()
    with get_session() as s:  # unlock for later tests
        from database.models import User
        x = s.scalar(select(User).where(User.username == "hradmin"))
        x.locked_until, x.failed_attempts = None, 0


def test_password_hashing():
    h = hash_password("Abcdef1!")
    assert h != "Abcdef1!" and verify_password("Abcdef1!", h) and not verify_password("x", h)


# ---- employees ------------------------------------------------------------------------------
def test_employee_create_edit_validation():
    hr = make_user("hradmin")
    with get_session() as s:
        dept_id = s.scalar(select(Employee.department_id).limit(1))
        data = dict(first_name="Test", last_name="Person", email="test.person@whbh-demo.example", joining_date=date.today(),
                    department_id=dept_id, status="Active", pan="ABCDE1234F")
        emp, errs, cred = emp_svc.create_employee(s, hr, data, "Employee")
        assert not errs and emp.emp_code.startswith("WHBH") and cred
        dup, errs2, _ = emp_svc.create_employee(s, hr, data)
        assert dup is None and any("already exists" in e for e in errs2)
        bad, errs3, _ = emp_svc.create_employee(s, hr, {**data, "email": "x@y.example", "pan": "BAD"})
        assert bad is None and any("PAN" in e for e in errs3)
        assert emp_svc.update_employee(s, hr, emp.id, {"phone": "+91 99999 11111", "work_location": "Mumbai"}) == []
        assert s.get(Employee, emp.id).work_location == "Mumbai"
        assert emp_svc.update_employee(s, hr, emp.id, {"manager_id": emp.id})  # self-manager rejected


# ---- attendance -----------------------------------------------------------------------------
def test_check_in_out_late_and_hours():
    u = make_user("employee")
    d = date.today() - timedelta(days=400)  # a day with no seeded data
    with get_session() as s:
        rec, err = att.check_in(s, u, u.employee_id, now=datetime.combine(d, time(10, 5)))
        assert err is None and rec.is_late
        _, err = att.check_in(s, u, u.employee_id, now=datetime.combine(d, time(10, 6)))
        assert err  # duplicate
        rec, err = att.check_out(s, u, u.employee_id, now=datetime.combine(d, time(16, 35)))
        assert err is None and rec.work_hours == 6.5 and rec.is_early_departure and rec.status == "Present"


def test_wfh_and_half_day():
    u = make_user("manager")
    d = date.today() - timedelta(days=401)
    with get_session() as s:
        att.check_in(s, u, u.employee_id, wfh=True, now=datetime.combine(d, time(9, 30)))
        rec, _ = att.check_out(s, u, u.employee_id, now=datetime.combine(d, time(12, 0)))
        assert rec.status == "Half Day"
        d2 = d - timedelta(days=1)
        att.check_in(s, u, u.employee_id, wfh=True, now=datetime.combine(d2, time(9, 30)))
        rec, _ = att.check_out(s, u, u.employee_id, now=datetime.combine(d2, time(18, 30)))
        assert rec.status == "Work From Home"


def test_correction_workflow_and_authorisation():
    emp, mgr, other = make_user("employee"), make_user("manager"), make_user("hradmin")
    d = date.today() - timedelta(days=402)
    with get_session() as s:
        c, err = att.request_correction(s, emp, emp.employee_id, d, time(9, 0), time(18, 0), False, "forgot")
        assert err is None
        assert att.decide_correction(s, emp, c.id, True) is not None  # cannot self-approve
        assert att.decide_correction(s, mgr, c.id, True) is None  # direct manager can
        rec = s.scalar(select(Attendance).where(Attendance.employee_id == emp.employee_id, Attendance.work_date == d))
        assert rec.work_hours == 9.0


# ---- leave ----------------------------------------------------------------------------------
def test_leave_apply_approve_balance_and_rules():
    emp, mgr = make_user("employee"), make_user("manager")
    start = date.today() + timedelta(days=60)
    while start.weekday() != 0:
        start += timedelta(days=1)
    with get_session() as s:
        cl = s.scalar(select(LeaveType).where(LeaveType.code == "CL"))
        lv.ensure_balances(s, emp.employee_id, start.year)
        before = lv.get_balance(s, emp.employee_id, cl.id, start.year).available
        lr, err = lv.apply_leave(s, emp, emp.employee_id, cl.id, start, start + timedelta(days=4), False, "trip")
        assert err is None and lr.days == 5
        assert lv.apply_leave(s, emp, emp.employee_id, cl.id, start, start, False, "")[1]  # overlap blocked
        assert lv.decide_leave(s, emp, lr.id, True) is not None  # no self approval
        assert lv.decide_leave(s, mgr, lr.id, True) is None
        assert lv.get_balance(s, emp.employee_id, cl.id, start.year).available == before - 5
        assert lv.cancel_leave(s, emp, lr.id) is None  # future approved leave -> balance restored
        assert lv.get_balance(s, emp.employee_id, cl.id, start.year).available == before


def test_leave_insufficient_balance_and_reject():
    emp, mgr = make_user("employee"), make_user("manager")
    start = date.today() + timedelta(days=120)
    with get_session() as s:
        sl = s.scalar(select(LeaveType).where(LeaveType.code == "SL"))
        _, err = lv.apply_leave(s, emp, emp.employee_id, sl.id, start, start + timedelta(days=60), False, "")
        assert err and "Insufficient" in err
        while start.weekday() > 3:
            start += timedelta(days=1)
        lr, _ = lv.apply_leave(s, emp, emp.employee_id, sl.id, start, start, False, "")
        assert lv.decide_leave(s, mgr, lr.id, False, "busy") is None and lr.status == "Rejected"


# ---- payroll --------------------------------------------------------------------------------
def test_amount_in_words():
    assert amount_in_words(238992.0) == "Two Lakh Thirty Eight Thousand Nine Hundred Ninety Two Rupees Only"
    assert amount_in_words(105.5) == "One Hundred Five Rupees and Fifty Paise Only"


def test_payroll_calculation_matches_manual():
    today = date.today()
    py, pm = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    with get_session() as s:
        run = pay.get_run(s, py, pm)
        assert run and run.status == "Locked" and run.payslips_generated
        for it in s.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id)):
            fixed = it.basic + it.hra + it.allowances
            assert it.gross == pytest.approx(fixed + it.bonus + it.incentive, abs=0.01)
            assert it.lop_amount == pytest.approx(round(fixed * it.lop_days / it.working_days, 2), abs=0.01)
            assert it.total_deductions == pytest.approx(it.pf + it.esi + it.professional_tax + it.tds + it.lop_amount + it.other_deductions, abs=0.01)
            assert it.net_pay == pytest.approx(it.gross - it.total_deductions + it.reimbursements, abs=0.01)
            assert it.paid_days + it.lop_days == pytest.approx(it.working_days)
        lop_items = [i for i in s.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id)) if i.lop_days > 0]
        assert lop_items, "seed data should include Loss of Pay cases"
        esi = [i for i in s.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id)) if i.esi > 0]
        assert esi and all(i.gross <= 21000 for i in esi)
        reimb = [i for i in s.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id)) if i.reimbursements > 0]
        assert reimb and s.scalar(select(Reimbursement).where(Reimbursement.status == "Paid"))


def test_pf_capped_at_wage_ceiling():
    today = date.today()
    py, pm = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    with get_session() as s:
        run = pay.get_run(s, py, pm)
        top = s.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id, PayrollItem.lop_days == 0)).first()
        assert top.pf == pytest.approx(15000 * 0.12)


def test_payroll_workflow_permissions_and_lock():
    hr, sa, mgr = make_user("hradmin"), make_user("superadmin"), make_user("manager")
    today = date.today()
    with get_session() as s:
        assert pay.create_or_refresh_preview(s, mgr, today.year, today.month)[0] is None  # manager denied
        run, skipped = pay.create_or_refresh_preview(s, hr, today.year, today.month)
        assert run and run.status == "Draft"
        assert pay.hr_review(s, hr, run.id) == "Run must be Validated first."
        errs, _ = pay.validate_run(s, hr, run.id)
        # an employee created earlier without a salary structure must block validation
        missing = [e for e in errs if "missing salary structure" in e]
        assert missing and run.status == "Draft"
        for e in s.scalars(select(Employee).where(Employee.emp_code == "WHBH0021")):
            assert emp_svc.add_salary_structure(s, hr, e.id, date(2024, 1, 1), basic=20000.0, hra=8000.0,
                                                special_allowance=2000.0, other_allowance=0.0) is None
        pay.create_or_refresh_preview(s, hr, today.year, today.month)
        errs, _ = pay.validate_run(s, hr, run.id)
        assert not errs
        assert pay.hr_review(s, hr, run.id) is None
        assert "Super Admin" in pay.approve_run(s, hr, run.id, True)  # HR cannot approve
        assert pay.approve_run(s, sa, run.id, False)  # needs explicit confirmation
        assert pay.approve_run(s, sa, run.id, True) is None
        n, err = pay.generate_payslips(s, hr, run.id)
        assert err is None and n > 0
        assert pay.lock_run(s, sa, run.id, True) is None
        assert pay.create_or_refresh_preview(s, hr, today.year, today.month)[0] is None  # locked
        # locked period blocks attendance edits
        emp = make_user("employee")
        _, err = att.check_in(s, emp, emp.employee_id)
        assert err and "locked" in err.lower()
        assert pay.create_or_refresh_preview(s, hr, today.year, today.month + 1 if today.month < 12 else 1)[0] is None  # future


def test_payslip_pdf_is_valid_and_access_controlled():
    emp, other, hr = make_user("employee"), make_user("manager"), make_user("hradmin")
    today = date.today()
    py, pm = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    with get_session() as s:
        run = pay.get_run(s, py, pm)
        data, err = pay.read_payslip(s, emp, emp.employee_id, run.id)
        assert err is None and data[:4] == b"%PDF" and len(data) > 1500
        denied, err = pay.read_payslip(s, other, emp.employee_id, run.id)  # manager cannot read employee's payslip
        assert denied is None and "own" in err
        assert pay.read_payslip(s, hr, emp.employee_id, run.id)[0]


# ---- documents / uploads --------------------------------------------------------------------
def test_upload_validation_and_document_access():
    from services import document_service as docs
    from utils.validators import validate_upload
    assert validate_upload("a.exe", b"MZ....")[1]
    assert validate_upload("a.pdf", b"not a pdf")[1]
    assert validate_upload("a.pdf", b"%PDF-1.4 ok")[1] is None
    assert validate_upload("big.pdf", b"%PDF" + b"0" * (5 * 1024 * 1024))[1]
    hr, emp, mgr = make_user("hradmin"), make_user("employee"), make_user("manager")
    with get_session() as s:
        d, err = docs.save_document(s, hr, emp.employee_id, "ID Proof", "id.pdf", b"%PDF-1.4 demo")
        assert err is None
        assert docs.read_document(s, emp, d.id)[1] == b"%PDF-1.4 demo"
        assert docs.read_document(s, mgr, d.id)[2]  # manager denied
        other_emp = make_user("manager")
        hr_doc, _ = docs.save_document(s, hr, other_emp.employee_id, "ID Proof", "x.pdf", b"%PDF-1.4 x")
        assert docs.read_document(s, emp, hr_doc.id)[2]  # employee cannot read someone else's
        assert docs.save_document(s, emp, emp.employee_id, "Other", "e.pdf", b"%PDF-1")[1]  # employees cannot upload
