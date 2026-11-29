"""Controlled data-access layer for the AI assistant.

Flow: identify user/role -> authorise -> retrieve ONLY permitted aggregates/records -> strip sensitive
fields -> hand a small JSON context to the model. The model never gets a DB handle or tools, so it cannot
approve, reject, change or delete anything. PAN, Aadhaar, bank details, passwords and documents are never
included in any context for any role.
"""
import json
import re
from datetime import date

from sqlalchemy import func, select

from database.models import (Attendance, Candidate, Department, Employee, JobOpening, LeaveBalance,
                             LeaveRequest, PayrollItem, PayrollRun, Reimbursement)
from services.attendance_service import daily_status, month_summary
from utils.permissions import ADMIN_ROLES, EMPLOYEE, MANAGER, SUPER_ADMIN, visible_employee_ids

POLICIES = """SAMPLE COMPANY POLICIES (replace with real policy text in services/ai_context_service.py):
- Working hours: 9:30 to 18:00 Mon-Fri (grace 15 min). Check-in after 9:45 is marked late. Less than 4 hours = half day.
- Work from home: select the WFH option when checking in. Manager visibility applies.
- Attendance corrections: raise a request within the month; manager/HR approves. Locked payroll months cannot be edited.
- Leave: Casual 12, Sick 12, Earned 15 days per year. Loss of Pay is unpaid. Weekends/holidays are not counted.
  Leave needs manager approval; approved leave auto-deducts the balance.
- Payslips: Payslips menu -> choose month -> Download PDF. Available after payroll is approved and locked.
- Payroll: Gross = Basic + HRA + Allowances + Bonus + Incentive. Loss of Pay = Gross fixed pay x LOP days / working days.
  Deductions: PF, ESI (if eligible), Professional Tax, TDS, LOP. Reimbursements are added to net pay.
- Reimbursements: submit with receipt (required above INR 500) -> manager approval -> HR verification -> paid with payroll."""

ACTION_RE = re.compile(r"\b(approve|reject|decline|delete|remove|terminate|transfer|pay out|release payment|"
                       r"change|update|modify|edit|increase|raise|reduce|set)\b.*\b(salary|payroll|leave|bank|employee|record|"
                       r"payment|pay|ctc|designation)\b", re.I)
SENSITIVE_RE = re.compile(r"\b(pan|aadhaar|aadhar|bank account|account number|ifsc|password|otp|passport)\b", re.I)

INTENTS = {
    "payroll": ["payroll", "salary", "payslip", "ctc", "gross", "net pay", "deduction", "pf", "esi", "tds", "lop",
                "loss of pay", "earning", "professional tax"],
    "leave": ["leave", "vacation", "holiday", "balance", "pto"],
    "attendance": ["attendance", "check-in", "check in", "late", "present", "absent", "wfh", "work from home", "hours"],
    "reimbursement": ["reimburse", "expense", "claim", "receipt"],
    "recruitment": ["recruit", "hiring", "candidate", "opening", "interview", "onboarding"],
    "team": ["team", "department", "headcount", "employees", "pending", "approval", "report", "summary", "overview"],
}


def classify_intent(q: str) -> str:
    ql = q.lower()
    scores = {k: sum(1 for w in ws if w in ql) for k, ws in INTENTS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "general"


def _names_mentioned(session, text: str):
    low = text.lower()
    hits = []
    for e in session.scalars(select(Employee)):
        full = e.full_name.lower()
        if e.emp_code.lower() in low or full in low or (e.last_name and f"{e.first_name} {e.last_name}".lower() in low):
            hits.append(e)
        elif re.search(rf"\b{re.escape(e.first_name.lower())}\b", low) and len(e.first_name) >= 4:
            hits.append(e)
    return hits


def guard(session, user, question: str):
    """Return a refusal string if the question must NOT be sent to the model, else None."""
    if SENSITIVE_RE.search(question):
        return ("For security, the AI assistant never handles PAN, Aadhaar, bank details, passwords or documents. "
                "Authorised HR staff can view these in the Employees module.")
    if ACTION_RE.search(question):
        return ("I can explain and summarise, but I can't approve, reject, change or delete anything. "
                "Please use the relevant module (e.g. Leave, Payroll or Employees) where the action needs your "
                "permission and an explicit confirmation.")
    if user.role in ADMIN_ROLES:
        return None
    allowed = set(visible_employee_ids(session, user) or [])
    for e in _names_mentioned(session, question):
        if e.id == user.employee_id:
            continue
        if user.role == MANAGER and e.id in allowed and not re.search(r"salary|pay|ctc|deduct", question, re.I):
            continue
        return ("I can only discuss your own records" + (" and your team's attendance and leave" if user.role == MANAGER else "")
                + ". I can't share another person's salary or personal details.")
    if user.role == MANAGER and re.search(r"(team|their|his|her|everyone|all).*(salary|pay|ctc)", question, re.I):
        return "Team salary details are restricted to HR and payroll administrators."
    return None


def _profile(e: Employee) -> dict:
    return {"name": e.full_name, "employee_id": e.emp_code, "department": e.department.name if e.department else None,
            "designation": e.designation.title if e.designation else None,
            "reporting_manager": e.manager.full_name if e.manager else None,
            "joining_date": str(e.joining_date), "status": e.status}


def _leave_section(session, emp_ids, year):
    bal = session.scalars(select(LeaveBalance).where(LeaveBalance.employee_id.in_(emp_ids), LeaveBalance.year == year)).all()
    out = {"balances": [{"employee": b_emp(session, b.employee_id), "type": b.leave_type.name, "available": b.available,
                         "used": b.used} for b in bal][:60]}
    pend = session.scalars(select(LeaveRequest).where(LeaveRequest.employee_id.in_(emp_ids), LeaveRequest.status == "Pending")).all()
    out["pending_requests"] = [{"employee": b_emp(session, r.employee_id), "type": r.leave_type.name, "from": str(r.start_date),
                                "to": str(r.end_date), "days": r.days} for r in pend][:30]
    recent = session.scalars(select(LeaveRequest).where(LeaveRequest.employee_id.in_(emp_ids))
                             .order_by(LeaveRequest.created_at.desc()).limit(8)).all()
    out["recent_requests"] = [{"employee": b_emp(session, r.employee_id), "type": r.leave_type.name, "from": str(r.start_date),
                               "days": r.days, "status": r.status} for r in recent]
    return out


def b_emp(session, emp_id):
    e = session.get(Employee, emp_id)
    return e.full_name if e else "?"


def _attendance_section(session, emp_ids, today):
    out = []
    for eid in emp_ids[:40]:
        rows = daily_status(session, eid, today.year, today.month, today)
        out.append({"employee": b_emp(session, eid), "month_summary": month_summary(rows)})
    return {"current_month": today.strftime("%B %Y"), "per_employee": out}


def _own_payslip(session, emp_id):
    it = session.scalars(select(PayrollItem).join(PayrollRun).where(
        PayrollItem.employee_id == emp_id, PayrollRun.status == "Locked").order_by(PayrollRun.year.desc(), PayrollRun.month.desc())).first()
    if not it:
        return {"note": "No published payslip yet."}
    run = session.get(PayrollRun, it.run_id)
    d = {k: getattr(it, k) for k in ("working_days", "paid_days", "lop_days", "basic", "hra", "allowances", "bonus", "incentive",
                                     "gross", "pf", "esi", "professional_tax", "tds", "lop_amount", "other_deductions",
                                     "total_deductions", "reimbursements", "net_pay")}
    d["period"] = f"{run.month:02d}/{run.year}"
    return d


def _payroll_org_section(session, with_people: list):
    run = session.scalars(select(PayrollRun).order_by(PayrollRun.year.desc(), PayrollRun.month.desc())).first()
    if not run:
        return {"note": "No payroll run exists yet."}
    items = session.scalars(select(PayrollItem).where(PayrollItem.run_id == run.id)).all()
    by_dept = {}
    for it in items:
        dn = it.employee.department.name if it.employee.department else "-"
        by_dept.setdefault(dn, {"employees": 0, "net_pay": 0.0})
        by_dept[dn]["employees"] += 1
        by_dept[dn]["net_pay"] = round(by_dept[dn]["net_pay"] + it.net_pay, 2)
    out = {"period": f"{run.month:02d}/{run.year}", "status": run.status, "employees": len(items),
           "total_gross": round(sum(i.gross for i in items), 2), "total_deductions": round(sum(i.total_deductions for i in items), 2),
           "total_net": round(sum(i.net_pay for i in items), 2), "total_lop_days": sum(i.lop_days for i in items),
           "by_department": by_dept,
           "items_with_warnings": [{"employee": i.employee.full_name, "warning": i.warnings} for i in items if i.warnings][:15]}
    if with_people:
        out["requested_employees"] = [{"employee": it.employee.full_name, "net_pay": it.net_pay, "gross": it.gross, "lop_days": it.lop_days,
                                       "pf": it.pf, "esi": it.esi, "professional_tax": it.professional_tax, "tds": it.tds}
                                      for it in items if it.employee_id in {p.id for p in with_people}]
    return out


def _org_section(session):
    rows = session.execute(select(Department.name, func.count(Employee.id)).join(Employee, Employee.department_id == Department.id, isouter=True)
                           .where(Employee.status == "Active").group_by(Department.name)).all()
    total = session.scalar(select(func.count(Employee.id)).where(Employee.status == "Active"))
    pend_leave = session.scalar(select(func.count(LeaveRequest.id)).where(LeaveRequest.status == "Pending"))
    pend_reimb = session.scalar(select(func.count(Reimbursement.id)).where(Reimbursement.status.in_(["Submitted", "Manager Approved"])))
    return {"active_employees": total, "by_department": {n: c for n, c in rows}, "pending_leave_requests": pend_leave,
            "reimbursements_awaiting_approval_or_verification": pend_reimb}


def _recruitment_section(session):
    jobs = session.scalars(select(JobOpening)).all()
    return [{"title": j.title, "department": j.department.name if j.department else None, "status": j.status, "positions": j.positions,
             "candidates_by_stage": {st: n for st, n in session.execute(
                 select(Candidate.stage, func.count(Candidate.id)).where(Candidate.job_id == j.id).group_by(Candidate.stage)).all()}}
            for j in jobs]


def _reimb_section(session, emp_ids):
    q = select(Reimbursement).order_by(Reimbursement.created_at.desc()).limit(15)
    if emp_ids is not None:
        q = q.where(Reimbursement.employee_id.in_(emp_ids))
    return [{"employee": b_emp(session, r.employee_id), "category": r.category, "amount": r.amount, "status": r.status}
            for r in session.scalars(q)]


def build_context(session, user, question: str, today: date = None):
    """Returns (context_json_str, intent, sections_included)."""
    today = today or date.today()
    intent = classify_intent(question)
    me = session.get(Employee, user.employee_id) if user.employee_id else None
    ctx = {"today": str(today), "user": {"role": user.role, "name": user.display_name}, "policies": POLICIES}
    sections = ["policies"]
    scope = visible_employee_ids(session, user)  # None = all (HR/Super Admin)

    if me:
        ctx["my_profile"] = _profile(me)
        sections.append("my_profile")

    if user.role == EMPLOYEE:
        mine = [user.employee_id] if user.employee_id else []
        if intent == "leave" and mine:
            ctx["my_leave"] = _leave_section(session, mine, today.year); sections.append("my_leave")
        if intent == "attendance" and mine:
            ctx["my_attendance"] = _attendance_section(session, mine, today); sections.append("my_attendance")
        if intent == "payroll" and mine:
            ctx["my_latest_payslip"] = _own_payslip(session, mine[0]); sections.append("my_latest_payslip")
        if intent == "reimbursement" and mine:
            ctx["my_reimbursements"] = _reimb_section(session, mine); sections.append("my_reimbursements")
    elif user.role == MANAGER:
        team = scope or []
        if intent == "leave":
            ctx["team_leave"] = _leave_section(session, team, today.year); sections.append("team_leave")
        if intent == "attendance":
            ctx["team_attendance"] = _attendance_section(session, team, today); sections.append("team_attendance")
        if intent == "payroll" and user.employee_id:
            ctx["my_latest_payslip"] = _own_payslip(session, user.employee_id); sections.append("my_latest_payslip")
        if intent in ("reimbursement", "team"):
            ctx["team_reimbursements"] = _reimb_section(session, team); sections.append("team_reimbursements")
        if intent == "team":
            ctx["team_members"] = [_profile(e) for e in session.scalars(select(Employee).where(Employee.id.in_(team)))]
            sections.append("team_members")
    else:  # HR Admin / Super Admin
        mentioned = _names_mentioned(session, question)
        all_active = list(session.scalars(select(Employee.id).where(Employee.status == "Active")))
        ctx["organisation"] = _org_section(session); sections.append("organisation")
        if intent == "leave":
            ctx["leave"] = _leave_section(session, all_active, today.year); sections.append("leave")
        if intent == "attendance":
            ids = [e.id for e in mentioned] or all_active
            ctx["attendance"] = _attendance_section(session, ids, today); sections.append("attendance")
        if intent == "payroll":
            ctx["payroll"] = _payroll_org_section(session, mentioned); sections.append("payroll")
        if intent == "reimbursement":
            ctx["reimbursements"] = _reimb_section(session, None); sections.append("reimbursements")
        if intent == "recruitment" or user.role == SUPER_ADMIN and intent == "team":
            ctx["recruitment"] = _recruitment_section(session); sections.append("recruitment")
        if mentioned and intent in ("team", "general"):
            ctx["employee_profiles"] = [_profile(e) for e in mentioned[:5]]; sections.append("employee_profiles")
    return json.dumps(ctx, default=str), intent, sections


SYSTEM_INSTRUCTIONS = """You are the AI HR Assistant inside WE HUMAN BE HUMAN's HRMS.
Rules you must always follow:
1. Answer ONLY from the CONTEXT block provided with the user's message. If the context lacks the answer, say so plainly and point to the relevant HRMS menu. Never guess figures.
2. Never reveal or ask for PAN, Aadhaar, bank details, passwords or documents. Never discuss another person's salary or private data beyond what the CONTEXT contains.
3. You cannot take actions. You must not claim to approve, reject, change, delete or pay anything; explain the correct HRMS screen instead.
4. Policies in CONTEXT are sample text; tell users to confirm with HR for binding decisions. Do not give legal or tax advice, and do not claim statutory compliance.
5. Be concise and professional. Use short paragraphs or bullet points, show calculations step by step when explaining payroll, and format money as INR."""


def render_user_message(question: str, context_json: str) -> str:
    return f"CONTEXT (authorised data only, JSON):\n{context_json}\n\nQUESTION:\n{question.strip()[:1500]}"
