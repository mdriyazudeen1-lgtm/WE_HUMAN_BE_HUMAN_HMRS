"""Central configuration. Secrets come only from environment variables / .env."""
import os
from datetime import time
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

APP_NAME = "WE HUMAN BE HUMAN"
APP_TAGLINE = "AI-powered HRMS & Payroll"

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'hrms.db').as_posix()}")
STORAGE_DIR = Path(os.getenv("STORAGE_DIR", str(BASE_DIR / "storage"))).resolve()
SESSION_TIMEOUT_MINUTES = int(os.getenv("SESSION_TIMEOUT_MINUTES", "30"))

# Work-time rules (configurable)
OFFICE_START = time(9, 30)
LATE_GRACE_MINUTES = 15
EARLY_LEAVE_BEFORE = time(17, 30)
HALF_DAY_THRESHOLD_HOURS = 4.0
WEEKLY_OFF_WEEKDAYS = {5, 6}  # Saturday, Sunday (Mon=0)

# Uploads
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_UPLOAD_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".docx"}
RECEIPT_REQUIRED_ABOVE = 500.0

# Login protection
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15


def get_openai_settings() -> dict:
    """Read at call time so .env changes (after restart) / env changes are honoured."""
    return {
        "api_key": os.getenv("OPENAI_API_KEY", "").strip(),
        "model": os.getenv("OPENAI_MODEL", "gpt-5.5").strip() or "gpt-5.5",
    }
