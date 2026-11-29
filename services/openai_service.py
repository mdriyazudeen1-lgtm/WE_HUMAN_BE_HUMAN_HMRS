"""Thin, isolated wrapper around the official OpenAI Python SDK (Responses API).

Independent of the HRMS core: if the SDK/key/network is unavailable, callers get an
AIServiceError with a safe, user-friendly message and the rest of the app keeps working.
The API key is read from the environment only and is never logged or displayed.
"""
from utils.config import get_openai_settings


class AIServiceError(Exception):
    def __init__(self, user_message: str, kind: str = "error"):
        super().__init__(user_message)
        self.user_message = user_message
        self.kind = kind


def is_configured() -> bool:
    key = get_openai_settings()["api_key"]
    return bool(key) and key != "your_key"


def current_model() -> str:
    return get_openai_settings()["model"]


def _client():
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover
        raise AIServiceError("The OpenAI package is not installed. Run: pip install openai", "setup") from exc
    if not is_configured():
        raise AIServiceError("The AI assistant is not configured. Add OPENAI_API_KEY to your .env file "
                             "and restart the app. All other HRMS features work normally.", "setup")
    return OpenAI(api_key=get_openai_settings()["api_key"], timeout=45.0, max_retries=2)


def _map_error(exc) -> AIServiceError:
    import openai
    if isinstance(exc, openai.AuthenticationError):
        return AIServiceError("The OpenAI API key was rejected. Ask your administrator to check OPENAI_API_KEY.", "auth")
    if isinstance(exc, openai.PermissionDeniedError):
        return AIServiceError("The API key does not have permission to use this model or feature.", "permission")
    if isinstance(exc, openai.RateLimitError):
        code = (getattr(exc, "code", None) or "")
        body = getattr(exc, "body", None)
        if not code and isinstance(body, dict):
            code = (body.get("error") or body).get("code", "") or ""
        if code == "insufficient_quota":
            return AIServiceError("The OpenAI account has insufficient credits/quota. Please check billing.", "quota")
        return AIServiceError("The AI service is rate-limited right now. Please wait a moment and try again.", "rate_limit")
    if isinstance(exc, (openai.APIConnectionError, openai.APITimeoutError)):
        return AIServiceError("Could not reach the OpenAI service (network problem or timeout). Please try again.", "network")
    if isinstance(exc, openai.NotFoundError):
        return AIServiceError("The configured model was not found. Check OPENAI_MODEL in your .env file.", "model")
    if isinstance(exc, openai.BadRequestError):
        return AIServiceError("The AI service rejected the request. Check that OPENAI_MODEL is valid.", "model")
    if isinstance(exc, openai.APIStatusError):
        return AIServiceError("The AI service had a temporary problem. Please try again shortly.", "server")
    return AIServiceError("Unexpected AI error. HRMS features are unaffected.", "error")


def generate(instructions: str, history: list, user_message: str, max_output_tokens: int = 1200) -> str:
    """history: [{'role': 'user'|'assistant', 'content': str}, ...]. Nothing is stored server-side (store=False)."""
    client = _client()
    messages = [{"role": m["role"], "content": m["content"]} for m in history[-8:]]
    messages.append({"role": "user", "content": user_message})
    try:
        resp = client.responses.create(model=current_model(), instructions=instructions, input=messages,
                                       max_output_tokens=max_output_tokens, store=False)
    except AIServiceError:
        raise
    except Exception as exc:  # noqa: BLE001 - mapped to safe messages
        try:
            raise _map_error(exc) from None
        except ImportError:  # pragma: no cover
            raise AIServiceError("Unexpected AI error.", "error") from None
    text = (getattr(resp, "output_text", "") or "").strip()
    if not text:
        raise AIServiceError("The AI returned an empty response. Please rephrase and try again.", "empty")
    return text


def test_connection() -> tuple:
    """Used by Super Admin 'Test connection'. Returns (ok, message)."""
    try:
        out = generate("Reply with the single word OK.", [], "ping", max_output_tokens=50)
        return True, f"Connected. Model '{current_model()}' responded: {out[:40]}"
    except AIServiceError as e:
        return False, e.user_message
