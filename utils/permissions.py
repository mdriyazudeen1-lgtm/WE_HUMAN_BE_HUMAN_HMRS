from sqlalchemy import select

from database.models import Employee

SUPER_ADMIN = "Super Admin"
HR_ADMIN = "HR Admin"
MANAGER = "Reporting Manager"
EMPLOYEE = "Employee"
ROLES = [SUPER_ADMIN, HR_ADMIN, MANAGER, EMPLOYEE]

ADMIN_ROLES = (SUPER_ADMIN, HR_ADMIN)
PAYROLL_APPROVER_ROLES = (SUPER_ADMIN,)

MENU = {
    SUPER_ADMIN: ["Dashboard", "Employees", "Attendance", "Leave", "Payroll", "Payslips",
                  "Reimbursements", "Recruitment", "Reports", "AI HR Assistant", "My Profile", "Administration"],
    HR_ADMIN: ["Dashboard", "Employees", "Attendance", "Leave", "Payroll", "Payslips",
               "Reimbursements", "Recruitment", "Reports", "AI HR Assistant", "My Profile"],
    MANAGER: ["Dashboard", "My Team", "Attendance", "Leave", "Payslips", "Reimbursements",
              "Reports", "AI HR Assistant", "My Profile"],
    EMPLOYEE: ["Dashboard", "Attendance", "Leave", "Payslips", "Reimbursements",
               "AI HR Assistant", "My Profile"],
}


def is_admin(user) -> bool:
    return user.role in ADMIN_ROLES


def visible_employee_ids(session, user):
    """None => unrestricted (HR/Super Admin). Otherwise list of employee ids the user may see."""
    if user.role in ADMIN_ROLES:
        return None
    ids = []
    if user.employee_id:
        ids.append(user.employee_id)
    if user.role == MANAGER and user.employee_id:
        ids += list(session.scalars(select(Employee.id).where(Employee.manager_id == user.employee_id)))
    return ids


def can_view_employee(session, user, employee_id: int) -> bool:
    ids = visible_employee_ids(session, user)
    return ids is None or employee_id in ids


def can_approve_for(session, user, employee_id: int) -> bool:
    """Approver may not approve own requests; managers only for direct reports."""
    if user.employee_id and employee_id == user.employee_id:
        return False
    if user.role in ADMIN_ROLES:
        return True
    if user.role == MANAGER and user.employee_id:
        emp = session.get(Employee, employee_id)
        return bool(emp and emp.manager_id == user.employee_id)
    return False
