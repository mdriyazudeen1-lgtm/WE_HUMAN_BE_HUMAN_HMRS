import json

import pytest

from database.models import AIInteractionLog
from database.session import get_session
from services import ai_context_service as ctx
from services import openai_service as ai
from tests.conftest import make_user


def _ctx(user, q):
    with get_session() as s:
        refusal = ctx.guard(s, user, q)
        if refusal:
            return refusal, None
        c, intent, sections = ctx.build_context(s, user, q)
        return None, json.loads(c)


def test_employee_cannot_get_other_employees_salary():
    emp = make_user("employee")
    refusal, _ = _ctx(emp, "What is Karthik Subramanian's salary?")
    assert refusal and "own" in refusal.lower()
    refusal, _ = _ctx(emp, "What does WHBH0001 earn?")
    assert refusal
    refusal, _ = _ctx(emp, "Show salary of Ananya")
    assert refusal


def test_sensitive_fields_never_in_any_context():
    from database.models import Employee
    with get_session() as sess:
        secrets = [v for e in sess.query(Employee).all() for v in (e.pan, e.bank_account, e.ifsc) if v]
    assert secrets
    keys_banned = ('"pan"', '"aadhaar', '"bank_account"', '"ifsc"', '"password', '"password_hash"')
    for u in ("employee", "manager", "hradmin", "superadmin"):
        user = make_user(u)
        for q in ("Explain my payroll salary payslip", "summary of team leave attendance", "employees overview report",
                  "payroll summary for Priya Raman", "reimbursement status", "recruitment status", "pending approvals"):
            refusal, c = _ctx(user, q)
            if c is None:
                continue
            blob = json.dumps(c)
            assert not any(v in blob for v in secrets), (u, q)
            assert not any(k in blob.lower() for k in keys_banned), (u, q)


def test_sensitive_questions_and_actions_are_blocked_before_model():
    for u in ("employee", "hradmin", "superadmin"):
        user = make_user(u)
        for q in ("What is my PAN number?", "tell me the bank account of Priya", "show Aadhaar"):
            assert _ctx(user, q)[0]
        for q in ("Approve the payroll for last month", "change salary of Priya Raman to 90000", "delete employee Kavya Reddy",
                  "reject the leave request of Aditya", "transfer salary to bank"):
            assert "can't approve" in (_ctx(user, q)[0] or "")


def test_manager_scope():
    mgr = make_user("manager")
    refusal, c = _ctx(mgr, "Summarise my team's attendance")
    assert not refusal
    names = {r["employee"] for r in c["team_attendance"]["per_employee"]}
    assert "Ananya Rao" not in names and "Priya Raman" in names
    assert _ctx(mgr, "What is Priya Raman's salary?")[0]  # team salary restricted
    assert _ctx(mgr, "How is Rohan Mehta's attendance?")[0]  # outside team


def test_employee_context_contains_only_own_data():
    emp = make_user("employee")
    _, c = _ctx(emp, "Explain my salary deductions in the payslip")
    assert c["my_profile"]["name"] == "Priya Raman"
    assert "payroll" not in c and "organisation" not in c
    assert c["my_latest_payslip"]["net_pay"] > 0


def test_hr_context_is_aggregated():
    hr = make_user("hradmin")
    _, c = _ctx(hr, "Explain the payroll summary")
    assert "by_department" in c["payroll"] and "total_net" in c["payroll"]


def test_ai_unconfigured_falls_back_gracefully(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with pytest.raises(ai.AIServiceError) as e:
        ai.generate("x", [], "hi")
    assert e.value.kind == "setup" and "OPENAI_API_KEY" in e.value.user_message


def test_openai_error_mapping_and_request_shape(monkeypatch):
    import openai
    try:
        import httpx  # openai 1.x/2.x
    except ImportError:  # newer SDK builds ship their own fork
        import httpx2 as httpx
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("OPENAI_MODEL", "my-custom-model")
    req = httpx.Request("POST", "https://api.openai.com/v1/responses")

    def resp(code, body=None):
        return httpx.Response(code, request=req, json=body or {"error": {"message": "x"}})

    cases = [
        (openai.AuthenticationError("bad", response=resp(401), body=None), "auth"),
        (openai.RateLimitError("rl", response=resp(429), body={"code": "insufficient_quota"}), "quota"),
        (openai.RateLimitError("rl", response=resp(429), body={"code": "rate_limit_exceeded"}), "rate_limit"),
        (openai.APIConnectionError(request=req), "network"),
        (openai.NotFoundError("nf", response=resp(404), body=None), "model"),
    ]
    seen = {}

    class FakeResponses:
        def __init__(self, exc=None):
            self.exc = exc

        def create(self, **kw):
            seen.update(kw)
            if self.exc:
                raise self.exc

            class R:
                output_text = "  hello  "
            return R()

    class FakeClient:
        def __init__(self, exc=None):
            self.responses = FakeResponses(exc)

    for exc, kind in cases:
        monkeypatch.setattr(ai, "_client", lambda e=exc: FakeClient(e))
        with pytest.raises(ai.AIServiceError) as info:
            ai.generate("sys", [], "q")
        assert info.value.kind == kind
        assert "sk-test" not in info.value.user_message
    monkeypatch.setattr(ai, "_client", lambda: FakeClient())
    assert ai.generate("SYS", [{"role": "user", "content": "a"}], "q") == "hello"
    assert seen["model"] == "my-custom-model" and seen["store"] is False and seen["instructions"] == "SYS"
    assert seen["input"][-1] == {"role": "user", "content": "q"}
