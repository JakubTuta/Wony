"""Proactive messages: things Wony says without being asked.

A timer firing, the Gmail poller finding mail, a background job crashing. These
were spoken and then gone — and `Audio.notify` is a no-op when audio is off, so
with the speaker muted they vanished entirely. Each one is now kept first (the
database, and the conversation the model reads), pushed to connected clients
second, and spoken last, so one that fired while nobody was at the machine is
still waiting afterwards — and a reply to it knows what it is replying to.
"""

import typing

# Kinds a client may style differently. Adding one is a change here and in the
# UI that renders it.
KINDS = ("info", "reminder", "alert", "error")


def notify(
    text: typing.Union[str, typing.List[str]],
    kind: str = "info",
    source: str = "",
    private: bool = False,
    untrusted: bool = False,
    context: str = "",
    asked: bool = False,
) -> None:
    """Record a proactive message, push it to the UI, and speak it.

    While Do not disturb is on (helpers/dnd.py) none of that happens until it
    ends. During quiet hours (helpers/quiet.py) it is not spoken and reaches the
    phone without a sound, unless it is a reminder or timer the user set.

    text: one message, or several that belong together (joined into one).
    kind: one of KINDS.
    source: which module raised it ("scheduler", "gmail", ...).
    private: the AI must never see it (a pairing code, phone numbers).
        Everything else joins the conversation history.
    untrusted: it retells words someone else wrote (an email subject, a web
        page), so the history keeps it fenced (helpers/untrusted.py).
    context: what the AI needs to act on a reply, never shown or spoken.
    asked: part of the answer to what the user asked just now, so Do not
        disturb does not hold it.

    Never raises: a poller must not die because the UI or the speaker is gone.
    """
    if isinstance(text, (list, tuple)):
        combined = " ".join(str(t).strip() for t in text if t)
    else:
        combined = str(text or "").strip()

    if not combined:
        return

    if kind not in KINDS:
        kind = "info"

    if not asked:
        try:
            from helpers import dnd

            if dnd.keep(combined, kind, source, private, untrusted, context):
                _log(f"[{source or kind}] (held) {combined}")
                return
        except Exception:
            pass  # better said now than lost

    silent = False
    try:
        from helpers import quiet

        silent = kind != "reminder" and quiet.now()
    except Exception:
        pass

    deliver(combined, kind, source, private, untrusted, context, silent=silent)

    try:
        from helpers.audio import Audio

        if not silent:
            Audio.notify(combined)
    except Exception:
        pass

    _log(f"[{source or kind}] {combined}")


def deliver(
    combined: str,
    kind: str,
    source: str,
    private: bool,
    untrusted: bool,
    context: str,
    silent: bool = False,
    ts: str = "",
    held: bool = False,
) -> None:
    """Keep a notice and push it to whoever is connected, without saying it.

    ts: when it was raised, if not now.
    held: told after Do not disturb, so the phone and the toast get one summary
        instead of this (helpers/dnd.py).
    """
    try:
        from helpers.memory_db import insert_notification

        record = insert_notification(combined, kind=kind, source=source, ts=ts)
    except Exception:
        # DB unavailable (locked, disk full). Still show and say it.
        record = {"id": None, "kind": kind, "source": source, "text": combined}
    if held:
        record = {**record, "held": True}
    if silent:
        record = {**record, "silent": True}

    if not private:
        # Before it goes out: a reply from the phone can be back in seconds.
        try:
            from helpers.conversation import Conversation
            from helpers.untrusted import wrap

            label = source or kind
            Conversation.record_notice(
                wrap(combined, label) if untrusted else combined, label, context,
            )
        except Exception:
            pass

    try:
        from helpers.events import emit_notification

        emit_notification(record)
    except Exception:
        pass


def _log(line: str) -> None:
    try:
        from helpers.logger import logger

        logger.log_system_event("notification", line)
    except Exception:
        pass
