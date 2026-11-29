from sqlalchemy import select

from database.models import AuditLog, Notification, User


def log_action(session, user, action, entity="", entity_id=None, details=""):
    session.add(AuditLog(
        user_id=getattr(user, "user_id", None),
        username=getattr(user, "username", "system"),
        action=action, entity=entity,
        entity_id=None if entity_id is None else str(entity_id),
        details=(details or "")[:1000],
    ))


def notify_user(session, user_id, message):
    if user_id:
        session.add(Notification(user_id=user_id, message=message[:300]))


def notify_employee(session, employee_id, message):
    uid = session.scalar(select(User.id).where(User.employee_id == employee_id))
    notify_user(session, uid, message)
