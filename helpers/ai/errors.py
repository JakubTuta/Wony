"""Turns the failures an AI service raises into a sentence that says what to do."""
import typing

from helpers.core import edition

# Raised when there is no network, or the service cannot be reached at all.
_CONNECTION_ERRORS = {
    "APIConnectionError", "APITimeoutError", "ConnectError", "ConnectTimeout", "ReadTimeout", "ConnectionError",
}


def classify_api_error(e: Exception) -> typing.Optional[typing.Tuple[str, str]]:
    """Return (user_message, hint) for known API billing/quota errors, else None."""
    msg = str(e)
    if "credit balance is too low" in msg:
        return (
            "Anthropic API credit balance too low.",
            "Add credits at console.anthropic.com/billing, then restart the assistant.",
        )
    if "spending cap" in msg:
        return (
            "Gemini API monthly spending cap exceeded.",
            "Raise your cap at https://ai.studio/spend",
        )
    if "RESOURCE_EXHAUSTED" in msg:
        return (
            "Gemini API quota exceeded. Try again later.",
            None,
        )
    if "rate_limit_error" in msg or "Error code: 429" in msg:
        return (
            "API rate limit reached. Wait a moment and try again.",
            None,
        )
    if any(s in msg for s in ("authentication_error", "invalid x-api-key", "API_KEY_INVALID", "API key not valid",
                              "UNAUTHENTICATED", "PERMISSION_DENIED", "Error code: 401", "Error code: 403")):
        return (
            "The AI service did not accept your key.",
            edition.pick("Check the key under Settings → AI, then restart Wony.",
                         "Check the key with `./wony.sh setup configure`, then restart Wony."),
        )
    if any(s in msg for s in ("overloaded_error", "Error code: 529", "Error code: 503", "UNAVAILABLE")):
        return ("The AI service is busy right now.", "Try again in a moment.")
    if "Failed to connect to Ollama" in msg:
        start = edition.pick("Open the Ollama app", "Check the Ollama server is running")
        return ("Ollama isn't answering.", f"{start}, or pick another AI service under Settings → AI.")
    if type(e).__name__ in _CONNECTION_ERRORS or "getaddrinfo failed" in msg or "Connection error" in msg:
        return ("I couldn't reach the AI service.", "Check your internet connection and try again.")
    return None


# Asking again the same way gives the same answer, after the same wait.
_FINAL_STATUSES = {401, 403, 429}
_TIMEOUT_ERRORS = {"APITimeoutError", "ReadTimeout", "ConnectTimeout", "TimeoutException"}


def not_worth_retrying(e: Exception) -> bool:
    """A refused key, a rate limit or a timeout."""
    status = getattr(e, "status_code", None) or getattr(e, "code", None)
    return status in _FINAL_STATUSES or type(e).__name__ in _TIMEOUT_ERRORS


def explain_api_error(e: Exception) -> typing.Optional[str]:
    """What went wrong and what to do about it, for a failure classify_api_error knows; else None."""
    known = classify_api_error(e)
    if known is None:
        return None
    message, hint = known
    return f"{message} {hint}" if hint else message


def emit_api_diagnostic(user_msg: str, hint: typing.Optional[str]) -> None:
    try:
        from helpers.core.diagnostics import add as _add_diag
        _add_diag("error", "AI provider", user_msg, hint)
    except Exception:
        pass
