import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

import bcrypt
from sqlalchemy import select

from database.models import User
from database.session import get_session
from services.audit_service import log_action
from utils.config import LOCKOUT_MINUTES, MAX_FAILED_LOGINS


@dataclass
class CurrentUser:
    user_id: int
    username: str
    role: str
    employee_id: Optional[int]
    display_name: str


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False


def password_problems(pw: str) -> list:
    p = []
    if len(pw) < 8:
        p.append("at least 8 characters")
    if not re.search(r"[A-Z]", pw):
        p.append("an uppercase letter")
    if not re.search(r"[a-z]", pw):
        p.append("a lowercase letter")
    if not re.search(r"\d", pw):
        p.append("a digit")
    if not re.search(r"[^A-Za-z0-9]", pw):
        p.append("a special character")
    return p


_DUMMY_HASH = hash_password("dummy-password-for-timing")


def authenticate(username: str, password: str):
    """Returns (CurrentUser | None, message)."""
    username = (username or "").strip().lower()
    generic = "Invalid username or password."
    with get_session() as s:
        user = s.scalar(select(User).where(User.username == username))
        if not user:
            verify_password(password, _DUMMY_HASH)
            return None, generic
        if user.locked_until and user.locked_until > datetime.now():
            return None, "Account temporarily locked due to repeated failed logins. Try again later."
        if not user.is_active:
            return None, "This account is disabled. Contact HR."
        if not verify_password(password, user.password_hash):
            user.failed_attempts += 1
            if user.failed_attempts >= MAX_FAILED_LOGINS:
                user.locked_until = datetime.now() + timedelta(minutes=LOCKOUT_MINUTES)
                user.failed_attempts = 0
            log_action(s, None, "LOGIN_FAILED", "user", user.id, f"username={username}")
            return None, generic
        user.failed_attempts = 0
        user.locked_until = None
        user.last_login = datetime.now()
        name = user.employee.full_name if user.employee else user.username
        cu = CurrentUser(user.id, user.username, user.role.name, user.employee_id, name)
        log_action(s, cu, "LOGIN", "user", user.id)
        return cu, "OK"


def change_password(user_id: int, current: str, new: str):
    problems = password_problems(new)
    if problems:
        return False, "Password needs " + ", ".join(problems) + "."
    with get_session() as s:
        u = s.get(User, user_id)
        if not u or not verify_password(current, u.password_hash):
            return False, "Current password is incorrect."
        u.password_hash = hash_password(new)
        log_action(s, None, "PASSWORD_CHANGED", "user", user_id)
    return True, "Password updated."
