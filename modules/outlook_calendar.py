import typing

from helpers.core.decorators import capture_response
from helpers.core.registry import method_job, register_service
from helpers.core.requirements import Requirement
from helpers.providers import calendar_core
from helpers.providers.calendar_core import CalendarCore
from helpers.providers.calendar_microsoft import GraphCalendar


@register_service(
    module_name="outlook_calendar",
    requires=Requirement(
        pip_modules=["msal"],
        setup_hint="Open Settings → Accounts and add a Microsoft account.",
    ),
)
class OutlookCalendar:
    """Outlook Calendar: the jobs only. The logic is helpers/providers/calendar_core.py, shared
    with Google Calendar; what talks to Microsoft is helpers/providers/calendar_microsoft.py."""

    def __init__(self):
        self.core = CalendarCore(GraphCalendar(), "outlook_calendar")

    @capture_response
    @method_job
    def find_outlook_events(
        self,
        query: str = "",
        date: str = "",
        start_date: str = "",
        end_date: str = "",
        days_back: int = 0,
        hours_ahead: int = 0,
        calendar_name: str = "",
        limit: int = 0,
        account: str = "",
    ) -> str:
        """
        [OUTLOOK CALENDAR JOB] Finds events on the user's Outlook calendar. This is the single
        tool for every kind of lookup there — what's coming up, what's next, a specific day, a
        date range, the past, a keyword search, or a named calendar. With no arguments it
        returns the upcoming events in the look-ahead window.

        Args:
            query (str): Words in the event's name, notes, place or guests.
            date (str): A single day: YYYY-MM-DD, or 'today', 'tomorrow', 'yesterday'.
            start_date (str): Start of a date range. Pairs with end_date.
            end_date (str): End of a date range (defaults to a week after start_date).
            days_back (int): Look this many days into the past instead of ahead.
            hours_ahead (int): Look-ahead window in hours (defaults to 24).
            calendar_name (str): Restrict to a named calendar, e.g. 'work', 'family'.
            limit (int): Max events to return. Use 1 for "what's my next event".
            account (str): Microsoft account to use (default: every Microsoft account).

        Returns:
            str: Matching events with time, title and details.
        """
        return self.core.find(
            query=query, date=date, start_date=start_date, end_date=end_date, days_back=days_back,
            hours_ahead=hours_ahead, calendar_name=calendar_name, limit=limit, account=account,
        )

    @capture_response
    @method_job
    def list_outlook_calendars(self, account: str = "") -> str:
        """
        [OUTLOOK CALENDAR JOB] Lists the calendars of a Microsoft account.

        Args:
            account (str): Microsoft account to use (default: the default one).

        Returns:
            str: All calendars with their names and IDs.
        """
        return self.core.list_calendars(account)

    @capture_response
    @method_job
    def check_outlook_free_time(
        self,
        date_str: str = "",
        start_time: str = "",
        end_time: str = "",
        min_minutes: int = 30,
    ) -> str:
        """
        [OUTLOOK CALENDAR JOB] Checks free time across every connected calendar, Outlook and
        Google. Given a start and end time it answers whether that exact window is free; with
        no times it lists the open gaps in the working day.

        Args:
            date_str (str): The day to check (default: today).
            start_time (str): Start of the window to check, e.g. '14:00', '2pm'.
            end_time (str): End of the window to check, e.g. '15:00', '3pm'.
            min_minutes (int): When listing gaps, the shortest one worth reporting (default 30).

        Returns:
            str: Busy/free for the window, or the free slots in the day.
        """
        return calendar_core.free_time(date_str, start_time, end_time, min_minutes)

    @capture_response
    @method_job(confirms=True)
    def manage_outlook_event(
        self,
        action: typing.Literal["create", "edit", "delete", "respond"] = "create",
        title: str = "",
        query: str = "",
        date: str = "",
        start_time: str = "",
        end_time: str = "",
        description: str = "",
        location: str = "",
        attendees: str = "",
        remove_attendees: str = "",
        add_teams_link: bool = False,
        calendar_name: str = "",
        account: str = "",
        repeat: typing.Literal["", "daily", "weekdays", "weekly", "monthly", "yearly"] = "",
        repeat_until: str = "",
        response: typing.Literal["", "accept", "decline", "maybe"] = "",
    ) -> str:
        """
        [OUTLOOK CALENDAR JOB] Creates an Outlook calendar event (once or repeating), changes
        one, deletes one, or answers an invitation — and can invite people and add a Teams
        meeting link, which sends them the invitation. Editing, deleting and answering find
        the event by `query` and/or `date`, and refuse to guess when more than one matches.

        Args:
            action (str): "create" (the default), "edit", "delete" or "respond"
                (accept, decline or maybe an invitation).
            title (str): Event title. (required when creating; when editing, the new title)
            query (str): Which event to change — its title or a search query.
                (provide query or date when editing or deleting)
            date (str): The event's date, e.g. "today", "tomorrow", "2025-03-15".
                When creating this is when it happens; when editing it both narrows
                the search and becomes the new date.
            start_time (str): Start time, e.g. "2pm", "14:00", "9:30am".
            end_time (str): End time. Defaults to an hour after the start.
            description (str): Description or notes for the event.
            location (str): Location or meeting link.
            attendees (str): People to invite, by email address, separated by commas.
                When editing, they are added.
            remove_attendees (str): When editing, people to take off the invitation.
            add_teams_link (bool): Give the event a Microsoft Teams link, where the
                calendar allows it.
            calendar_name (str): Which calendar to use (default: the main one).
            account (str): Microsoft account to use (default: the default one).
            repeat (str): When creating, how often it happens again.
            repeat_until (str): When creating a repeating event, the last day it
                happens, e.g. "2026-12-31" (default: it never ends).
            response (str): For "respond": "accept", "decline" or "maybe".

        Returns:
            str: Confirmation of what changed, or an error message.
        """
        return self.core.manage(
            action=action, title=title, query=query, date=date, start_time=start_time,
            end_time=end_time, description=description, location=location, attendees=attendees,
            remove_attendees=remove_attendees, add_meet_link=add_teams_link,
            calendar_name=calendar_name, account=account, repeat=repeat,
            repeat_until=repeat_until, response=response,
        )
