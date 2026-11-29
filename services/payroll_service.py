"""Payroll engine and workflow.

Statutory parameters come from the effective-dated `statutory_rules` table. Seeded values are
ILLUSTRATIVE DEFAULTS only and must be verified by the company's compliance owner before real use.
TDS is an HR-entered monthly figure on the salary structure (no income-tax engine is included).
"""
import calendar
import io
import zipfile
from datetime import date, datetime

from sqlalchemy import select

from database.models import (Attendance, Employee, LeaveRequest, PayrollItem, PayrollRun, Payslip,
                             Reimbursement, StatutoryRule)
from services.attendance_service import working_days
from services.audit_service import log_action, notify_employee
from services.employee_service import current_salary
from services.pdf_service import build_payslip_pdf
from utils.config import STORAGE_DIR
from utils.permissions import ADMIN_ROLES, PAYROLL_APPROVER_ROLES

MONTHLY_ORDER = ["Draft", "Validated", "HR Reviewed", "Approved", "Locked"]


def get_rule(session, key, on: date, default=0.0):
    r = session.scalars(select(StatutoryRule).where(StatutoryRule.key == key, StatutoryRule.effective_from <= on)
                        .order_by(StatutoryRule.effective_from.desc())).first()
    return r.value if r else default


def payable_days(session, emp: Employee, year: int, month: int, today: date = None):
    """Returns (working_days, paid_days, lop_days, notes)."""
    today = today or date.today()
    days = working_days(session, year, month)
    start, end = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    att = {a.work_date: a for a in session.scalars(select(Attendance).where(
        Attendance.employee_id == emp.id, Attendance.work_date.between(start, end)))}
    leave_map = {}
    for lr in session.scalars(select(LeaveRequest).where(
            LeaveRequest.employee_id == emp.id, LeaveRequest.status == "Approved",
            LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)):
        d = lr.start_date
        while d <= lr.end_date:
            leave_map[d] = (lr.leave_type.is_paid, 0.5 if lr.half_day else 1.0)
            d = date.fromordinal(d.toordinal() + 1)
    paid, notes = 0.0, []
    for d in days:
        if d < emp.joining_date:
            continue
        if d > today:  # provisional: future days of an in-progress month are treated as payable
            paid += 1
            continue
        a = att.get(d)
        got = 1.0 if a and a.status in ("Present", "Work From Home") else 0.5 if a and a.status == "Half Day" else 0.0
        lv = leave_map.get(d)
        if lv and lv[0]:
            got = min(1.0, got + lv[1])
        paid += got
    if end > today:
        notes.append("Month not complete: remaining days treated as payable (provisional).")
    wd = float(len(days))
    paid = min(paid, wd)
    return wd, round(paid, 2), round(wd - paid, 2), notes


def pending_reimbursement_total(session, employee_id) -> float:
    return sum(r.amount for r in session.scalars(select(Reimbursement).where(
        Reimbursement.employee_id == employee_id, Reimbursement.status == "HR Verified",
        Reimbursement.payroll_run_id.is_(None))))


def compute_item(session, emp: Employee, year: int, month: int, bonus=0.0, incentive=0.0, other_ded=0.0):
    """Pure calculation for one employee; returns (dict | None, warnings)."""
    period_end = date(year, month, calendar.monthrange(year, month)[1])
    sal = current_salary(session, emp.id, period_end)
    warnings = []
    if not sal:
        return None, ["No salary structure effective for this period."]
    wd, paid, lop, notes = payable_days(session, emp, year, month)
    warnings += notes
    if wd == 0:
        return None, ["No working days in month."]
    fixed = sal.fixed_gross
    lop_amount = round(fixed * lop / wd, 2)
    earned_basic = sal.basic * paid / wd
    earned_fixed = fixed - lop_amount
    gross = round(fixed + bonus + incentive, 2)

    pf = 0.0
    if sal.pf_applicable:
        ceiling = get_rule(session, "pf_wage_ceiling", period_end, 15000)
        pf = round(min(earned_basic, ceiling) * get_rule(session, "pf_employee_rate", period_end, 0.12), 2)
    esi = 0.0
    if sal.esi_applicable and fixed <= get_rule(session, "esi_wage_ceiling", period_end, 21000):
        esi = round(earned_fixed * get_rule(session, "esi_employee_rate", period_end, 0.0075), 2)
    pt = 0.0
    if sal.pt_applicable and (earned_fixed + bonus + incentive) >= get_rule(session, "pt_monthly_threshold", period_end, 21000):
        pt = get_rule(session, "pt_monthly_amount", period_end, 0)
    tds = sal.monthly_tds
    total_ded = round(pf + esi + pt + tds + lop_amount + other_ded, 2)
    reimb = round(pending_reimbursement_total(session, emp.id), 2)
    net = round(gross - total_ded + reimb, 2)
    if net < 0:
        warnings.append("Net pay is negative.")
    if not emp.bank_account or not emp.ifsc:
        warnings.append("Bank details missing.")
    if not emp.pan:
        warnings.append("PAN missing.")
    return dict(working_days=wd, paid_days=paid, lop_days=lop, basic=sal.basic, hra=sal.hra,
                allowances=sal.special_allowance + sal.other_allowance, bonus=bonus, incentive=incentive,
                gross=gross, pf=pf, esi=esi, professional_tax=pt, tds=tds, lop_amount=lop_amount,
                other_deductions=other_ded, total_deductions=total_ded, reimbursements=reimb, net_pay=net), warnings


def get_run(session, year, month):
    return session.scalar(select(PayrollRun).where(PayrollRun.year == year, PayrollRun.month == month))


def create_or_refresh_preview(session, user, year, month):
    if user.role not in ADMIN_ROLES:
        return None, "Not authorised."
    today = date.today()
    if (year, month) > (today.year, today.month):
        return None, "Cannot run payroll for a future month."
    run = get_run(session, year, month)
    manual = {}
    if run:
        if run.status in ("Approved", "Locked"):
            return None, f"Payroll for this month is already {run.status.lower()}."
        for it in session.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id)):
            manual[it.employee_id] = (it.bonus, it.incentive, it.other_deductions)
            session.delete(it)
        session.flush()
        run.status = "Draft"
        run.validated_by = run.reviewed_by = None
    else:
        run = PayrollRun(year=year, month=month, created_by=user.user_id)
        session.add(run)
        session.flush()
    period_end = date(year, month, calendar.monthrange(year, month)[1])
    emps = session.scalars(select(Employee).where(Employee.status.in_(["Active", "On Notice"]),
                                                  Employee.joining_date <= period_end)).all()
    skipped = []
    for emp in emps:
        b, i, o = manual.get(emp.id, (0.0, 0.0, 0.0))
        item, warns = compute_item(session, emp, year, month, b, i, o)
        if item is None:
            skipped.append(f"{emp.emp_code}: {'; '.join(warns)}")
            continue
        session.add(PayrollItem(run_id=run.id, employee_id=emp.id, warnings="; ".join(warns), **item))
    log_action(session, user, "PAYROLL_PREVIEW", "payroll_run", run.id, f"{year}-{month:02d}")
    session.flush()
    return run, skipped


def update_manual_adjustments(session, user, run_id, adjustments: dict):
    """adjustments: {employee_id: (bonus, incentive, other_deductions)}; only in Draft."""
    run = session.get(PayrollRun, run_id)
    if user.role not in ADMIN_ROLES or run.status != "Draft":
        return "Adjustments can only be edited by HR while the run is in Draft."
    for emp_id, (b, i, o) in adjustments.items():
        if min(b, i, o) < 0:
            return "Adjustments cannot be negative."
    for it in session.scalars(select(PayrollItem).where(PayrollItem.run_id == run_id)):
        if it.employee_id in adjustments:
            b, i, o = adjustments[it.employee_id]
            res, warns = compute_item(session, it.employee, run.year, run.month, b, i, o)
            for k, v in res.items():
                setattr(it, k, v)
            it.warnings = "; ".join(warns)
    log_action(session, user, "PAYROLL_ADJUST", "payroll_run", run_id)
    return None


def validate_run(session, user, run_id):
    """Returns (errors, warnings). Moves run to Validated only if no errors."""
    run = session.get(PayrollRun, run_id)
    if user.role not in ADMIN_ROLES:
        return ["Not authorised."], []
    if run.status != "Draft":
        return [f"Run is {run.status}; validation applies to Draft runs."], []
    errors, warns = [], []
    period_end = date(run.year, run.month, calendar.monthrange(run.year, run.month)[1])
    items = session.scalars(select(PayrollItem).where(PayrollItem.run_id == run_id)).all()
    covered = {i.employee_id for i in items}
    for emp in session.scalars(select(Employee).where(Employee.status.in_(["Active", "On Notice"]),
                                                      Employee.joining_date <= period_end)):
        if emp.id not in covered:
            errors.append(f"{emp.emp_code} {emp.full_name}: missing salary structure - not in payroll.")
    for it in items:
        tag = f"{it.employee.emp_code} {it.employee.full_name}"
        if it.net_pay < 0:
            errors.append(f"{tag}: negative net pay.")
        if it.lop_days > it.working_days:
            errors.append(f"{tag}: LOP days exceed working days.")
        if it.warnings:
            warns.append(f"{tag}: {it.warnings}")
    if not items:
        errors.append("Payroll has no items.")
    if not errors:
        run.status, run.validated_by = "Validated", user.user_id
        log_action(session, user, "PAYROLL_VALIDATE", "payroll_run", run_id)
    return errors, warns


def hr_review(session, user, run_id):
    run = session.get(PayrollRun, run_id)
    if user.role not in ADMIN_ROLES:
        return "Not authorised."
    if run.status != "Validated":
        return "Run must be Validated first."
    run.status, run.reviewed_by = "HR Reviewed", user.user_id
    log_action(session, user, "PAYROLL_HR_REVIEW", "payroll_run", run_id)
    return None


def approve_run(session, user, run_id, confirm: bool):
    run = session.get(PayrollRun, run_id)
    if user.role not in PAYROLL_APPROVER_ROLES:
        return "Only an authorised payroll approver (Super Admin) can approve payroll."
    if not confirm:
        return "Explicit confirmation is required."
    if run.status != "HR Reviewed":
        return "Run must be HR Reviewed first."
    run.status, run.approved_by, run.approved_at = "Approved", user.user_id, datetime.now()
    for it in session.scalars(select(PayrollItem).where(PayrollItem.run_id == run_id)):
        for r in session.scalars(select(Reimbursement).where(
                Reimbursement.employee_id == it.employee_id, Reimbursement.status == "HR Verified",
                Reimbursement.payroll_run_id.is_(None))):
            r.payroll_run_id = run.id
    log_action(session, user, "PAYROLL_APPROVE", "payroll_run", run_id)
    return None


def _emp_dict(emp: Employee) -> dict:
    mask = lambda s: ("*" * max(len(s) - 4, 0) + s[-4:]) if s else "-"
    return {"emp_code": emp.emp_code, "name": emp.full_name,
            "department": emp.department.name if emp.department else "-",
            "designation": emp.designation.title if emp.designation else "-",
            "joining_date": emp.joining_date, "pan_masked": mask(emp.pan), "bank_masked": mask(emp.bank_account)}


def _item_dict(it: PayrollItem) -> dict:
    return {c.name: getattr(it, c.name) for c in PayrollItem.__table__.columns}


def generate_payslips(session, user, run_id):
    run = session.get(PayrollRun, run_id)
    if user.role not in ADMIN_ROLES:
        return 0, "Not authorised."
    if run.status not in ("Approved", "Locked") or run.status == "Locked" and run.payslips_generated:
        return 0, "Payslips can be generated only for an approved (unlocked) payroll."
    n = 0
    for it in session.scalars(select(PayrollItem).where(PayrollItem.run_id == run_id)):
        pdf = build_payslip_pdf(_emp_dict(it.employee), _item_dict(it), run.year, run.month)
        rel = f"payslips/{run.year}-{run.month:02d}/{it.employee.emp_code}.pdf"
        path = STORAGE_DIR / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pdf)
        ps = session.scalar(select(Payslip).where(Payslip.run_id == run_id, Payslip.employee_id == it.employee_id))
        if ps:
            ps.file_path, ps.generated_at = rel, datetime.now()
        else:
            session.add(Payslip(run_id=run_id, employee_id=it.employee_id, file_path=rel))
        notify_employee(session, it.employee_id, f"Your payslip for {calendar.month_name[run.month]} {run.year} is available.")
        n += 1
    run.payslips_generated = True
    log_action(session, user, "PAYSLIPS_GENERATED", "payroll_run", run_id, f"count={n}")
    return n, None


def lock_run(session, user, run_id, confirm: bool):
    run = session.get(PayrollRun, run_id)
    if user.role not in PAYROLL_APPROVER_ROLES:
        return "Only an authorised payroll approver can lock the period."
    if run.status != "Approved" or not run.payslips_generated:
        return "Run must be Approved with payslips generated before locking."
    if not confirm:
        return "Explicit confirmation is required."
    run.status, run.locked_by, run.locked_at = "Locked", user.user_id, datetime.now()
    for r in session.scalars(select(Reimbursement).where(Reimbursement.payroll_run_id == run.id)):
        r.status = "Paid"
    log_action(session, user, "PAYROLL_LOCK", "payroll_run", run_id)
    return None


def read_payslip(session, user, employee_id, run_id):
    """Employees (including managers) may only read their own payslip; HR/Super Admin any."""
    if not (user.role in ADMIN_ROLES or user.employee_id == employee_id):
        log_action(session, user, "PAYSLIP_ACCESS_DENIED", "payslip", f"{run_id}/{employee_id}")
        return None, "You can only access your own payslips."
    ps = session.scalar(select(Payslip).where(Payslip.run_id == run_id, Payslip.employee_id == employee_id))
    if not ps:
        return None, "Payslip not found."
    path = (STORAGE_DIR / ps.file_path).resolve()
    if STORAGE_DIR not in path.parents or not path.exists():
        return None, "Payslip file missing."
    log_action(session, user, "PAYSLIP_DOWNLOAD", "payslip", ps.id)
    return path.read_bytes(), None


def payslips_zip(session, user, run_id):
    if user.role not in ADMIN_ROLES:
        return None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for ps in session.scalars(select(Payslip).where(Payslip.run_id == run_id)):
            p = (STORAGE_DIR / ps.file_path).resolve()
            if STORAGE_DIR in p.parents and p.exists():
                z.write(p, arcname=p.name)
    return buf.getvalue()
