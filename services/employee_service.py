import secrets
import string
from datetime import date

from sqlalchemy import select

from authentication.auth import hash_password
from database.models import (Department, Designation, Employee, LeaveBalance, LeaveType,
                             OnboardingTask, Role, SalaryStructure, User)
from services.audit_service import log_action
from utils.validators import clean_text, validate_employee_data

ONBOARDING_TASKS = ["Collect ID & address proof", "Collect bank details", "Issue laptop & access",
                    "Create email account", "Sign offer letter / policies", "Orientation session",
                    "Assign buddy / manager 1:1"]
FIELDS = ["first_name", "last_name", "email", "phone", "dob", "gender", "address", "emergency_contact",
          "pan", "aadhaar_last4", "bank_name", "bank_account", "ifsc", "department_id", "designation_id",
          "manager_id", "joining_date", "status", "employment_type", "work_location"]


def next_emp_code(session) -> str:
    codes = session.scalars(select(Employee.emp_code)).all()
    nums = [int(c[4:]) for c in codes if c.startswith("WHBH") and c[4:].isdigit()]
    return f"WHBH{(max(nums) if nums else 0) + 1:04d}"


def temp_password() -> str:
    alphabet = string.ascii_letters + string.digits
    core = "".join(secrets.choice(alphabet) for _ in range(9))
    return core + "#7a"


def _normalise(d: dict) -> dict:
    out = {}
    for k in FIELDS:
        v = d.get(k)
        if isinstance(v, str):
            v = clean_text(v, 300)
        out[k] = v
    for k in ("pan", "ifsc"):
        out[k] = (out.get(k) or "").upper()
    out["email"] = (out.get("email") or "").lower()
    return out


def create_employee(session, user, data: dict, create_login_role: str = None):
    d = _normalise(data)
    errs = validate_employee_data(d)
    if session.scalar(select(Employee.id).where(Employee.email == d["email"])):
        errs.append("An employee with this email already exists.")
    if errs:
        return None, errs, None
    emp = Employee(emp_code=next_emp_code(session), **{k: v for k, v in d.items() if v not in (None, "")
                                                     or k in ("joining_date",)})
    session.add(emp)
    session.flush()
    for t in ONBOARDING_TASKS:
        session.add(OnboardingTask(employee_id=emp.id, task=t))
    # leave balances for the joining year
    for lt in session.scalars(select(LeaveType).where(LeaveType.tracks_balance == True)):  # noqa: E712
        session.add(LeaveBalance(employee_id=emp.id, leave_type_id=lt.id, year=date.today().year,
                                 allotted=lt.annual_quota, used=0))
    pwd = None
    if create_login_role:
        role = session.scalar(select(Role).where(Role.name == create_login_role))
        base = (d["first_name"][0] + (d["last_name"] or d["first_name"])).lower().replace(" ", "")
        username, n = base, 1
        while session.scalar(select(User.id).where(User.username == username)):
            n += 1
            username = f"{base}{n}"
        pwd = temp_password()
        session.add(User(username=username, password_hash=hash_password(pwd), role_id=role.id, employee_id=emp.id))
        pwd = f"{username} / {pwd}"
    log_action(session, user, "EMPLOYEE_CREATE", "employee", emp.id, emp.emp_code)
    return emp, [], pwd


def update_employee(session, user, emp_id: int, data: dict):
    emp = session.get(Employee, emp_id)
    if not emp:
        return ["Employee not found."]
    d = _normalise({**{k: getattr(emp, k) for k in FIELDS}, **data})
    errs = validate_employee_data(d)
    other = session.scalar(select(Employee.id).where(Employee.email == d["email"], Employee.id != emp_id))
    if other:
        errs.append("Another employee already uses this email.")
    if d.get("manager_id") == emp_id:
        errs.append("An employee cannot be their own manager.")
    if errs:
        return errs
    nullable = {"dob", "department_id", "designation_id", "manager_id", "joining_date"}
    for k, v in d.items():
        setattr(emp, k, v if (k in nullable or v is not None) else "")
    log_action(session, user, "EMPLOYEE_UPDATE", "employee", emp.id, "fields: " + ",".join(sorted(data.keys())))
    return []


def deactivate_employee(session, user, emp_id: int, status="Exited"):
    emp = session.get(Employee, emp_id)
    emp.status = status
    for u in session.scalars(select(User).where(User.employee_id == emp_id)):
        u.is_active = False
    log_action(session, user, "EMPLOYEE_DEACTIVATE", "employee", emp_id, status)


def current_salary(session, employee_id: int, on: date):
    return session.scalars(
        select(SalaryStructure).where(SalaryStructure.employee_id == employee_id,
                                      SalaryStructure.effective_from <= on)
        .order_by(SalaryStructure.effective_from.desc())).first()


def add_salary_structure(session, user, employee_id: int, effective_from: date, **vals):
    if vals.get("basic", 0) <= 0:
        return "Basic salary must be greater than zero."
    if any(vals.get(k, 0) < 0 for k in ("hra", "special_allowance", "other_allowance", "monthly_tds")):
        return "Amounts cannot be negative."
    session.add(SalaryStructure(employee_id=employee_id, effective_from=effective_from, **vals))
    log_action(session, user, "SALARY_STRUCTURE_ADD", "employee", employee_id, f"effective={effective_from}")
    return None
