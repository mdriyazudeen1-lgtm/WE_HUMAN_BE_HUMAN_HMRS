"""Renders every page for every role through Streamlit's AppTest and asserts no exceptions."""
import pytest
from streamlit.testing.v1 import AppTest

from database.seed import DEMO_ACCOUNTS
from utils.permissions import MENU

APP = str(__import__("pathlib").Path(__file__).resolve().parent.parent / "app.py")


def _login(username):
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception, at.exception
    at.text_input[0].input(username)
    at.text_input[1].input(DEMO_ACCOUNTS[username][0])
    next(b for b in at.button if "Sign in" in b.label).click()
    at.run()
    return at


def test_login_screen_and_bad_login():
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.text_input[0].input("employee")
    at.text_input[1].input("nope")
    at.button[0].click()
    at.run()
    assert any("Invalid" in e.value for e in at.error)


@pytest.mark.parametrize("username", list(DEMO_ACCOUNTS))
def test_every_page_renders_for_role(username):
    at = _login(username)
    assert not at.exception, at.exception
    role = DEMO_ACCOUNTS[username][1]
    radio = at.sidebar.radio[0]
    assert len(radio.options) == len(MENU[role])
    for i, page in enumerate(MENU[role]):
        at.sidebar.radio[0].set_value(radio.options[i]).run()
        assert not at.exception, (username, page, at.exception)
        assert not any("Something went wrong" in e.value for e in at.error), (username, page)


def test_employee_does_not_see_admin_pages():
    at = _login("employee")
    opts = " ".join(at.sidebar.radio[0].options)
    for banned in ("Payroll", "Employees", "Administration", "Recruitment", "Reports"):
        assert banned not in opts


def test_ai_chat_refuses_and_degrades_without_key():
    at = _login("employee")
    at.sidebar.radio[0].set_value([o for o in at.sidebar.radio[0].options if "AI HR" in o][0]).run()
    assert any("not configured" in w.value for w in at.warning)  # banner, app still works
    at.chat_input[0].set_value("What is Ananya Rao's salary?").run()
    assert not at.exception
    assert any("only discuss your own" in m.markdown[0].value for m in at.chat_message if m.name == "assistant")
    at.chat_input[0].set_value("How many leave days do I have?").run()
    assert any("not configured" in e.value for e in at.error)  # graceful, no stack trace
    at.button[0].click().run()  # Clear chat
    assert len(at.chat_message) == 0


def test_ui_check_in_button_creates_attendance():
    from datetime import date
    from sqlalchemy import select
    from database.models import Attendance, User
    from database.session import get_session
    at = _login("employee")
    at.sidebar.radio[0].set_value([o for o in at.sidebar.radio[0].options if "Attendance" in o][0]).run()
    next(b for b in at.button if b.label == "Check in").click()
    at.run()
    assert not at.exception
    with get_session() as s:
        eid = s.scalar(select(User.employee_id).where(User.username == "employee"))
        rec = s.scalar(select(Attendance).where(Attendance.employee_id == eid, Attendance.work_date == date.today()))
        assert rec and rec.check_in
