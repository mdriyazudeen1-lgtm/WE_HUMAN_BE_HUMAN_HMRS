import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="whbh_test_")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["STORAGE_DIR"] = f"{_tmp}/storage"
os.environ["OPENAI_API_KEY"] = ""  # tests never call the real API

import pytest  # noqa: E402

from database.seed import seed_if_empty  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _db():
    seed_if_empty()
    yield
    shutil.rmtree(_tmp, ignore_errors=True)


def make_user(username):
    from authentication.auth import CurrentUser
    from database.models import User
    from database.session import get_session
    from sqlalchemy import select
    with get_session() as s:
        u = s.scalar(select(User).where(User.username == username))
        return CurrentUser(u.id, u.username, u.role.name, u.employee_id, u.employee.full_name)
