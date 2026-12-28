"""What the AI has been asked this month, and roughly what it cost.

Counted here, in wony.db, from the token counts each provider reports back — no
account page to open. Only Claude is priced: the rates are published and the
user pays them; Gemini's depend on the plan and Ollama is free, so those show
tokens only. Metering must never get in the way of an answer, so nothing in this
file raises.
"""
import contextlib
import json
import threading
import typing
from datetime import datetime

from helpers.safety.turn_context import turn_vars

_lock = threading.Lock()

# Dollars per million tokens (input, output, cache read) for the models Wony picks
# and those a declined request can be passed to. Matched by a part of the model id
# so a dated snapshot still prices; the first match wins. 5-minute cache writes
# cost a quarter more than input (Anthropic's published rates).
_PRICES: typing.Dict[str, typing.Tuple[float, float, float]] = {
    "haiku-5-5": (0.10, 0.50, 0.01),
    "sonnet-5-6": (2.00, 10.00, 0.10),
    "sonnet-5-5": (2.00, 10.00, 0.10),
    "sonnet-5": (2.00, 10.00, 0.20),
    "opus-4-8": (5.00, 25.00, 0.50),
}
_CACHE_WRITE = 1.25


def _key(month: str = "") -> str:
    return f"usage.{month or datetime.now().strftime('%Y-%m')}"


def record(
    model: str, input_tokens: int = 0, output_tokens: int = 0,
    cache_read: int = 0, cache_write: int = 0,
) -> None:
    """Add one call to this month's totals, and to the tally() around it."""
    collecting = turn_vars().get("tally")
    if collecting is not None:
        with _lock:
            _add(collecting, model, input_tokens, output_tokens, cache_read, cache_write)
    try:
        from helpers.memory.memory_db import get_kv, set_kv

        with _lock:
            totals = json.loads(get_kv(_key(), "") or "{}")
            _add(totals, model, input_tokens, output_tokens, cache_read, cache_write)
            set_kv(_key(), json.dumps(totals))
    except Exception:
        pass


def _add(
    totals: typing.Dict[str, typing.Any], model: str,
    input_tokens: int, output_tokens: int, cache_read: int, cache_write: int,
) -> None:
    row = totals.setdefault(model, {"calls": 0, "in": 0, "out": 0, "cache_read": 0, "cache_write": 0})
    row["calls"] += 1
    row["in"] += int(input_tokens or 0)
    row["out"] += int(output_tokens or 0)
    row["cache_read"] += int(cache_read or 0)
    row["cache_write"] += int(cache_write or 0)


@contextlib.contextmanager
def tally() -> typing.Iterator[typing.Dict[str, typing.Any]]:
    """Also collect what the calls of this turn made inside use, its worker
    threads included: one errand's share of the month. Hand it to cost_of()."""
    held = turn_vars()
    previous = held.get("tally")
    held["tally"] = collected = {}
    try:
        yield collected
    finally:
        held["tally"] = previous


def cost_of(totals: typing.Dict[str, typing.Any]) -> typing.Optional[float]:
    """Dollars for what tally() collected, None when no model in it has a price."""
    costs = [cost for cost in (_cost(model, row) for model, row in totals.items()) if cost is not None]
    return sum(costs) if costs else None


def _cost(model: str, row: typing.Dict[str, int]) -> typing.Optional[float]:
    for part, (rate_in, rate_out, rate_read) in _PRICES.items():
        if part in model:
            paid = (row["in"] + row["cache_write"] * _CACHE_WRITE) * rate_in + row["cache_read"] * rate_read
            return (paid + row["out"] * rate_out) / 1_000_000
    return None


def summary(month: str = "") -> typing.Dict[str, typing.Any]:
    """{"month", "cost" (dollars, priced models only), "models": [{model, calls,
    tokens, cost or None}]} for a month ("YYYY-MM", default this one)."""
    try:
        from helpers.memory.memory_db import get_kv

        totals = json.loads(get_kv(_key(month), "") or "{}")
    except Exception:
        totals = {}
    models = []
    for model, row in sorted(totals.items()):
        models.append({
            "model": model,
            "calls": row["calls"],
            "tokens": row["in"] + row["out"] + row["cache_read"] + row["cache_write"],
            "cost": _cost(model, row),
        })
    return {
        "month": month or datetime.now().strftime("%Y-%m"),
        "cost": round(sum(m["cost"] for m in models if m["cost"] is not None), 4),
        "models": models,
    }


def describe() -> str:
    """The month so far, as a sentence for the Settings page and for asking."""
    data = summary()
    if not data["models"]:
        return "No AI use counted yet this month."
    priced = any(m["cost"] is not None for m in data["models"])
    calls = sum(m["calls"] for m in data["models"])
    unpriced = [m["model"] for m in data["models"] if m["cost"] is None]
    if not priced:
        return f"AI use this month: {calls} requests ({', '.join(unpriced)}; no price counted)."
    extra = f", plus {', '.join(unpriced)} (no price counted)" if unpriced else ""
    return f"AI use this month: {calls} requests, about ${data['cost']:.2f}{extra}."
