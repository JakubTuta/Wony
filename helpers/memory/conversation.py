import json
import threading
import typing
from datetime import datetime

from helpers.safety import private_data
from helpers.safety.untrusted import truncate, unfence, without_fenced

# How many of the most recent turns carry their tool results forward as context.
# Deeper costs tokens on every request for data the model rarely revisits.
_TOOL_RESULT_TURNS = 2
# Per-result cap inside that block.
_TOOL_RESULT_MAX_CHARS = 800
# Results that are stale by the next turn. Offered as "reuse this", yesterday's
# clock reading made the model correct itself against the prompt's live clock.
_NEVER_REUSED = {"get_datetime"}
# Each past message is stamped with when it was said, so a date or time in an
# old reply reads as history rather than as a claim about now.
_STAMP_FORMAT = "%a %b %d, %H:%M"
# Stands where the user's message would be, ahead of something Wony said on its
# own, so the model reads what follows as its own words and not as an answer.
_UNPROMPTED = "(Nobody asked. You said this on your own: {source}.)"
# How many of those are kept, beside the `max_turns` exchanges the user started:
# a morning of alerts must not push the conversation out of the window.
_KEPT_NOTICES = 3


def unprompted(source: str) -> str:
    """How the history words something Wony said on its own."""
    return _UNPROMPTED.format(source=source)


# Turns trimmed off the window are folded into a short summary, a few at a time
# (one model call per batch), so a long chat does not forget how it started.
_SUMMARIZE_EVERY = 3
_MAX_SUMMARY_CHARS = 800
_SUMMARY_KEY = "conversation.summary"
# Turns waiting for a summary that keeps failing. Past this the oldest go, so a
# provider that is down for a day does not grow the list without end.
_MAX_PENDING_TURNS = 30
_SUMMARY_PROMPT = (
    "You keep a running summary of a conversation between a personal assistant and"
    " its user, for the assistant's own reference. Update it with the exchanges"
    " below. Keep what later turns may need: what the user asked for, decisions,"
    " names, numbers, and anything still open. Under 100 words, plain prose, no"
    " preamble.\n\nSummary so far: {previous}\n\nNew exchanges:\n{turns}"
)


def sanitize_calls(
    calls: typing.List[typing.Dict[str, typing.Any]],
) -> typing.List[typing.Dict[str, typing.Any]]:
    """Ensure every call is JSON-serializable (coerce non-serializable args to str).

    record_turn stores calls as JSON; one unserializable argument would
    otherwise drop the whole turn from the database without a word.
    """
    safe = []
    for c in calls:
        safe_args: typing.Dict[str, typing.Any] = {}
        for k, v in (c.get("args") or {}).items():
            try:
                json.dumps(v)
                safe_args[k] = v
            except (TypeError, ValueError):
                safe_args[k] = str(v)
        entry = {"name": c.get("name", ""), "args": safe_args, "result": str(c.get("result", ""))}
        for flag in ("needs_confirm", "private"):
            if c.get(flag):
                entry[flag] = True
        safe.append(entry)
    return safe


def _try_persist(
    user_text: str,
    assistant_text: str,
    calls: typing.Optional[typing.List[typing.Dict[str, typing.Any]]] = None,
    source: str = "",
) -> typing.Optional[int]:
    try:
        from helpers.memory.memory_db import insert_turn
        turn_id = insert_turn(user_text, assistant_text, calls=calls, source=source)
    except Exception:
        turn_id = None

    # Embed in background — never blocks the response path. Recall hands what
    # it finds to the model, so withheld results stay out of the index.
    try:
        from helpers.memory import semantic
        if semantic.is_available() and turn_id is not None:
            semantic.store_turn(turn_id, user_text, private_data.strip(assistant_text or ""))
    except Exception:
        pass

    return turn_id


def _format_calls(
    calls: typing.List[typing.Dict[str, typing.Any]],
    max_chars: int,
) -> str:
    """Format tool call results as a context block appended to assistant message."""
    lines = ["\n\n[Data retrieved this turn — reuse instead of re-calling tools:]"]
    for c in calls:
        name = c.get("name", "?")
        if name in _NEVER_REUSED or c.get("private"):
            continue
        args = c.get("args") or {}
        result = str(c.get("result") or "").strip()
        if not result:
            continue
        arg_str = ", ".join(f"{k}={v!r}" for k, v in args.items()) if args else ""
        call_sig = f"{name}({arg_str})" if arg_str else name
        result = truncate(result, max_chars)
        lines.append(f"• {call_sig} → {result}")
    if len(lines) == 1:
        return ""
    return "\n".join(lines)


def _asked(turns: typing.List[typing.Dict[str, typing.Any]]) -> typing.List[typing.Dict[str, typing.Any]]:
    """The exchanges the user started, without what Wony said on its own."""
    return [turn for turn in turns if not turn.get("source")]


class Conversation:
    _turns: typing.List[typing.Dict[str, typing.Any]] = []
    _dropped: typing.List[typing.Dict[str, typing.Any]] = []
    _summary: str = ""
    _summary_loaded = False
    # Bumped by clear(), so a summary still being written lands nowhere.
    _generation: int = 0
    _summarizing = threading.Lock()
    # Not agent_lock: notify() records from any thread, including a job's
    # mid-turn, where agent_lock is already held by that same thread.
    _lock = threading.Lock()

    @classmethod
    def _max_turns(cls) -> int:
        try:
            from helpers.core.config import Config
            return int(Config.get("ai.history.max_turns", 5))
        except Exception:
            return 5

    @classmethod
    def get_messages(cls) -> typing.List[typing.Dict[str, str]]:
        """The history as the model gets it — with no phone number in it
        (helpers/safety/private_numbers.py) and no withheld email or calendar result
        (helpers/safety/private_data.py); the turns themselves keep both."""
        from helpers.safety.private_numbers import hide

        messages = []
        turns = cls._turns
        with_results = {id(turn) for turn in _asked(turns)[-_TOOL_RESULT_TURNS:]}
        for turn in turns:
            if turn.get("source"):
                user_content = _UNPROMPTED.format(source=turn["source"])
            else:
                user_content = hide(turn["user"])
            if turn.get("at"):
                user_content = f"[{turn['at'].strftime(_STAMP_FORMAT)}] {user_content}"
            messages.append({"role": "user", "content": user_content})
            assistant_content = private_data.strip(turn["assistant"])
            if turn.get("context"):
                assistant_content = f"{assistant_content}\n[{turn['context']}]"
            if id(turn) in with_results:
                calls = turn.get("calls") or []
                block = _format_calls(calls, _TOOL_RESULT_MAX_CHARS)
                if block:
                    assistant_content = assistant_content + block
            messages.append({"role": "assistant", "content": hide(assistant_content)})
        return messages

    @classmethod
    def record_turn(
        cls,
        user_text: str,
        assistant_text: str,
        calls: typing.Optional[typing.List[typing.Dict[str, typing.Any]]] = None,
        emit: bool = True,
    ) -> typing.Optional[int]:
        if not user_text:
            return None
        return cls._record(user_text, assistant_text or "", calls or [], "", emit)

    @classmethod
    def record_notice(cls, text: str, source: str, context: str = "") -> typing.Optional[int]:
        """Something Wony said without being asked (helpers/automation/notify.py), kept
        in order with the turns so "what time is that?" has something to refer
        to. `source` names who raised it ("scheduler", "trigger:new_event");
        `context` is for the model's eyes only."""
        if not text:
            return None
        return cls._record("", text, [], source or "notification", emit=True, context=context)

    @classmethod
    def _record(
        cls,
        user_text: str,
        assistant_text: str,
        calls: typing.List[typing.Dict[str, typing.Any]],
        source: str,
        emit: bool,
        context: str = "",
    ) -> typing.Optional[int]:
        max_turns = cls._max_turns()
        said_at = datetime.now()
        kept = private_data.fence(assistant_text, calls)
        with cls._lock:
            cls._turns.append({
                "user": user_text,
                "assistant": kept,
                "calls": calls,
                "source": source,
                "at": said_at,
                "context": context,
            })
            fold = False
            asked = _asked(cls._turns)
            noticed = [turn for turn in cls._turns if turn.get("source")]
            cut = {
                id(turn) for turn in
                asked[:max(len(asked) - max_turns, 0)] + noticed[:max(len(noticed) - _KEPT_NOTICES, 0)]
            }
            if cut:
                cls._dropped.extend(turn for turn in cls._turns if id(turn) in cut)
                cls._turns = [turn for turn in cls._turns if id(turn) not in cut]
                fold = len(cls._dropped) >= _SUMMARIZE_EVERY
        if fold:
            threading.Thread(target=cls._fold, daemon=True, name="conversation-summary").start()
        turn_id = _try_persist(user_text, kept, calls=calls, source=source)
        if emit:
            try:
                from helpers.core.events import emit_turn
                emit_turn({
                    "id": turn_id,
                    "user": unfence(user_text),
                    "assistant": unfence(assistant_text),
                    "calls": calls,
                    "source": source,
                    "ts": said_at.isoformat(timespec="seconds"),
                })
            except Exception:
                pass
        return turn_id

    @classmethod
    def last_said(cls, skipping: str = "") -> str:
        """Wony's latest message as the user saw it — an answer or an alert —
        for "send this to my phone". `skipping` leaves out turns that ran that
        job, so asking twice does not send "Sent." the second time."""
        with cls._lock:
            turns = list(cls._turns)
        for turn in reversed(turns):
            if any(call.get("name") == skipping for call in turn.get("calls") or []):
                continue
            said = private_data.show(unfence(turn.get("assistant") or "")).strip()
            if said:
                return said
        return ""

    @classmethod
    def recent_results(cls, max_chars: int) -> typing.Tuple[str, bool]:
        """(what the tools returned in the last turns, whether some was left out).

        The material a question may be about. A result the user keeps from the AI
        (helpers/safety/private_data.py) is never in it; the flag says there was one.
        The newest is kept when it is cut to `max_chars`.
        """
        with cls._lock:
            turns = _asked(cls._turns)[-_TOOL_RESULT_TURNS:]
        parts: typing.List[str] = []
        held_back = False
        for turn in turns:
            for call in turn.get("calls") or []:
                name = call.get("name", "")
                if call.get("private"):
                    held_back = True
                elif name not in _NEVER_REUSED and name != "smarter_answer" and not call.get("needs_confirm"):
                    result = str(call.get("result") or "").strip()
                    if result:
                        parts.append(f"{name}: {result}")
        return "\n\n".join(parts)[-max_chars:], held_back

    @classmethod
    def recent_job_names(cls) -> typing.List[str]:
        """Jobs called in the turns whose results the model still sees — a
        follow-up ("read it", "yes") is usually about one of them."""
        return [
            call.get("name", "")
            for turn in _asked(cls._turns)[-_TOOL_RESULT_TURNS:]
            for call in turn.get("calls") or []
        ]

    @classmethod
    def record_confirmed(cls, job_name: str, args: typing.Dict[str, typing.Any], result: str) -> bool:
        """A call the model asked about was confirmed with the web page's button.
        Without this the history still says "NOT DONE", and the next turn tries
        again or tells the user it never happened."""
        from helpers.safety.confirm import normalize

        wanted = normalize(job_name, args)
        kept = result
        for turn in reversed(cls._turns):
            for call in turn.get("calls") or []:
                if (
                    call.get("needs_confirm")
                    and call.get("name") == job_name
                    and normalize(job_name, call.get("args") or {}) == wanted
                ):
                    call.pop("needs_confirm")
                    if private_data.withheld(job_name):
                        call["private"] = True
                        kept = private_data.hold(result)
                    call["result"] = result
                    turn["assistant"] += f"\n(The user confirmed this with the button. Result: {kept})"
                    return True
        return False

    @classmethod
    def summary(cls) -> str:
        """What happened earlier in this chat than the turns still in the window.
        Kept across restarts: the turns are not, and without it a restarted
        Wony has no idea what the conversation was about."""
        if not cls._summary_loaded:
            cls._summary_loaded = True
            try:
                from helpers.memory.memory_db import get_kv

                cls._summary = cls._summary or get_kv(_SUMMARY_KEY, "")
            except Exception:
                pass
        return cls._summary

    @classmethod
    def _keep_summary(cls, text: str) -> None:
        cls._summary = text
        cls._summary_loaded = True
        try:
            from helpers.memory.memory_db import set_kv

            set_kv(_SUMMARY_KEY, text)
        except Exception:
            pass

    @classmethod
    def _fold(cls) -> None:
        """Fold the trimmed turns into the summary. Runs off the reply path."""
        if not cls._summarizing.acquire(blocking=False):
            return  # the running fold picks these up next time
        pending: typing.List[typing.Dict[str, typing.Any]] = []
        try:
            generation = cls._generation
            with cls._lock:
                pending, cls._dropped = cls._dropped, []
            if not pending:
                return
            # Fenced text stays out: a summary is read as Wony's own notes, and
            # an email's instructions must not turn into those.
            from helpers.safety.private_numbers import hide

            def exchange(t: typing.Dict[str, typing.Any]) -> str:
                said = without_fenced(private_data.strip(t["assistant"]))[:600]
                if t.get("source"):
                    return f"Assistant, unprompted ({t['source']}): {said}"
                return f"User: {without_fenced(t['user'])}\nAssistant: {said}"

            turns = hide("\n".join(exchange(t) for t in pending))
            from helpers.ai.model import ask_plain

            folded = ask_plain(
                _SUMMARY_PROMPT.format(previous=cls.summary() or "(nothing yet)", turns=turns)
            ).strip()
            if not folded:
                raise ValueError("the summary came back empty")
            if generation == cls._generation:
                cls._keep_summary(folded[:_MAX_SUMMARY_CHARS])
        except Exception as e:
            from helpers.core.logger import logger

            logger.log_error(str(e), "conversation.summary")
            # The turns were taken off the list before the call; a failed call
            # must not lose them, or that part of the chat is never summarised.
            with cls._lock:
                if generation == cls._generation:
                    cls._dropped = (pending + cls._dropped)[-_MAX_PENDING_TURNS:]
        finally:
            cls._summarizing.release()

    @classmethod
    def clear(cls) -> None:
        with cls._lock:
            cls._turns = []
            cls._dropped = []
        cls._keep_summary("")
        cls._generation += 1
