import calendar
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from database.models import (Attendance, AttendanceCorrection, Employee, Holiday, LeaveRequest,
                             PayrollRun)
from services.audit_service import log_action, notify_employee
from utils.config import (EARLY_LEAVE_BEFORE, HALF_DAY_THRESHOLD_HOURS, LATE_GRACE_MINUTES,
                          OFFICE_START, WEEKLY_OFF_WEEKDAYS)
from utils.permissions import can_approve_for


def holidays_in_month(session, year, month) -> dict:
    start, end = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    return {h.holiday_date: h.name for h in session.scalars(
        select(Holiday).where(Holiday.holiday_date.between(start, end)))}


def month_dates(year, month):
    return [date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)]


def working_days(session, year, month):
    hol = holidays_in_month(session, year, month)
    return [d for d in month_dates(year, month) if d.weekday() not in WEEKLY_OFF_WEEKDAYS and d not in hol]


def is_period_locked(session, d: date) -> bool:
    run = session.scalar(select(PayrollRun).where(PayrollRun.year == d.year, PayrollRun.month == d.month))
    return bool(run and run.status == "Locked")


def _late_limit(d: date) -> datetime:
    return datetime.combine(d, OFFICE_START) + timedelta(minutes=LATE_GRACE_MINUTES)


def _finalise(rec: Attendance, wfh: bool):
    if rec.check_in and rec.check_out:
        rec.work_hours = round((rec.check_out - rec.check_in).total_seconds() / 3600, 2)
        rec.is_early_departure = rec.check_out.time() < EARLY_LEAVE_BEFORE
        if rec.work_hours < HALF_DAY_THRESHOLD_HOURS:
            rec.status = "Half Day"
        else:
            rec.status = "Work From Home" if wfh else "Present"


def check_in(session, user, employee_id, wfh=False, now=None):
    now = now or datetime.now()
    if is_period_locked(session, now.date()):
        return None, "This payroll period is locked."
    rec = session.scalar(select(Attendance).where(Attendance.employee_id == employee_id,
                                                  Attendance.work_date == now.date()))
    if rec and rec.check_in:
        return None, "You have already checked in today."
    rec = Attendance(employee_id=employee_id, work_date=now.date(), check_in=now,
                     status="Work From Home" if wfh else "Present",
                     is_late=now > _late_limit(now.date()),
                     remarks="WFH" if wfh else "")
    session.add(rec)
    session.flush()
    log_action(session, user, "CHECK_IN", "attendance", rec.id)
    return rec, None


def check_out(session, user, employee_id, now=None):
    now = now or datetime.now()
    rec = session.scalar(select(Attendance).where(Attendance.employee_id == employee_id,
                                                  Attendance.work_date == now.date()))
    if not rec or not rec.check_in:
        return None, "You have not checked in today."
    if rec.check_out:
        return None, "You have already checked out today."
    if now <= rec.check_in:
        return None, "Check-out time must be after check-in."
    rec.check_out = now
    _finalise(rec, wfh=rec.remarks == "WFH")
    log_action(session, user, "CHECK_OUT", "attendance", rec.id)
    return rec, None


def request_correction(session, user, employee_id, work_date, cin: time, cout: time, wfh, reason):
    if work_date > date.today():
        return None, "Cannot correct a future date."
    if cout <= cin:
        return None, "Check-out must be after check-in."
    if not reason.strip():
        return None, "Reason is required."
    if is_period_locked(session, work_date):
        return None, "That payroll period is locked."
    c = AttendanceCorrection(employee_id=employee_id, work_date=work_date,
                             requested_check_in=datetime.combine(work_date, cin),
                             requested_check_out=datetime.combine(work_date, cout),
                             is_wfh=wfh, reason=reason.strip()[:300])
    session.add(c)
    session.flush()
    emp = session.get(Employee, employee_id)
    if emp.manager_id:
        notify_employee(session, emp.manager_id, f"{emp.full_name} requested an attendance correction.")
    log_action(session, user, "CORRECTION_REQUEST", "attendance_correction", c.id)
    return c, None


def decide_correction(session, user, corr_id, approve: bool, remarks=""):
    c = session.get(AttendanceCorrection, corr_id)
    if not c or c.status != "Pending":
        return "Request is not pending."
    if not can_approve_for(session, user, c.employee_id):
        return "You are not authorised to decide this request."
    if is_period_locked(session, c.work_date):
        return "That payroll period is locked."
    c.status = "Approved" if approve else "Rejected"
    c.approver_user_id, c.decision_remarks, c.decided_at = user.user_id, remarks[:300], datetime.now()
    if approve:
        rec = session.scalar(select(Attendance).where(Attendance.employee_id == c.employee_id,
                                                      Attendance.work_date == c.work_date))
        if not rec:
            rec = Attendance(employee_id=c.employee_id, work_date=c.work_date)
            session.add(rec)
        rec.check_in, rec.check_out = c.requested_check_in, c.requested_check_out
        rec.is_late = rec.check_in > _late_limit(c.work_date)
        rec.remarks = "WFH" if c.is_wfh else "Corrected"
        _finalise(rec, wfh=c.is_wfh)
    notify_employee(session, c.employee_id, f"Your attendance correction for {c.work_date} was {c.status.lower()}.")
    log_action(session, user, "CORRECTION_" + c.status.upper(), "attendance_correction", c.id)
    return None


def daily_status(session, employee_id, year, month, today=None):
    """Per-day status list for the monthly view."""
    today = today or date.today()
    hol = holidays_in_month(session, year, month)
    att = {a.work_date: a for a in session.scalars(select(Attendance).where(
        Attendance.employee_id == employee_id,
        Attendance.work_date >= date(year, month, 1),
        Attendance.work_date <= date(year, month, calendar.monthrange(year, month)[1])))}
    leaves = {}
    for lr in session.scalars(select(LeaveRequest).where(
            LeaveRequest.employee_id == employee_id, LeaveRequest.status == "Approved")):
        d = lr.start_date
        while d <= lr.end_date:
            leaves[d] = lr.leave_type.code
            d += timedelta(days=1)
    rows = []
    for d in month_dates(year, month):
        a = att.get(d)
        if a:
            status = a.status
        elif d in hol:
            status = "Holiday"
        elif d.weekday() in WEEKLY_OFF_WEEKDAYS:
            status = "Weekend"
        elif d in leaves:
            status = f"On Leave ({leaves[d]})"
        elif d > today:
            status = "-"
        elif d == today:
            status = "Not marked yet"
        else:
            status = "Absent"
        rows.append({"Date": d, "Day": d.strftime("%a"), "Check-in": a.check_in.strftime("%H:%M") if a and a.check_in else "",
                     "Check-out": a.check_out.strftime("%H:%M") if a and a.check_out else "",
                     "Hours": a.work_hours if a else 0.0, "Status": status,
                     "Late": "Yes" if a and a.is_late else "", "Early exit": "Yes" if a and a.is_early_departure else ""})
    return rows


def month_summary(rows):
    s = lambda f: sum(1 for r in rows if f(r["Status"]))
    return {"Present": s(lambda x: x == "Present"), "WFH": s(lambda x: x == "Work From Home"),
            "Half day": s(lambda x: x == "Half Day"), "Absent": s(lambda x: x == "Absent"),
            "On leave": s(lambda x: x.startswith("On Leave")),
            "Late": sum(1 for r in rows if r["Late"]), "Hours": round(sum(r["Hours"] for r in rows), 1)}
