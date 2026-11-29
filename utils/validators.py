import re
from datetime import date

from utils.config import ALLOWED_UPLOAD_EXT, MAX_UPLOAD_BYTES

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^[+]?[0-9\- ]{7,15}$")
PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")

_MAGIC = {
    ".pdf": [b"%PDF"], ".png": [b"\x89PNG"], ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"], ".docx": [b"PK\x03\x04"],
}


def clean_text(value, max_len=200) -> str:
    return (value or "").strip()[:max_len]


def validate_employee_data(d: dict) -> list:
    errs = []
    if not clean_text(d.get("first_name")):
        errs.append("First name is required.")
    if not EMAIL_RE.match(d.get("email", "") or ""):
        errs.append("A valid email is required.")
    if d.get("phone") and not PHONE_RE.match(d["phone"]):
        errs.append("Phone number format is invalid.")
    if d.get("pan") and not PAN_RE.match(d["pan"].upper()):
        errs.append("PAN must look like ABCDE1234F.")
    if d.get("aadhaar_last4") and not re.fullmatch(r"\d{4}", d["aadhaar_last4"]):
        errs.append("Enter exactly the last 4 digits of Aadhaar.")
    if d.get("ifsc") and not IFSC_RE.match(d["ifsc"].upper()):
        errs.append("IFSC format is invalid.")
    if d.get("bank_account") and not re.fullmatch(r"\d{6,20}", d["bank_account"]):
        errs.append("Bank account number must be 6-20 digits.")
    if not d.get("joining_date"):
        errs.append("Joining date is required.")
    elif d["joining_date"] > date.today().replace(year=date.today().year + 1):
        errs.append("Joining date is too far in the future.")
    if d.get("dob") and d["dob"] >= date.today():
        errs.append("Date of birth must be in the past.")
    return errs


def validate_upload(filename: str, data: bytes):
    """Returns (ext, error). Checks extension whitelist, size and magic bytes."""
    name = (filename or "").lower()
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if ext not in ALLOWED_UPLOAD_EXT:
        return ext, f"File type not allowed. Allowed: {', '.join(sorted(ALLOWED_UPLOAD_EXT))}"
    if len(data) == 0:
        return ext, "File is empty."
    if len(data) > MAX_UPLOAD_BYTES:
        return ext, "File exceeds the 5 MB limit."
    if not any(data.startswith(m) for m in _MAGIC[ext]):
        return ext, "File content does not match its extension."
    return ext, None
