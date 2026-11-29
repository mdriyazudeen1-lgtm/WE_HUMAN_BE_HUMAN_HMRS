"""Secure storage for employee documents and reimbursement receipts."""
import uuid
from pathlib import Path

from database.models import Document, Reimbursement
from services.audit_service import log_action
from utils.config import STORAGE_DIR
from utils.permissions import ADMIN_ROLES, MANAGER, can_view_employee
from utils.validators import validate_upload

DOC_TYPES = ["Offer Letter", "ID Proof", "Address Proof", "Education Certificate",
             "Experience Letter", "Bank Proof", "Other"]


def _safe_path(rel: str) -> Path:
    p = (STORAGE_DIR / rel).resolve()
    if STORAGE_DIR not in p.parents:
        raise PermissionError("Invalid storage path")
    return p


def _store(subdir: str, ext: str, data: bytes) -> str:
    rel = f"{subdir}/{uuid.uuid4().hex}{ext}"
    path = _safe_path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return rel


def save_document(session, user, employee_id, doc_type, filename, data):
    ext, err = validate_upload(filename, data)
    if err:
        return None, err
    if user.role not in ADMIN_ROLES:
        return None, "Only HR can upload employee documents."
    rel = _store(f"documents/{employee_id}", ext, data)
    doc = Document(employee_id=employee_id, doc_type=doc_type, original_name=Path(filename).name[:150],
                   stored_path=rel, size_bytes=len(data), uploaded_by=user.user_id)
    session.add(doc)
    session.flush()
    log_action(session, user, "DOCUMENT_UPLOAD", "document", doc.id, f"employee={employee_id} type={doc_type}")
    return doc, None


def read_document(session, user, doc_id):
    """HR/Super Admin: any. Employee: own only. Managers: none (confidential)."""
    doc = session.get(Document, doc_id)
    if not doc:
        return None, None, "Document not found."
    allowed = user.role in ADMIN_ROLES or (user.employee_id == doc.employee_id)
    if not allowed:
        log_action(session, user, "DOCUMENT_ACCESS_DENIED", "document", doc_id)
        return None, None, "You are not authorised to access this document."
    log_action(session, user, "DOCUMENT_DOWNLOAD", "document", doc_id)
    return doc.original_name, _safe_path(doc.stored_path).read_bytes(), None


def save_receipt(employee_id, filename, data):
    ext, err = validate_upload(filename, data)
    if err:
        return None, err
    return _store(f"receipts/{employee_id}", ext, data), None


def read_receipt(session, user, reimb_id):
    r = session.get(Reimbursement, reimb_id)
    if not r or not r.receipt_path:
        return None, None, "No receipt on file."
    allowed = user.role in ADMIN_ROLES or user.employee_id == r.employee_id
    if not allowed and user.role == MANAGER:
        allowed = can_view_employee(session, user, r.employee_id)
    if not allowed:
        return None, None, "You are not authorised to view this receipt."
    return r.receipt_name or "receipt", _safe_path(r.receipt_path).read_bytes(), None
