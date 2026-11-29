from datetime import date, datetime, timedelta

from sqlalchemy import select

from database.models import Employee, LeaveBalance, LeaveRequest, LeaveType
from services.attendance_service import holidays_in_month, is_period_locked
from services.audit_service import log_action, notify_employee
from utils.config import WEEKLY_OFF_WEEKDAYS
from utils.permissions import can_approve_for


def count_leave_days(session, start: date, end: date, half_day=False) -> float:
    if half_day:
        return 0.5
    n, d = 0, start
    hol_cache = {}
    while d <= end:
        key = (d.year, d.month)
        if key not in hol_cache:
            hol_cache[key] = holidays_in_month(session, *key)
        if d.weekday() not in WEEKLY_OFF_WEEKDAYS and d not in hol_cache[key]:
            n += 1
        d += timedelta(days=1)
    return float(n)


def ensure_balances(session, employee_id: int, year: int):
    for lt in session.scalars(select(LeaveType).where(LeaveType.tracks_balance == True)):  # noqa: E712
        exists = session.scalar(select(LeaveBalance.id).where(
            LeaveBalance.employee_id == employee_id, LeaveBalance.leave_type_id == lt.id,
            LeaveBalance.year == year))
        if not exists:
            session.add(LeaveBalance(employee_id=employee_id, leave_type_id=lt.id, year=year,
                                     allotted=lt.annual_quota, used=0))
    session.flush()


def get_balance(session, employee_id, leave_type_id, year):
    return session.scalar(select(LeaveBalance).where(
        LeaveBalance.employee_id == employee_id, LeaveBalance.leave_type_id == leave_type_id,
        LeaveBalance.year == year))


def apply_leave(session, user, employee_id, leave_type_id, start, end, half_day, reason):
    if end < start:
        return None, "End date cannot be before start date."
    if half_day and start != end:
        return None, "Half-day leave must be a single date."
    if start.year != end.year:
        return None, "Please split leave requests across calendar years."
    if is_period_locked(session, start) or is_period_locked(session, end):
        return None, "That payroll period is locked; contact HR."
    lt = session.get(LeaveType, leave_type_id)
    days = count_leave_days(session, start, end, half_day)
    if days <= 0:
        return None, "Selected dates contain no working days."
    overlap = session.scalar(select(LeaveRequest.id).where(
        LeaveRequest.employee_id == employee_id, LeaveRequest.status.in_(["Pending", "Approved"]),
        LeaveRequest.start_date <= end, LeaveRequest.end_date >= start))
    if overlap:
        return None, "You already have a pending/approved leave overlapping these dates."
    if lt.tracks_balance:
        ensure_balances(session, employee_id, start.year)
        bal = get_balance(session, employee_id, leave_type_id, start.year)
        pending = sum(r.days for r in session.scalars(select(LeaveRequest).where(
            LeaveRequest.employee_id == employee_id, LeaveRequest.leave_type_id == leave_type_id,
            LeaveRequest.status == "Pending")))
        if bal.available - pending < days:
            return None, f"Insufficient {lt.name} balance (available {bal.available - pending:g}, requested {days:g})."
    lr = LeaveRequest(employee_id=employee_id, leave_type_id=leave_type_id, start_date=start, end_date=end,
                      days=days, half_day=half_day, reason=reason.strip()[:300])
    session.add(lr)
    session.flush()
    emp = session.get(Employee, employee_id)
    if emp.manager_id:
        notify_employee(session, emp.manager_id, f"{emp.full_name} applied for {days:g} day(s) {lt.name}.")
    log_action(session, user, "LEAVE_APPLY", "leave_request", lr.id, f"{days:g} days")
    return lr, None


def decide_leave(session, user, leave_id, approve: bool, remarks=""):
    lr = session.get(LeaveRequest, leave_id)
    if not lr or lr.status != "Pending":
        return "Request is not pending."
    if not can_approve_for(session, user, lr.employee_id):
        return "You are not authorised to decide this request."
    if approve and (is_period_locked(session, lr.start_date) or is_period_locked(session, lr.end_date)):
        return "That payroll period is locked."
    if approve and lr.leave_type.tracks_balance:
        ensure_balances(session, lr.employee_id, lr.start_date.year)
        bal = get_balance(session, lr.employee_id, lr.leave_type_id, lr.start_date.year)
        if bal.available < lr.days:
            return "Employee no longer has sufficient balance."
        bal.used += lr.days  # automatic balance adjustment
    lr.status = "Approved" if approve else "Rejected"
    lr.approver_user_id, lr.decision_remarks, lr.decided_at = user.user_id, remarks[:300], datetime.now()
    notify_employee(session, lr.employee_id, f"Your {lr.leave_type.name} ({lr.start_date} to {lr.end_date}) was {lr.status.lower()}.")
    log_action(session, user, "LEAVE_" + lr.status.upper(), "leave_request", lr.id)
    return None


def cancel_leave(session, user, leave_id):
    lr = session.get(LeaveRequest, leave_id)
    if not lr or lr.employee_id != user.employee_id:
        return "Not your request."
    if lr.status == "Pending":
        lr.status = "Cancelled"
    elif lr.status == "Approved" and lr.start_date > date.today():
        if is_period_locked(session, lr.start_date):
            return "That payroll period is locked."
        lr.status = "Cancelled"
        if lr.leave_type.tracks_balance:
            bal = get_balance(session, lr.employee_id, lr.leave_type_id, lr.start_date.year)
            if bal:
                bal.used = max(0.0, bal.used - lr.days)  # restore balance
    else:
        return "This request can no longer be cancelled."
    log_action(session, user, "LEAVE_CANCEL", "leave_request", lr.id)
    return None
