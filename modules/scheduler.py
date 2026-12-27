import json
import re
import typing
import uuid
from datetime import datetime, timedelta

from helpers import edition, undo
from helpers.notify import notify
from helpers.decorators import capture_response
from helpers.logger import logger
from helpers.registry import ServiceRegistry, method_job, register_service
from helpers.requirements import Requirement

# How stale a missed timer's action may be and still be run on the next start.
# Inside the window, "turn the lights off" that fired while the PC was asleep is
# still what the user wants; ten hours later it is a surprise, so Wony asks
# instead of acting.
_MISSED_ACTION_GRACE_MINUTES = 60

# A timer that fires this long after it was due was slept through, and is told
# as a missed one rather than as if it were on time.
_LATE_SECONDS = 60

# A missed one-off action is kept this long for a "yes".
_MISSED_KEEP_HOURS = 24

_WEEKDAYS: typing.Dict[str, str] = {
    "monday": "mon", "tuesday": "tue", "wednesday": "wed",
    "thursday": "thu", "friday": "fri", "saturday": "sat", "sunday": "sun",
}


# A text reminder as it was announced (_fire_reminder, _fire_missed_reminder).
_SAID_REMINDER = re.compile(r"^Reminder(?: \(missed[^)]*\))?: (.+)$", re.DOTALL)


def _scheduler_requirement() -> Requirement:
    return Requirement(
        pip_modules=["apscheduler", "dateparser"],
        setup_hint=edition.add_feature("Timers, alarms & reminders"),
    )


def _plural(n: int, unit: str) -> str:
    return f"{n} {unit}" if n == 1 else f"{n} {unit}s"


def _label(meta: typing.Dict) -> str:
    """How to refer to a reminder when speaking or listing it."""
    text = meta.get("text", "")
    action = meta.get("action")
    if text and action:
        return f"'{text}' + run {action['job']}"
    if text:
        return f"'{text}'"
    if action:
        return f"run {action['job']}"
    return meta.get("id", "reminder")


def _describe(run_date: datetime) -> str:
    """A one-off 30 seconds out is a timer, not a clock time — "00:24 25 Aug" is
    a useless thing to say back for "turn the light on in 10 seconds"."""
    seconds = round((run_date - datetime.now()).total_seconds())
    if seconds < 60:
        return f"in {_plural(max(seconds, 1), 'second')}"
    if seconds < 3600:
        return f"in {_plural(round(seconds / 60), 'minute')}"
    if run_date.date() == datetime.now().date():
        return f"at {run_date.strftime('%H:%M')}"
    return run_date.strftime("%H:%M %d %b %Y")


_REPEATS = ("daily", "weekdays", "weekends", "weekly", "monthly", "yearly", "minutes", "hours")

# Spellings of a weekday as the model may pass them in `days`.
_DAY_WORDS: typing.Dict[str, str] = {
    **_WEEKDAYS,
    **{code: code for code in _WEEKDAYS.values()},
    "tues": "tue", "thur": "thu", "thurs": "thu",
}
_WEEK_ORDER = list(_WEEKDAYS.values())


def _day_codes(text: str) -> str:
    """'Monday and wed, Friday' -> 'mon,wed,fri' (week order), or '' when no
    weekday is named."""
    found = {_DAY_WORDS[word] for word in re.findall(r"[a-z]+", (text or "").lower()) if word in _DAY_WORDS}
    return ",".join(sorted(found, key=_WEEK_ORDER.index))


def _repeat_text(repeat: str, kw: typing.Dict[str, typing.Any], every: int) -> str:
    """A repeating schedule as the user would say it back."""
    if repeat in ("minutes", "hours"):
        return f"every {_plural(every, repeat[:-1])}"
    at = f"{int(kw['hour']):02d}:{int(kw['minute']):02d}"
    if repeat == "daily":
        return f"every day at {at}"
    if repeat == "weekdays":
        return f"every weekday at {at}"
    if repeat == "weekends":
        return f"every weekend at {at}"
    if repeat == "weekly":
        return f"every {', '.join(code.capitalize() for code in str(kw['day_of_week']).split(','))} at {at}"
    if repeat == "monthly":
        return f"on day {kw['day']} of every month at {at}"
    return f"every year on {kw['day']} {datetime(2000, int(kw['month']), 1).strftime('%b')} at {at}"


def _read_repeat_phrase(
    phrase: str, repeat: str = "", days: str = "", every: int = 1,
) -> typing.Tuple[str, str, str, int]:
    """(when, repeat, days, every) for a phrase typed into a box with no repeat
    menu — "every Monday and Thursday at 10am". Anything else passes through."""
    lower = (phrase or "").lower().strip()
    if repeat or not re.search(r"\bevery\b", lower):
        return phrase, repeat, days, every
    gap = re.search(r"\bevery\s+(\d+)?\s*(minute|hour)s?\b", lower)
    if gap:
        return "", gap.group(2) + "s", "", int(gap.group(1) or 1)
    clock = re.search(r"\bat\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)", lower)
    time_text = clock.group(1) if clock else ""
    if "weekday" in lower:
        return time_text, "weekdays", "", 1
    if "weekend" in lower:
        return time_text, "weekends", "", 1
    if _day_codes(lower):
        return time_text, "weekly", lower, 1
    # Monthly and yearly keep the date, which is what they repeat on.
    date_text = re.sub(r"\b(every|month|year|on|the)\b", " ", lower)
    if re.search(r"\bmonth", lower):
        return " ".join(date_text.split()), "monthly", "", 1
    if re.search(r"\byear", lower):
        return " ".join(date_text.split()), "yearly", "", 1
    return time_text, "daily", "", 1


def _parse_trigger(
    when_str: str, repeat: str = "", days: str = "", every: int = 1,
) -> typing.Tuple[typing.Optional[str], typing.Optional[typing.Dict], typing.Optional[str]]:
    """Return (trigger_type, kwargs, error). trigger_type in {'date','cron','interval'}.

    With no `repeat`, `when_str` is one moment ("in 10 minutes", "tomorrow at
    9am"). With one, it is the time of day, or for weekly, monthly and yearly
    the first day it falls on ("Monday at 10am", "the 15th at 9am").
    """
    import dateparser

    if not repeat:
        if re.search(r"\bevery\b", when_str.lower()):
            return None, None, (
                "For something that repeats, set repeat (daily, weekdays, weekends, weekly, "
                "monthly, yearly, hours or minutes) and put only the time in 'when'."
            )
        dt = dateparser.parse(
            when_str,
            settings={"RETURN_AS_TIMEZONE_AWARE": False, "PREFER_DATES_FROM": "future"},
        )
        if dt is None:
            return None, None, f"Could not parse time: '{when_str}'"
        if dt < datetime.now():
            return None, None, f"'{when_str}' resolves to a past time ({dt.strftime('%H:%M %d %b')}). Please specify a future time."
        return "date", {"run_date": dt}, None

    if repeat not in _REPEATS:
        return None, None, f"Cannot repeat '{repeat}'. Use {', '.join(_REPEATS)}."
    if repeat in ("minutes", "hours"):
        if every < 1:
            return None, None, "How often? Give a number of minutes or hours."
        return "interval", {repeat: every}, None

    dt = dateparser.parse(
        when_str,
        settings={"RETURN_AS_TIMEZONE_AWARE": False, "PREFER_DATES_FROM": "future"},
    ) if when_str.strip() else None
    if dt is None:
        return None, None, f"What time? I could not read '{when_str}' as a time of day."
    cron: typing.Dict[str, typing.Any] = {"hour": dt.hour, "minute": dt.minute}
    if repeat == "weekdays":
        cron["day_of_week"] = "mon-fri"
    elif repeat == "weekends":
        cron["day_of_week"] = "sat,sun"
    elif repeat == "weekly":
        named = _day_codes(days) or _day_codes(when_str)
        if not named:
            return None, None, "Which day of the week should it repeat on?"
        cron["day_of_week"] = named
    elif repeat == "monthly":
        cron["day"] = dt.day
    elif repeat == "yearly":
        cron["month"], cron["day"] = dt.month, dt.day
    return "cron", cron, None


def _cron_trigger(kw: typing.Dict[str, typing.Any]) -> typing.Any:
    """The APScheduler trigger for a stored cron schedule.

    A day some months do not have means the last day of those months: cron on
    its own skips them, and a reminder set for the 31st would stay silent in
    five months of twelve.
    """
    from apscheduler.triggers.combining import OrTrigger
    from apscheduler.triggers.cron import CronTrigger

    day = int(kw.get("day", 0) or 0)
    if "month" in kw:  # yearly: only 29 February is ever missing
        if day == 29 and int(kw["month"]) == 2:
            return CronTrigger(**{**kw, "day": "last"})
    elif day == 31:
        return CronTrigger(**{**kw, "day": "last"})
    elif day in (29, 30):
        return OrTrigger([
            CronTrigger(**kw, month="1,3-12"),
            CronTrigger(**{**kw, "day": "last"}, month=2),
        ])
    return CronTrigger(**kw)


def _when_of(meta: typing.Dict) -> str:
    """The schedule a reminder has now, in the form _parse_trigger reads."""
    kw = meta.get("trigger_kwargs", {})
    if meta.get("trigger_type") == "date":
        return str(kw["run_date"])
    # Only the parts the repetition uses are looked at; the date is a stand-in.
    return (
        f"2000-{int(kw.get('month', 1)):02d}-{int(kw.get('day', 1)):02d} "
        f"{int(kw.get('hour', 0)):02d}:{int(kw.get('minute', 0)):02d}"
    )


def _infer_repetition(meta: typing.Dict) -> None:
    """Fill in repeat/days/every for a reminder saved before they were kept."""
    if meta.get("repeat") or meta.get("trigger_type") not in ("cron", "interval"):
        return
    kw = meta.get("trigger_kwargs", {})
    if meta["trigger_type"] == "interval":
        meta["repeat"] = "hours" if "hours" in kw else "minutes"
        meta["every"] = int(kw.get("hours") or kw.get("minutes") or 1)
        return
    week = str(kw.get("day_of_week", ""))
    if "month" in kw:
        meta["repeat"] = "yearly"
    elif "day" in kw:
        meta["repeat"] = "monthly"
    elif week == "mon-fri":
        meta["repeat"] = "weekdays"
    elif week == "sat,sun":
        meta["repeat"] = "weekends"
    elif week:
        meta["repeat"], meta["days"] = "weekly", week
    else:
        meta["repeat"] = "daily"


def _reminder_needs_confirm(args: typing.Dict[str, typing.Any]) -> bool:
    action = str(args.get("action", "")).strip().lower()
    if action in ("edit", "cancel"):
        # "Undo" takes either back, so they ask only where that is no answer: a
        # timer given another command to run, or a turn whose orders may have come
        # from something it read, or that nobody is watching.
        if action == "edit" and str(args.get("new_action_job") or "").strip():
            return True
        from helpers import turn_context

        return turn_context.untrusted_read() or not turn_context.user_present()
    if action != "run":
        return False
    service = ServiceRegistry.get_service_instance("scheduler")
    return service is not None and service.run_needs_confirm(str(args.get("id_or_text", "")))


# The actions the web page asks about before a button press (helpers/web_app.py).
_reminder_needs_confirm.gate_words = ("run",)  # type: ignore[attr-defined]


@register_service(
    module_name="scheduler",
    requires=_scheduler_requirement(),
)
class Scheduler:
    def __init__(self) -> None:
        from apscheduler.schedulers.background import BackgroundScheduler

        # APScheduler's default drops anything more than a second late, silently.
        # A timer the PC slept through still has to be told.
        self._sched = BackgroundScheduler(
            daemon=True, job_defaults={"misfire_grace_time": None, "coalesce": True},
        )
        self._reminders: typing.Dict[str, typing.Dict] = {}
        # (meta, due_datetime) — the whole meta, not a rendered label: the
        # action lives in it, and the old 3-tuple threw it away before anything
        # could run it.
        self._missed: typing.List[typing.Tuple[typing.Dict, datetime]] = []
        self._load_and_restore()
        self._sched.start()
        for reminder_id in list(self._reminders):
            self._note_due(reminder_id)
        if self._missed:
            import threading
            missed = list(self._missed)
            def _fire_missed():
                import time
                time.sleep(2.0)
                for meta, due in missed:
                    self._fire_missed_reminder(meta, due)
            threading.Thread(target=_fire_missed, daemon=True, name="scheduler-missed").start()

    def wake(self) -> None:
        """Have APScheduler look at the clock again (bootstrap calls this every
        minute). Its wait does not count time the PC spent asleep, so without
        this a timer fires late by however long that was."""
        self._sched.wakeup()

    def reminders_snapshot(self) -> typing.Dict[str, typing.Any]:
        """Scheduled timers as data, for the reminders panel.

        Not a job: manage_reminders writes a sentence per timer, and a countdown
        that ticks needs the fire time as a number.
        """
        rows = []
        for job in self._sched.get_jobs():
            meta = self._reminders.get(job.id, {})
            next_run = job.next_run_time
            action = meta.get("action") or {}
            rows.append({
                "id": job.id,
                "text": meta.get("text", ""),
                "action_job": action.get("job", ""),
                "action_args": action.get("args") or {},
                "when_str": meta.get("when_str", ""),
                "repeating": meta.get("trigger_type") in ("cron", "interval"),
                "next_run": next_run.isoformat() if next_run else None,
            })
        rows.sort(key=lambda row: row["next_run"] or "")
        return {"reminders": rows}

    # ------------------------------------------------------------------ jobs

    @capture_response
    @method_job(confirms=lambda a: bool(a.get("action_job")))
    @edition.on_panel(reword=(("survive restarts and fire out loud.", "survive a restart."),))
    def add_reminder(
        self,
        when: str,
        text: str = "",
        action_job: str = "",
        action_args: typing.Optional[dict] = None,
        repeat: typing.Literal["", "daily", "weekdays", "weekends", "weekly", "monthly", "yearly", "minutes", "hours"] = "",
        days: str = "",
        every: int = 1,
    ) -> str:
        """
        [TIMER JOB] Sets a timer, alarm, reminder or recurring notification. This is the
        only timer in Wony — use it for every "in N seconds/minutes/hours", every alarm,
        and every "do X later" request. Timers survive restarts and fire out loud.

        A timer can announce a message, run another job, or both.

        Args:
            when (str): When to fire, in natural language: "in 10 seconds",
                        "in 30 minutes", "at 3pm", "tomorrow at 9am". When it repeats
                        this is only the time of day ("8am"), or for weekly, monthly
                        and yearly the first day it falls on ("Monday at 10am",
                        "the 15th at 9am", "March 3rd at 9am"). (required)
            text (str): Message to announce when it fires. Optional if action_job is set.
            action_job (str): Name of another job to run when it fires (e.g. "control_home_device",
                              "play_songs"). Use the job's exact registered name. Optional.
            action_args (dict): Keyword arguments for action_job, exactly as that job declares them
                                (e.g. {"target": "kitchen light", "action": "on"}). Optional.
            repeat (str): Leave empty for a one-off. "daily", "weekdays", "weekends",
                        "weekly", "monthly" or "yearly" repeat at the time in `when`;
                        "minutes" or "hours" repeat every `every` of them.
            days (str): For "weekly": which days, e.g. "Monday and Thursday".
                        Default: the day named in `when`.
            every (int): With repeat "minutes" or "hours": how many between each. Default 1.

        Returns:
            str: Confirmation with the scheduled time, or an error message.
        """
        when, repeat, days, every = _read_repeat_phrase(when, repeat, days, every)
        if not when and repeat not in ("minutes", "hours"):
            return "Error: 'when' is required."
        if not text and not action_job:
            return "Error: Provide at least 'text' (message to announce) or 'action_job' (job to run)."

        # Normalize action_args: model may pass a JSON string
        if isinstance(action_args, str):
            try:
                action_args = json.loads(action_args)
            except Exception:
                action_args = {}
        if action_args is None:
            action_args = {}

        # Validate and resolve action_job
        action: typing.Optional[typing.Dict] = None
        if action_job:
            from helpers.agent import _resolve_job_name
            from helpers.tools import validate_args
            jobs = ServiceRegistry.get_all_jobs()
            resolved = _resolve_job_name(action_job, jobs)
            if resolved is None:
                return f"Error: Unknown action job '{action_job}'. Ask what Wony can do to see them."
            invalid = validate_args(jobs[resolved], action_args)
            if invalid is not None:
                return invalid
            action = {"job": resolved, "args": action_args}

        reminder_id = str(uuid.uuid4())[:8]
        meta, shown = self._schedule(
            reminder_id, when or "", repeat, days, max(int(every or 1), 1), text, action
        )
        if meta is None:
            return shown

        kind = "Timer" if meta["trigger_type"] == "date" else "Reminder"
        from helpers import undo

        undo.push(f"setting {_label(meta)}", lambda: self._cancel_reminder(reminder_id))
        return f"{kind} set: {_label(meta)} — {shown} (id: {reminder_id})"

    def _schedule(
        self, rid: str, when: str, repeat: str, days: str, every: int, text: str,
        action: typing.Optional[typing.Dict], when_label: str = "",
    ) -> typing.Tuple[typing.Optional[typing.Dict], str]:
        """Put a timer on the scheduler and remember it. Returns (meta, how it
        reads back), or (None, the error sentence)."""
        trigger_type, trigger_kw, error = _parse_trigger(when, repeat, days, every)
        if error:
            return None, f"Error: {error}"

        def _fire() -> None:
            self._fire_reminder(rid, text)

        try:
            if trigger_type == "date":
                run_date = trigger_kw["run_date"]
                self._sched.add_job(_fire, "date", run_date=run_date, id=rid, replace_existing=True)
                shown = _describe(run_date)
                persist = {"run_date": run_date.isoformat()}
            elif trigger_type == "cron":
                self._sched.add_job(_fire, _cron_trigger(trigger_kw), id=rid, replace_existing=True)
                shown = _repeat_text(repeat, trigger_kw, every)
                persist = trigger_kw
            else:
                # The first firing is kept with it: without that, every restart
                # begins the count again, and "every 5 hours" may never come.
                first = datetime.now() + timedelta(**trigger_kw)
                persist = {**trigger_kw, "start_date": first.isoformat(timespec="seconds")}
                self._sched.add_job(_fire, "interval", id=rid, replace_existing=True, **persist)
                shown = _repeat_text(repeat, trigger_kw, every)
        except Exception as e:
            return None, f"Error scheduling reminder: {e}"

        meta = {
            "id": rid,
            "text": text,
            "when_str": shown if repeat else (when_label or when),
            "trigger_type": trigger_type,
            "trigger_kwargs": persist,
            "action": action,
            "repeat": repeat,
            "days": trigger_kw.get("day_of_week", "") if repeat == "weekly" else "",
            "every": every,
        }
        self._reminders[rid] = meta
        self._note_due(rid)
        return meta, shown

    @capture_response
    @method_job(confirms=_reminder_needs_confirm)
    def manage_reminders(
        self,
        action: typing.Literal["list", "edit", "cancel", "run", "snooze"] = "list",
        id_or_text: str = "",
        new_when: str = "",
        new_text: str = "",
        new_action_job: str = "",
        new_action_args: typing.Optional[dict] = None,
        new_repeat: typing.Literal["", "daily", "weekdays", "weekends", "weekly", "monthly", "yearly", "minutes", "hours"] = "",
        new_days: str = "",
        new_every: int = 0,
    ) -> str:
        """
        [TIMER JOB] Lists the running timers, alarms and reminders, changes one,
        cancels one, runs a reminder's action now, or snoozes one that just went
        off. Use this for "how long is left", "make it 10 minutes instead", "forget
        that timer", "remind me again in an hour" and a "yes" to a missed one.
        Setting a new one is add_reminder.

        Args:
            action (str): "list" (the default), "edit", "cancel", "run" or "snooze".
            id_or_text (str): Which timer — its 8-character id, part of its message,
                or "all" to cancel everything. (required for edit and cancel) For
                snooze, part of its message; empty means the last one that went off.
            new_when (str): New time, as add_reminder reads `when`, e.g. "tomorrow at 9am".
                For snooze, default "in 10 minutes".
            new_text (str): New message to announce.
            new_action_job (str): New job to run when it fires.
            new_action_args (dict): Keyword arguments for new_action_job.
            new_repeat (str): New repetition, as add_reminder reads `repeat`.
            new_days (str): New days for a weekly one.
            new_every (int): New gap for minutes or hours.

        Returns:
            str: The list of timers, or confirmation of the change.
        """
        wanted = (action or "list").strip().lower()
        if wanted == "edit":
            return self._edit_reminder(
                id_or_text, new_when, new_text, new_action_job, new_action_args,
                new_repeat, new_days, int(new_every or 0),
            )
        if wanted == "cancel":
            return self._cancel_reminder(id_or_text)
        if wanted == "run":
            return self._run_now(id_or_text)
        if wanted == "snooze":
            return self._snooze(id_or_text, new_when or "in 10 minutes")
        if wanted != "list":
            return f"Unknown action '{action}'. Use list, edit, cancel, run or snooze."

        jobs = self._sched.get_jobs()
        missed = [
            f"  [{meta['id']}] {_label(meta)} — missed, waiting for your yes"
            for meta in self._waiting()
        ]
        if not jobs:
            return "\n".join(missed) if missed else "Nothing scheduled."

        lines = [f"{len(jobs)} active:"]
        for job in jobs:
            meta = self._reminders.get(job.id, {"id": job.id})
            next_run = job.next_run_time
            # next_run_time is tz-aware; _describe compares against naive local now.
            next_str = _describe(next_run.replace(tzinfo=None)) if next_run else "recurring"
            # For a one-off, when_str is just a wordier form of next_str.
            recurrence = (
                f" ({meta['when_str']})"
                if meta.get("trigger_type") in ("cron", "interval") and meta.get("when_str")
                else ""
            )
            lines.append(f"  [{job.id}] {_label(meta)} — next: {next_str}{recurrence}")
        return "\n".join(lines + missed)

    def _snooze(self, which: str, when: str) -> str:
        """Say a reminder that already went off once more, later. `which` is its
        notification's number (the page's button), part of its message, or empty
        for the latest."""
        from helpers.memory_db import acknowledge_notification, all_notifications

        needle = which.strip().lower()
        for note in all_notifications(include_acknowledged=True, limit=200):
            said = _SAID_REMINDER.match(note["text"])
            if note["source"] != "scheduler" or note["kind"] != "reminder" or not said:
                continue
            text = said.group(1)
            if needle and needle != str(note["id"]) and needle not in text.lower():
                continue
            reminder_id = str(uuid.uuid4())[:8]
            meta, shown = self._schedule(reminder_id, when, "", "", 1, text, None)
            if meta is None:
                return shown
            acknowledge_notification(note["id"])
            undo.push(f"snoozing {_label(meta)}", lambda: self._cancel_reminder(reminder_id))
            return f"Snoozed: {_label(meta)} — {shown} (id: {reminder_id})"
        return "No reminder has gone off that I can snooze."

    def _edit_reminder(
        self, id_or_text: str = "", new_when: str = "", new_text: str = "",
        new_action_job: str = "", new_action_args: typing.Optional[dict] = None,
        new_repeat: str = "", new_days: str = "", new_every: int = 0,
    ) -> str:
        if not id_or_text:
            return "Error: Provide reminder id or text to identify it."
        if not any((new_when, new_text, new_action_job, new_repeat, new_days, new_every)):
            return "Error: Provide at least new_when, new_text, new_action_job or a new repetition."

        # Resolve the reminder
        if id_or_text in self._reminders:
            matches = [id_or_text]
        else:
            needle = id_or_text.lower()
            matches = [
                r_id for r_id, meta in self._reminders.items()
                if needle in meta.get("text", "").lower() or needle in meta.get("when_str", "").lower()
            ]
        if not matches:
            return f"No reminder found matching '{id_or_text}'."
        if len(matches) > 1:
            listed = "; ".join(
                f"[{r_id}] {_label(self._reminders[r_id])} ({self._reminders[r_id].get('when_str', '')})"
                for r_id in matches
            )
            return f"Several match '{id_or_text}': {listed}. Which one? Give its id."
        rid = matches[0]

        meta = self._reminders[rid]
        before = dict(meta)
        text = new_text.strip() if new_text else meta.get("text", "")

        # Resolve updated action
        if new_action_job:
            if isinstance(new_action_args, str):
                try:
                    new_action_args = json.loads(new_action_args)
                except Exception:
                    new_action_args = {}
            from helpers.agent import _resolve_job_name
            from helpers.tools import validate_args
            jobs = ServiceRegistry.get_all_jobs()
            resolved = _resolve_job_name(new_action_job, jobs)
            if resolved is None:
                return f"Error: Unknown action job '{new_action_job}'."
            new_action_args = new_action_args or {}
            invalid = validate_args(jobs[resolved], new_action_args)
            if invalid is not None:
                return invalid
            action: typing.Optional[typing.Dict] = {"job": resolved, "args": new_action_args}
        else:
            action = meta.get("action")

        # Anything not changed stays as it was. A "when" alone on a repeating
        # reminder moves its time of day; it does not make it a one-off.
        new_when, new_repeat, new_days, new_every = _read_repeat_phrase(
            new_when, new_repeat, new_days, new_every
        )
        repeat = new_repeat or meta.get("repeat", "")
        when = new_when or _when_of(meta)
        days = new_days or meta.get("days", "")
        every = new_every or int(meta.get("every", 1) or 1)

        try:
            self._sched.remove_job(rid)
        except Exception:
            pass
        # A one-off keeps the words it was set with unless it is given new ones.
        kept = "" if new_when else meta.get("when_str", "")
        new_meta, shown = self._schedule(rid, when, repeat, days, every, text, action, kept)
        if new_meta is None:
            # Put the old schedule back rather than leave the timer gone.
            self._schedule(
                rid, _when_of(meta), meta.get("repeat", ""), meta.get("days", ""),
                int(meta.get("every", 1) or 1), meta.get("text", ""), meta.get("action"),
                meta.get("when_str", ""),
            )
            return shown
        undo.push(f"changing {_label(before)}", lambda: self._put_back([before]))
        return f"[{rid}] updated: {_label(new_meta)} — {shown}"

    def _cancel_reminder(self, id_or_text: str = "") -> str:
        if not id_or_text:
            return "Error: Provide an id, some of the text, or 'all'."

        needle = id_or_text.lower().strip()
        if needle in ("all", "everything", "all timers", "all reminders"):
            to_cancel = list(self._reminders)
        elif id_or_text in self._reminders:
            to_cancel = [id_or_text]
        else:
            to_cancel = [
                rid for rid, meta in self._reminders.items()
                if needle in meta.get("text", "").lower()
                or needle in meta.get("when_str", "").lower()
                or needle in (meta.get("action") or {}).get("job", "").lower()
            ]

        if not to_cancel:
            return f"Nothing scheduled matching '{id_or_text}'."

        cancelled, removed = [], []
        for rid in to_cancel:
            try:
                self._sched.remove_job(rid)
            except Exception:
                pass
            meta = self._reminders.pop(rid, None)
            if meta is not None:
                removed.append(meta)
            cancelled.append(_label(meta or {"id": rid}))
            try:
                from helpers.memory_db import delete_reminder
                delete_reminder(rid)
            except Exception:
                pass

        if removed:
            undo.push(f"cancelling {', '.join(cancelled)}", lambda: self._put_back(removed))
        return f"Cancelled: {', '.join(cancelled)}."

    def _put_back(self, metas: typing.List[typing.Dict]) -> str:
        """Timers as they were before a change, for "undo"."""
        lost = []
        for meta in metas:
            reminder_id = meta["id"]
            if meta.get("missed"):
                # Waiting for a yes, not scheduled.
                self._reminders[reminder_id] = dict(meta)
                try:
                    from helpers.memory_db import save_reminder
                    save_reminder(meta)
                except Exception as e:
                    logger.log_error(str(e), "scheduler.put_back")
                continue
            restored, _ = self._schedule(
                reminder_id, _when_of(meta), meta.get("repeat", ""), meta.get("days", ""),
                int(meta.get("every", 1) or 1), meta.get("text", ""), meta.get("action"),
                meta.get("when_str", ""),
            )
            if restored is None:
                lost.append(_label(meta))
        return f"Too late for {', '.join(lost)}: its time has passed." if lost else ""

    # ------------------------------------------------------------------ internal

    def _fire_reminder(self, reminder_id: str, text: str) -> None:
        meta = self._reminders.get(reminder_id, {})
        due = meta.get("due")
        if due and (datetime.now() - datetime.fromisoformat(due)).total_seconds() > _LATE_SECONDS:
            self._fire_missed_reminder(meta, datetime.fromisoformat(due))
            if meta.get("trigger_type") != "date":
                self._note_due(reminder_id)
            return
        action = meta.get("action")
        if text:
            msg = f"Reminder: {text}"
            notify(msg, kind="reminder", source="scheduler")
            logger.log_system_event("reminder_fired", msg)
        if action:
            self._run_action(action)
        if meta.get("trigger_type") == "date":
            self._forget_reminder(reminder_id)
        else:
            self._note_due(reminder_id)

    def _note_due(self, reminder_id: str) -> None:
        """Remember when a timer is next due, so a start-up can tell that it
        came due while Wony was not running. Asked of the trigger, not the job:
        the job's own next time is only moved on after it has fired."""
        meta = self._reminders.get(reminder_id)
        job = self._sched.get_job(reminder_id)
        if meta is None or job is None:
            return
        zone = getattr(job.trigger, "timezone", None)
        now = datetime.now(zone) if zone else datetime.now().astimezone()
        due = job.trigger.get_next_fire_time(None, now)
        if due is None:
            return
        meta["due"] = due.replace(tzinfo=None).isoformat(timespec="seconds")
        try:
            from helpers.memory_db import save_reminder
            save_reminder(meta)
        except Exception as e:
            logger.log_error(str(e), "scheduler.note_due")

    def _fire_missed_reminder(self, meta: typing.Dict, due: datetime) -> None:
        """Announce a timer that came due while Wony was not running.

        A recent one still runs its action; a stale one only asks, because
        silently running "lights off" ten hours late is worse than dropping it.
        A repeating one carries on as scheduled afterwards.
        """
        reminder_id = meta.get("id", "")
        due_str = due.strftime("%H:%M %d %b")
        action = meta.get("action")
        late_minutes = (datetime.now() - due).total_seconds() / 60

        if action and late_minutes <= _MISSED_ACTION_GRACE_MINUTES:
            msg = f"Reminder (missed, was due {due_str}): {_label(meta)}"
            notify(msg, kind="reminder", source="scheduler")
            logger.log_system_event("reminder_fired_missed", msg)
            self._run_action(action)
        elif action:
            msg = (
                f"I missed {_label(meta)} — it was due at {due_str}. "
                "Want me to do it now?"
            )
            notify(
                msg, kind="reminder", source="scheduler",
                context=(
                    f"Missed action, not run: job {action.get('job')} with "
                    f"{json.dumps(action.get('args') or {})}. If the user says yes, call "
                    f"manage_reminders(action='run', id_or_text='{reminder_id}'); if no, "
                    "action='cancel' with the same id."
                ),
            )
            logger.log_system_event("reminder_missed_stale", msg)
            if meta.get("trigger_type") == "date":
                # Kept, unscheduled, so a "yes" still has something to run.
                meta["missed"] = datetime.now().isoformat(timespec="seconds")
                try:
                    from helpers.memory_db import save_reminder
                    save_reminder(meta)
                except Exception as e:
                    logger.log_error(str(e), "scheduler.keep_missed")
                return
        else:
            msg = f"Reminder (missed, was due {due_str}): {_label(meta)}"
            notify(msg, kind="reminder", source="scheduler")
            logger.log_system_event("reminder_fired_missed", msg)

        if meta.get("trigger_type") == "date":
            self._forget_reminder(reminder_id)

    def _waiting(self) -> typing.List[typing.Dict]:
        """Missed one-offs still waiting for a yes or a no. Past a day they are
        dropped: nobody means yes to something that old."""
        waiting = []
        for reminder_id, meta in list(self._reminders.items()):
            missed = meta.get("missed")
            if not missed:
                continue
            if datetime.now() - datetime.fromisoformat(missed) > timedelta(hours=_MISSED_KEEP_HOURS):
                self._forget_reminder(reminder_id)
            else:
                waiting.append(meta)
        return waiting

    def _find(self, id_or_text: str) -> typing.Optional[str]:
        if id_or_text in self._reminders:
            return id_or_text
        needle = id_or_text.lower().strip()
        for reminder_id, meta in self._reminders.items():
            job = (meta.get("action") or {}).get("job", "")
            if needle and any(
                needle in str(value).lower()
                for value in (meta.get("text", ""), meta.get("when_str", ""), job)
            ):
                return reminder_id
        return None

    def run_needs_confirm(self, id_or_text: str) -> bool:
        """Running a reminder's action now skips that job's own gate, so ask
        here whenever the job would have."""
        from helpers import confirm

        rid = self._find(id_or_text)
        action = self._reminders.get(rid, {}).get("action") if rid else None
        return bool(action) and confirm.needed(action.get("job", ""), action.get("args") or {})

    def _run_now(self, id_or_text: str) -> str:
        if not id_or_text:
            return "Error: Which one? Give its id or some of the text."
        rid = self._find(id_or_text)
        if rid is None:
            return f"Nothing scheduled matching '{id_or_text}'."
        meta = self._reminders[rid]
        action = meta.get("action")
        if not action:
            return f"{_label(meta)} only announces something; there is nothing to run."

        from helpers.agent import _resolve_job_name
        from helpers.decorators import is_agent_active, set_agent_active

        jobs = ServiceRegistry.get_all_jobs()
        resolved = _resolve_job_name(action.get("job", ""), jobs)
        if resolved is None:
            return f"Error: Unknown action job '{action.get('job')}'."

        # Already inside a turn, which holds agent_lock: _run_action would wait
        # on it for ever. Active, so only this job's answer is spoken.
        previous = is_agent_active()
        set_agent_active(True)
        try:
            result = jobs[resolved](**(action.get("args") or {}))
        finally:
            set_agent_active(previous)

        if meta.get("trigger_type") == "date":
            try:
                self._sched.remove_job(rid)
            except Exception:
                pass
            self._forget_reminder(rid)
        return str(result or f"Ran {resolved}.")

    def _forget_reminder(self, reminder_id: str) -> None:
        self._reminders.pop(reminder_id, None)
        try:
            from helpers.memory_db import delete_reminder
            delete_reminder(reminder_id)
        except Exception:
            pass

    def _run_action(self, action: typing.Dict) -> None:
        from helpers.agent import _resolve_job_name
        from helpers.decorators import agent_lock

        jobs = ServiceRegistry.get_all_jobs()
        resolved = _resolve_job_name(action.get("job", ""), jobs)
        if resolved is None:
            err = f"unknown job '{action.get('job')}'"
            logger.log_error(err, "scheduler.run_action")
            notify(f"Could not run scheduled action: {err}.", kind="error", source="scheduler")
            return
        args = action.get("args") or {}
        if resolved == "routine" and args.get("action", "run") == "run":
            self._run_routine(str(args.get("name") or ""))
            return

        from helpers.decorators import is_agent_active, set_agent_active

        # A timer firing mid-turn would otherwise write into the running agent's
        # tool-outcome ledger and be silenced by its _agent_active suppression.
        # Waiting for the turn to end costs a few seconds and keeps both honest.
        with agent_lock:
            # Active, so the job does not speak for itself: notify() below says it
            # once, and also reaches the bell and Telegram.
            previous = is_agent_active()
            set_agent_active(True)
            try:
                result = jobs[resolved](**args)
            except Exception as e:
                logger.log_error(str(e), f"scheduler.run_action.{resolved}")
                notify(f"Scheduled action failed: {e}", kind="error", source="scheduler")
                return
            finally:
                set_agent_active(previous)
        if result:
            from helpers import private_data
            from helpers.untrusted import unfence

            text, private = str(result), private_data.withheld(resolved)
            # Mail and events the user keeps from the AI only go to the user,
            # who has no use for the fences around them.
            notify(unfence(text) if private else text, kind="reminder", source="scheduler", private=private)

    def _run_routine(self, name: str) -> None:
        """A routine is steps for the model, not a job, so a timer runs it as a
        turn of its own — nobody present, like a trigger."""
        from modules import routines
        from helpers.turn import run_turn

        steps = routines.instructions(name)
        if steps is None:
            notify(f"Could not run the '{name}' routine: it no longer exists.", kind="error", source="scheduler")
            return
        result = run_turn(f"[Scheduled. Nobody asked just now.] {steps}", from_user=False)
        # A notice joins the history whole, so one that shows mail or events
        # the user keeps from the AI stays out of it.
        notify(
            result.text or f"Ran the '{name}' routine.",
            kind="reminder",
            source="scheduler",
            private=any(call.get("private") for call in result.calls),
        )

    def _load_and_restore(self) -> None:
        try:
            from helpers.memory_db import all_reminders
            stored = all_reminders()
        except Exception:
            return

        now = datetime.now()
        for meta in stored:
            reminder_id = meta["id"]
            if meta.get("missed"):
                # Already told; waiting for the user, not for the clock.
                self._reminders[reminder_id] = meta
                continue
            trigger_type = meta.get("trigger_type")
            trigger_kw = dict(meta.get("trigger_kwargs", {}))
            text = meta.get("text", "")
            _infer_repetition(meta)

            def _make_fire(rid: str = reminder_id, msg: str = text):
                def _fire():
                    self._fire_reminder(rid, msg)
                return _fire

            try:
                if trigger_type == "date":
                    run_date = datetime.fromisoformat(trigger_kw["run_date"])
                    if run_date <= now:
                        # Keep the row and the meta until it has actually fired
                        # — deleting here destroyed the action before anything
                        # could run it.
                        self._reminders[reminder_id] = meta
                        self._missed.append((meta, run_date))
                        continue
                    self._sched.add_job(
                        _make_fire(), "date", run_date=run_date,
                        id=reminder_id, replace_existing=True,
                    )
                elif trigger_type == "cron":
                    self._sched.add_job(
                        _make_fire(), _cron_trigger(trigger_kw), id=reminder_id,
                        replace_existing=True,
                    )
                elif trigger_type == "interval":
                    kw = {k: v if k == "start_date" else int(v) for k, v in trigger_kw.items()}
                    self._sched.add_job(
                        _make_fire(), "interval", id=reminder_id,
                        replace_existing=True, **kw,
                    )
                else:
                    continue
                self._reminders[reminder_id] = meta
                due = meta.get("due")
                if trigger_type != "date" and due and datetime.fromisoformat(due) <= now:
                    # A repeating timer came due while Wony was off; say so once.
                    self._missed.append((meta, datetime.fromisoformat(due)))
            except Exception as e:
                logger.log_error(str(e), f"scheduler.restore_reminder.{reminder_id}")
