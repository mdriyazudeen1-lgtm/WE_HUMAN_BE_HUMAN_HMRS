"""Synthetic demo data. All people, PAN/bank numbers etc. are FAKE."""
import calendar
import random
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from authentication.auth import CurrentUser, hash_password
from database.models import (Attendance, AttendanceCorrection, Candidate, Department, Designation, Employee,
                             Holiday, JobOpening, LeaveBalance, LeaveRequest, LeaveType, OnboardingTask,
                             Reimbursement, Role, SalaryStructure, StatutoryRule, User)
from database.session import get_session, init_db
from services import payroll_service as ps
from services.attendance_service import is_period_locked, working_days
from services.employee_service import ONBOARDING_TASKS
from utils.permissions import EMPLOYEE, HR_ADMIN, MANAGER, ROLES, SUPER_ADMIN

DEMO_ACCOUNTS = {  # username: (password, role)  -- CHANGE/DISABLE BEFORE ANY REAL USE
    "superadmin": ("Super@123", SUPER_ADMIN),
    "hradmin": ("HRadmin@123", HR_ADMIN),
    "manager": ("Manager@123", MANAGER),
    "employee": ("Employee@123", EMPLOYEE),
}

DEPTS = ["Executive", "Human Resources", "Engineering", "Finance", "Sales", "Operations", "Marketing"]
DESIGS = ["Chief Executive Officer", "HR Manager", "Engineering Manager", "Software Engineer", "Senior Software Engineer",
          "QA Engineer", "Accountant", "Sales Executive", "Operations Executive", "Marketing Executive", "HR Executive"]

# (first, last, dept, designation, manager_code, monthly_gross, join_offset_days_ago or None for old, status)
PEOPLE = [
    ("Ananya", "Rao", "Executive", "Chief Executive Officer", None, 250000, 1800, "Active"),            # 1 superadmin
    ("Meera", "Iyer", "Human Resources", "HR Manager", "WHBH0001", 120000, 1500, "Active"),            # 2 hradmin
    ("Karthik", "Subramanian", "Engineering", "Engineering Manager", "WHBH0001", 160000, 1400, "Active"),  # 3 manager
    ("Divya", "Nair", "Finance", "Accountant", "WHBH0001", 70000, 1200, "Active"),
    ("Rohan", "Mehta", "Sales", "Sales Executive", "WHBH0001", 55000, 900, "Active"),
    ("Sneha", "Pillai", "Operations", "Operations Executive", "WHBH0001", 48000, 800, "Active"),
    ("Arjun", "Krishnan", "Marketing", "Marketing Executive", "WHBH0001", 52000, 700, "Active"),
    ("Lakshmi", "Venkat", "Human Resources", "HR Executive", "WHBH0002", 42000, 600, "Active"),
    ("Vikram", "Shah", "Engineering", "Senior Software Engineer", "WHBH0003", 110000, 1100, "Active"),
    ("Priya", "Raman", "Engineering", "Software Engineer", "WHBH0003", 78000, 500, "Active"),        # 10 employee demo
    ("Aditya", "Verma", "Engineering", "Software Engineer", "WHBH0003", 72000, 400, "Active"),
    ("Kavya", "Reddy", "Engineering", "QA Engineer", "WHBH0003", 60000, 350, "Active"),
    ("Suresh", "Babu", "Engineering", "Software Engineer", "WHBH0003", 18000, 300, "Active"),         # low pay: ESI-eligible
    ("Nisha", "Gupta", "Engineering", "Software Engineer", "WHBH0003", 85000, 20, "Active"),          # new joiner
    ("Rahul", "Das", "Sales", "Sales Executive", "WHBH0005", 45000, 250, "Active"),
    ("Pooja", "Menon", "Sales", "Sales Executive", "WHBH0005", 46000, 200, "Active"),
    ("Imran", "Khan", "Operations", "Operations Executive", "WHBH0006", 40000, 150, "Active"),
    ("Tanvi", "Joshi", "Finance", "Accountant", "WHBH0004", 58000, 120, "Active"),
    ("Manoj", "Kumar", "Marketing", "Marketing Executive", "WHBH0007", 47000, 10, "Active"),         # new joiner
    ("Farah", "Ali", "Operations", "Operations Executive", "WHBH0006", 41000, 900, "Exited"),
]
USERS_FOR = {"WHBH0001": "superadmin", "WHBH0002": "hradmin", "WHBH0003": "manager", "WHBH0010": "employee"}


def _rule(s, key, value, desc):
    s.add(StatutoryRule(key=key, value=value, effective_from=date(2020, 1, 1), description=desc))


def seed_if_empty():
    init_db()
    with get_session() as s:
        if s.scalar(select(Role.id)):
            return False
        _seed(s)
    return True


def _seed(s):
    rnd = random.Random(2026)
    today = date.today()
    for r in ROLES:
        s.add(Role(name=r))
    s.add_all([Department(name=d) for d in DEPTS])
    s.add_all([Designation(title=d) for d in DESIGS])
    s.flush()
    dep = {d.name: d.id for d in s.scalars(select(Department))}
    des = {d.title: d.id for d in s.scalars(select(Designation))}

    # Leave types
    for name, code, quota, paid, track in [("Casual Leave", "CL", 12, True, True), ("Sick Leave", "SL", 12, True, True),
                                           ("Earned Leave", "EL", 15, True, True), ("Loss of Pay", "LOP", 0, False, False)]:
        s.add(LeaveType(name=name, code=code, annual_quota=quota, is_paid=paid, tracks_balance=track))

    # Illustrative statutory parameters (effective-dated). VERIFY before production use.
    _rule(s, "pf_employee_rate", 0.12, "Employee PF rate (illustrative default - verify)")
    _rule(s, "pf_wage_ceiling", 15000, "Monthly PF wage ceiling (illustrative default - verify)")
    _rule(s, "esi_employee_rate", 0.0075, "Employee ESI rate (illustrative default - verify)")
    _rule(s, "esi_wage_ceiling", 21000, "Monthly ESI gross ceiling (illustrative default - verify)")
    _rule(s, "pt_monthly_threshold", 21000, "Professional tax applies from this monthly gross (state-specific - verify)")
    _rule(s, "pt_monthly_amount", 208, "Professional tax per month (state-specific - verify)")

    for y in (today.year, today.year - 1):
        for m, d, n in [(1, 1, "New Year's Day"), (1, 26, "Republic Day"), (5, 1, "Labour Day"), (8, 15, "Independence Day"),
                        (10, 2, "Gandhi Jayanti"), (12, 25, "Christmas")]:
            s.add(Holiday(holiday_date=date(y, m, d), name=n + " (sample)"))
    s.flush()

    # Employees
    for i, (fn, ln, dp, ds, _mgr, gross, ago, status) in enumerate(PEOPLE, start=1):
        code = f"WHBH{i:04d}"
        s.add(Employee(emp_code=code, first_name=fn, last_name=ln, email=f"{fn.lower()}.{ln.lower()}@whbh-demo.example",
                       phone=f"+91 90000 {10000 + i * 37:05d}", gender=rnd.choice(["Female", "Male"]),
                       dob=date(1988 + i % 10, 1 + i % 12, 5 + i % 20), address="Synthetic address, Chennai",
                       pan=f"DEMOP{1000 + i}{chr(65 + i % 26)}", aadhaar_last4=f"{1000 + i * 11}"[-4:],
                       bank_name="Demo Bank", bank_account=f"9000000{100000 + i * 17}", ifsc="DEMO0001234",
                       department_id=dep[dp], designation_id=des[ds], joining_date=today - timedelta(days=ago),
                       status=status, work_location="Chennai", employment_type="Full-time"))
    s.flush()
    emps = {e.emp_code: e for e in s.scalars(select(Employee))}
    for i, p in enumerate(PEOPLE, start=1):
        if p[4]:
            emps[f"WHBH{i:04d}"].manager_id = emps[p[4]].id
    s.flush()

    # Users
    role_id = {r.name: r.id for r in s.scalars(select(Role))}
    for code, uname in USERS_FOR.items():
        pwd, role = DEMO_ACCOUNTS[uname]
        s.add(User(username=uname, password_hash=hash_password(pwd), role_id=role_id[role], employee_id=emps[code].id))

    # Balances, salary structures
    ltypes = list(s.scalars(select(LeaveType)))
    for i, p in enumerate(PEOPLE, start=1):
        e = emps[f"WHBH{i:04d}"]
        for lt in ltypes:
            if lt.tracks_balance:
                s.add(LeaveBalance(employee_id=e.id, leave_type_id=lt.id, year=today.year, allotted=lt.annual_quota, used=0))
        gross = p[5]
        basic = round(gross * 0.45, -1)
        hra = round(basic * 0.4, -1)
        special = round(gross * 0.15, -1)
        other = gross - basic - hra - special
        s.add(SalaryStructure(employee_id=e.id, effective_from=min(e.joining_date, date(2024, 1, 1)) if e.joining_date < date(2024, 1, 1) else e.joining_date,
                              basic=basic, hra=hra, special_allowance=special, other_allowance=max(other, 0),
                              monthly_tds=round(max(gross - 100000, 0) * 0.06, -1)))
    s.flush()

    # Attendance for previous month and current month up to yesterday (today left open for check-in demo)
    first_prev = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    prev_y, prev_m = first_prev.year, first_prev.month
    all_days = working_days(s, prev_y, prev_m) + working_days(s, today.year, today.month)
    all_days = sorted(set(all_days))
    lop_victims = {"WHBH0007": 2, "WHBH0016": 1}  # unauthorised absences in the previous month
    leave_plan = {"WHBH0010": (3, "CL"), "WHBH0011": (2, "SL"), "WHBH0009": (1, "CL"), "WHBH0015": (2, "CL")}
    leave_days = {}
    prev_work = working_days(s, prev_y, prev_m)
    for code, (n, lcode) in leave_plan.items():
        start_idx = rnd.randint(3, len(prev_work) - n - 2)
        ds = prev_work[start_idx:start_idx + n]
        lt = next(l for l in ltypes if l.code == lcode)
        e = emps[code]
        s.add(LeaveRequest(employee_id=e.id, leave_type_id=lt.id, start_date=ds[0], end_date=ds[-1], days=float(n),
                           reason="Personal (demo)", status="Approved", approver_user_id=None, decided_at=datetime.now()))
        bal = s.scalar(select(LeaveBalance).where(LeaveBalance.employee_id == e.id, LeaveBalance.leave_type_id == lt.id,
                                                  LeaveBalance.year == ds[0].year))
        if bal:
            bal.used += n
        leave_days[code] = set(ds)
    for code, n in lop_victims.items():
        pw = [d for d in prev_work if d not in leave_days.get(code, set())]
        leave_days.setdefault(code, set()).update(rnd.sample(pw[2:-2], n))

    for i, p in enumerate(PEOPLE, start=1):
        code = f"WHBH{i:04d}"
        e = emps[code]
        if p[7] == "Exited":
            continue
        for d in all_days:
            if d >= today or d < e.joining_date or d in leave_days.get(code, set()):
                continue
            roll = rnd.random()
            if roll < 0.02:
                continue  # random absence in current month only matters little
            wfh = roll > 0.90
            late = rnd.random() < 0.12
            cin = datetime.combine(d, time(9, 0)) + timedelta(minutes=rnd.randint(25, 75) if late else rnd.randint(0, 20))
            cout = datetime.combine(d, time(18, 0)) + timedelta(minutes=rnd.randint(-10, 50))
            hours = round((cout - cin).total_seconds() / 3600, 2)
            s.add(Attendance(employee_id=e.id, work_date=d, check_in=cin, check_out=cout, work_hours=hours,
                             status="Work From Home" if wfh else "Present", is_late=late, remarks="WFH" if wfh else ""))
    s.flush()

    # Pending leave requests (manager's team + HR + one for employee demo account)
    cl = next(l for l in ltypes if l.code == "CL")
    nxt = today + timedelta(days=7)
    while nxt.weekday() > 3:
        nxt += timedelta(days=1)
    for code in ("WHBH0012", "WHBH0009", "WHBH0008"):
        s.add(LeaveRequest(employee_id=emps[code].id, leave_type_id=cl.id, start_date=nxt, end_date=nxt + timedelta(days=1),
                           days=2.0, reason="Family function (demo)", status="Pending"))
    # Pending attendance correction
    d = max(x for x in all_days if x < today)
    s.add(AttendanceCorrection(employee_id=emps["WHBH0011"].id, work_date=d, requested_check_in=datetime.combine(d, time(9, 15)),
                               requested_check_out=datetime.combine(d, time(18, 15)), reason="Forgot to check in (demo)"))

    # Reimbursements in different states
    first_this = today.replace(day=1)
    rb = [("WHBH0010", "Travel", 1850.0, "Submitted"), ("WHBH0009", "Meals", 640.0, "Submitted"),
          ("WHBH0011", "Internet", 999.0, "Manager Approved"), ("WHBH0015", "Travel", 2400.0, "HR Verified"),
          ("WHBH0012", "Office Supplies", 450.0, "Rejected")]
    for code, cat, amt, st in rb:
        s.add(Reimbursement(employee_id=emps[code].id, category=cat, amount=amt, expense_date=max(first_this, today - timedelta(days=6)),
                            description=f"{cat} expense (demo)", status=st))
    s.add(Reimbursement(employee_id=emps["WHBH0010"].id, category="Internet", amount=1200.0, expense_date=first_prev + timedelta(days=9),
                        description="Broadband (demo)", status="HR Verified"))  # will be paid in the sample payroll

    # Recruitment + onboarding
    j1 = JobOpening(title="Senior Python Developer", department_id=dep["Engineering"], positions=2)
    j2 = JobOpening(title="Sales Executive", department_id=dep["Sales"], positions=1)
    j3 = JobOpening(title="Payroll Specialist", department_id=dep["Finance"], positions=1, status="On Hold")
    s.add_all([j1, j2, j3])
    s.flush()
    for jid, name, stage in [(j1.id, "Candidate A", "Interview"), (j1.id, "Candidate B", "Screening"),
                             (j1.id, "Candidate C", "Offer"), (j2.id, "Candidate D", "Applied"),
                             (j2.id, "Candidate E", "Applied"), (j3.id, "Candidate F", "Rejected")]:
        s.add(Candidate(job_id=jid, name=name, email=f"{name.lower().replace(' ', '.')}@candidate.example", stage=stage))
    for code in ("WHBH0014", "WHBH0019"):
        for k, t in enumerate(ONBOARDING_TASKS):
            s.add(OnboardingTask(employee_id=emps[code].id, task=t, is_done=k < 3))
    s.flush()

    # Sample payroll: previous month taken all the way to Locked, with PDF payslips
    su = s.scalar(select(User).where(User.username == "superadmin"))
    admin = CurrentUser(su.id, su.username, SUPER_ADMIN, su.employee_id, "Seed")
    run, _ = ps.create_or_refresh_preview(s, admin, prev_y, prev_m)
    errs, _w = ps.validate_run(s, admin, run.id)
    assert not errs, errs
    ps.hr_review(s, admin, run.id)
    assert ps.approve_run(s, admin, run.id, True) is None
    ps.generate_payslips(s, admin, run.id)
    assert ps.lock_run(s, admin, run.id, True) is None
