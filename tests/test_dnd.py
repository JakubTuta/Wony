"""Do not disturb, with a made-up calendar."""
import os
import unittest
from datetime import datetime, timedelta
from unittest import mock

from helpers import dnd, memory_db
from tests import pc_only

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _event(title: str, starts: int, ends: int, **more) -> dict:
    """An event `starts` and `ends` minutes from now."""
    now = datetime.now().astimezone()
    return {
        "id": title, "title": title, "start": (now + timedelta(minutes=starts)).isoformat(),
        "end": (now + timedelta(minutes=ends)).isoformat(), "all_day": False, "declined": False,
        "busy": True, "meeting": True, **more,
    }


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.config import Config

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
        memory_db.wipe_all()
        self.addCleanup(memory_db.wipe_all)
        self.addCleanup(Config.load, os.path.join(_REPO_ROOT, "config.example.yaml"))
        dnd._events, dnd._read_at = [], float("-inf")
        self.events: list = []

        self.spoken = self._patch("helpers.audio.Audio.notify")
        self.sent = self._patch("helpers.events.emit")
        self.quiet = self._patch("helpers.quiet.now", return_value=False)
        self._patch("helpers.calendar_core.services", return_value=[object()])
        self._patch(
            "helpers.calendar_core.agenda_all", side_effect=lambda days=1: {"events": list(self.events)}
        )

    def _patch(self, what: str, **how) -> mock.MagicMock:
        patch = mock.patch(what, **how)
        self.addCleanup(patch.stop)
        return patch.start()

    def during_meetings(self, *events: dict) -> None:
        from helpers.config import Config

        patch = mock.patch.object(
            Config, "get", side_effect=lambda key, default=None, _get=Config.get: (
                True if key == "assistant.dnd.during_meetings" else _get(key, default)
            )
        )
        self.addCleanup(patch.stop)
        patch.start()
        self.events[:] = events
        dnd._read_at = float("-inf")

    def bell(self) -> list:
        return [n["text"] for n in reversed(memory_db.all_notifications())]

    def of_type(self, kind: str) -> list:
        return [c.args[0] for c in self.sent.call_args_list if c.args[0].get("type") == kind]


class TestTheSwitch(_Case):
    def test_nothing_gets_out_while_it_is_on(self) -> None:
        from helpers.notify import notify

        dnd.switch(True)
        notify("New mail.", kind="alert")
        notify("Reminder: bins", kind="reminder", source="scheduler")

        self.spoken.assert_not_called()
        self.assertEqual(self.of_type("notification"), [])
        self.assertEqual(self.of_type("turn"), [])
        self.assertEqual(self.bell(), [])
        self.assertEqual(dnd.waiting(), 2)

    def test_switching_it_off_tells_everything_once(self) -> None:
        from helpers.notify import notify

        dnd.switch(True)
        notify("New mail.", kind="alert", source="trigger:new_email")
        notify("Reminder: bins", kind="reminder", source="scheduler")
        dnd.switch(False)

        self.assertEqual(self.bell(), ["New mail.", "Reminder: bins"])
        self.spoken.assert_called_once_with(["While you were busy:", "New mail.", "Reminder: bins"])
        self.assertTrue(all(n["held"] for n in self.of_type("notification")))
        (digest,) = self.of_type("digest")
        self.assertIn("New mail.", digest["text"])
        self.assertIn("Reminder: bins", digest["text"])
        self.assertNotIn("silent", digest)
        self.assertEqual(dnd.waiting(), 0)

        dnd.sync()
        self.assertEqual(len(self.bell()), 2)

    def test_the_bell_shows_when_it_happened(self) -> None:
        from helpers.notify import notify

        dnd.switch(True)
        earlier = datetime.now() - timedelta(hours=2)
        with mock.patch("helpers.dnd.datetime", wraps=datetime) as clock:
            clock.now.return_value = earlier
            notify("The washer is done.", kind="alert")
        dnd.switch(False)

        self.assertEqual(memory_db.all_notifications()[0]["ts"], earlier.isoformat(timespec="seconds"))

    def test_what_was_asked_for_just_now_is_not_held(self) -> None:
        from helpers.notify import notify

        dnd.switch(True)
        notify("Ann: 600 100 200", source="contacts", private=True, asked=True)

        self.assertEqual(self.bell(), ["Ann: 600 100 200"])
        self.assertEqual(dnd.waiting(), 0)

    def test_a_long_queue_is_not_all_read_out(self) -> None:
        from helpers.notify import notify

        dnd.switch(True)
        for n in range(8):
            notify(f"Thing {n}.")
        dnd.switch(False)

        said = self.spoken.call_args.args[0]
        self.assertEqual(said[-1], "And 3 more, in your notifications.")
        self.assertEqual(len(said), 7)
        self.assertEqual(len(self.bell()), 8)

    def test_quiet_hours_still_apply_afterwards(self) -> None:
        from helpers.notify import notify

        dnd.switch(True)
        notify("New mail.", kind="alert")
        notify("Reminder: bins", kind="reminder")
        self.quiet.return_value = True
        dnd.switch(False)

        self.spoken.assert_called_once_with(["While you were busy:", "Reminder: bins"])

    def test_a_question_answered_meanwhile_is_not_asked_again(self) -> None:
        from helpers import errands
        from helpers.conversation import Conversation
        from helpers.notify import notify

        Conversation.clear()
        errand =memory_db.add_approval(1, {"job": "a", "args": {}, "step": 0})
        answered = memory_db.add_approval(2, {"job": "b", "args": {}, "step": 0})
        dnd.switch(True)
        notify("May I send it?", kind="alert", source=f"errand-question:{errand}")
        notify("May I delete it?", kind="alert", source=f"errand-question:{answered}")
        notify("New mail.", kind="alert")
        memory_db.move_approval(answered, "pending", "refused")
        dnd.switch(False)

        # The open one goes last, so that "yes" answers it.
        self.assertEqual(self.bell(), ["New mail.", "May I send it?"])
        self.assertEqual(errands._last_question(Conversation.get_messages()), errand)


@pc_only
class TestDuringMeetings(_Case):
    def test_off_unless_switched_on(self) -> None:
        self.events[:] = [_event("Standup", -5, 25)]

        self.assertFalse(dnd.active())

    def test_a_meeting_that_is_on_counts(self) -> None:
        self.during_meetings(_event("Standup", -5, 25))

        self.assertTrue(dnd.active())
        self.assertEqual(dnd.snapshot()["meeting"]["title"], "Standup")

    def test_what_is_not_a_meeting(self) -> None:
        self.during_meetings(
            _event("Earlier", -60, -1),
            _event("Later", 1, 30),
            _event("Work", -120, 360, meeting=False),
            _event("Birthday", -5, 25, busy=False),
            _event("Holiday", -5, 25, all_day=True),
            _event("Not going", -5, 25, declined=True),
        )

        self.assertFalse(dnd.active())

    def test_what_waited_is_told_when_the_meeting_ends(self) -> None:
        from helpers.notify import notify

        self.during_meetings(_event("Standup", -5, 25))
        notify("Reminder: bins", kind="reminder")
        dnd.sync()
        self.assertEqual(self.bell(), [])

        self.during_meetings(_event("Standup", -35, -5))
        dnd.sync()
        self.assertEqual(self.bell(), ["Reminder: bins"])

    def test_switched_off_by_hand_until_the_next_meeting(self) -> None:
        self.during_meetings(_event("Standup", -5, 25))

        dnd.switch(False)
        self.assertFalse(dnd.active())

        self.during_meetings(_event("Standup", -5, 25), _event("Review", -1, 30))
        self.assertEqual(dnd.meeting().title, "Review")

    def test_taking_meeting_notes_counts(self) -> None:
        self.during_meetings()
        with mock.patch("helpers.meetings.recording", return_value={"id": 3, "seconds": 10}):
            self.assertTrue(dnd.active())
        self.assertFalse(dnd.active())

    def test_a_calendar_that_cannot_be_read_holds_nothing(self) -> None:
        from helpers.notify import notify

        self.during_meetings()
        with mock.patch("helpers.calendar_core.agenda_all", side_effect=RuntimeError("offline")):
            notify("New mail.", kind="alert")

        self.assertEqual(self.bell(), ["New mail."])


class TestWhatAMeetingIs(unittest.TestCase):
    def test_it_is_with_others(self) -> None:
        from helpers.calendar_core import Attendee, Event, is_meeting

        def event(**more) -> Event:
            return Event(id="1", title="x", start="", end="", **more)

        self.assertFalse(is_meeting(event()))
        self.assertFalse(is_meeting(event(attendees=[Attendee(email="room@x.com", resource=True)])))
        self.assertTrue(is_meeting(event(attendees=[Attendee(email="ann@x.com")])))
        # Invited by someone Outlook does not list among the guests.
        self.assertTrue(is_meeting(event(attendees=[Attendee(email="me@x.com", is_self=True)])))
        self.assertTrue(is_meeting(event(meeting_link="https://meet.google.com/abc")))


class TestThePhone(_Case):
    def test_one_message_not_one_each(self) -> None:
        from modules import telegram

        bot = mock.MagicMock()
        with mock.patch("helpers.registry.ServiceRegistry.get_service_instance", return_value=bot), \
                mock.patch("threading.Thread") as thread:
            telegram._forward({"type": "notification", "text": "New mail.", "held": True})
            thread.assert_not_called()
            telegram._forward({"type": "digest", "text": "While you were busy:\nNew mail."})

        self.assertEqual(thread.call_args.kwargs["args"], ("While you were busy:\nNew mail.",))


@pc_only
class TestTheWebPage(_Case):
    def test_the_two_switches(self) -> None:
        from fastapi.testclient import TestClient

        from helpers.web_app import build_app

        client = TestClient(build_app(), base_url="http://127.0.0.1:8123")
        applied = self._patch("helpers.settings.apply")

        self.assertFalse(client.get("/api/dnd").json()["active"])
        self.assertTrue(client.post("/api/dnd", json={"on": True}).json()["active"])
        self.assertFalse(client.post("/api/dnd", json={"on": False}).json()["active"])
        applied.assert_not_called()

        client.post("/api/dnd", json={"during_meetings": True})
        applied.assert_called_once_with({"assistant.dnd.during_meetings": True})


if __name__ == "__main__":
    unittest.main()
