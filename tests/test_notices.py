"""What Wony says without being asked is part of the conversation: a notice must reach
the history the next turn reads, not only the bell, speaker and phone.
"""
import threading
import unittest
from unittest import mock

from tests import fresh_database


class _NoticeTest(unittest.TestCase):
    """A throwaway database, no speaker, no log files, and every event caught."""

    def setUp(self) -> None:
        from helpers.core import events
        from helpers.memory.conversation import Conversation

        fresh_database(self.addCleanup)
        for patcher in (
            mock.patch("helpers.voice.audio.Audio"),
            mock.patch("helpers.core.logger.logger"),
            mock.patch("helpers.automation.triggers.logger"),
            mock.patch("helpers.memory.semantic.is_available", return_value=False),
            # Wide enough that nothing is trimmed, so no summary call is made.
            mock.patch.object(Conversation, "_max_turns", return_value=50),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        Conversation.clear()
        self.addCleanup(Conversation.clear)
        self.events = []
        events.subscribe(self.events.append)
        self.addCleanup(events.unsubscribe, self.events.append)

    def history(self):
        from helpers.memory.conversation import Conversation

        return Conversation.get_messages()


class TestTheNextTurnSeesIt(_NoticeTest):

    def test_a_browse_result_arrives_fenced(self) -> None:
        from helpers.ai import browser
        from modules import web

        def run_now(name, target, pass_stop_event=False, user_task=False):
            target(threading.Event())
            return True

        with mock.patch.object(browser, "available", return_value=True), \
                mock.patch.object(web, "_run_task", return_value="The battery is 5000 mAh."), \
                mock.patch("helpers.core.jobs.BackgroundJobs.is_running", return_value=False), \
                mock.patch("helpers.core.jobs.BackgroundJobs.start", side_effect=run_now):
            web._start_task("https://example.com", "find the battery size")

        _, assistant = self.history()
        self.assertIn("5000 mAh", assistant["content"])
        self.assertIn('<<<untrusted source="browse"', assistant["content"])

    def test_a_job_that_notifies_mid_turn_does_not_wait_for_its_own_turn(self) -> None:
        from helpers.automation.notify import notify
        from helpers.core.decorators import agent_lock

        def job_inside_a_turn() -> None:
            with agent_lock:
                notify("Something happened.", kind="alert", source="test")

        worker = threading.Thread(target=job_inside_a_turn, daemon=True)
        worker.start()
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive(), "notify() waited on the agent_lock its own turn holds")
        self.assertEqual(len(self.history()), 2)

    def test_the_calendar_watchers_message_is_in_the_history(self) -> None:
        from helpers.ai.turn import TurnResult
        from helpers.automation import triggers

        said = "A new calendar entry: a PKP Intercity trip from Kraków to Warszawa."
        watcher = triggers.Trigger("new_event", "", lambda: None, 0.0, 0.0, trusted=False)
        with mock.patch("helpers.ai.turn.run_turn", return_value=TurnResult(said, [], False, None)):
            triggers._fire(watcher, "New on the calendar: 'Podróż z PKP Intercity'.")

        user, assistant = self.history()
        self.assertIn("Nobody asked", user["content"])
        self.assertIn("trigger:new_event", user["content"])
        self.assertIn(said, assistant["content"])
        # An invite title is someone else's words: fenced for the model...
        self.assertIn("<<<untrusted", assistant["content"])
        # ...but not for whoever reads it on a screen.
        (turn,) = [e for e in self.events if e.get("type") == "turn"]
        self.assertEqual(turn["assistant"], said)
        self.assertEqual(turn["source"], "trigger:new_event")

    def test_a_reminder_reads_as_wonys_own_words_and_outlives_a_restart(self) -> None:
        from helpers.automation.notify import notify
        from helpers.memory.memory_db import visible_turns

        notify("Reminder: call Anna", kind="reminder", source="scheduler")

        _, assistant = self.history()
        self.assertEqual(assistant["content"], "Reminder: call Anna")
        (row,) = visible_turns(5)  # what a restart seeds the history from
        self.assertEqual(row["source"], "scheduler")
        self.assertEqual(row["user_text"], "")


class TestWatcherWithoutTheModel(_NoticeTest):
    """With the AI unreachable a watcher still has its news: the plain sentence
    it found, not "Something went wrong" and not nothing."""

    def _fire(self, result) -> str:
        from helpers.automation import triggers

        watcher = triggers.Trigger("new_event", "", lambda: None, 0.0, 0.0, trusted=False)
        fact = "New on the calendar: 'Train to Warszawa' (2026-10-17 12:16)."
        with mock.patch("helpers.ai.turn.run_turn", return_value=result):
            triggers._fire(watcher, fact)
        (sent,) = [e["text"] for e in self.events if e.get("type") == "notification"]
        self.assertIn(fact, self.history()[-1]["content"])
        return sent

    def test_a_failed_ai_call_sends_the_fact(self) -> None:
        from helpers.ai.turn import TurnResult

        failure = "Something went wrong: provider unreachable"
        sent = self._fire(TurnResult(failure, [], False, failure))
        self.assertEqual(sent, "New on the calendar: 'Train to Warszawa' (2026-10-17 12:16).")

    def test_a_turn_that_ran_out_of_time_sends_the_fact(self) -> None:
        from helpers.ai.turn import TurnResult

        sent = self._fire(TurnResult("Sorry, that took too long — I'm stopping there.", [], True, None))
        self.assertIn("Train to Warszawa", sent)

    def test_a_new_event_says_when_it_is(self) -> None:
        from helpers.automation import triggers
        from helpers.providers.calendar_core import Event

        cal = mock.Mock()
        cal.new_events.return_value = [Event(id="e1", title="Train to Warszawa", start="2026-10-17T12:16:00+02:00")]
        with mock.patch("helpers.providers.calendar_core.services", return_value=[cal]):
            self.assertIsNone(triggers._new_event())  # the first poll only records
            self.assertEqual(triggers._new_event(), "New on the calendar: 'Train to Warszawa' (2026-10-17 12:16).")


class TestPrivateStaysOffTheModel(_NoticeTest):
    def test_phone_numbers_shown_to_the_user_are_not_in_the_history(self) -> None:
        from modules import contacts
        from modules.contacts import Person, Phone

        service = contacts.Contacts.__new__(contacts.Contacts)
        found = [Person("Tom", ["tom@x.com"], [Phone("mobile", "+48 600 700 800")])]
        with mock.patch.object(contacts.Contacts, "search", return_value=found):
            contacts.Contacts.contact(service, "find", "Tom")

        self.assertEqual(self.history(), [])
        shown = [e for e in self.events if e.get("type") == "notification"]
        self.assertIn("600 700 800", shown[0]["text"])


class TestNoticesAreNotTheUsersWords(_NoticeTest):
    def test_learning_and_the_person_lookup_skip_them(self) -> None:
        from helpers.automation.notify import notify
        from helpers.memory import learn, people

        for i in range(learn._MIN_NEW_TURNS):
            notify(f"Reminder {i}: send Anna the budget", kind="reminder", source="scheduler")

        with mock.patch.object(learn, "_ask_for_facts") as ask:
            self.assertEqual(learn.learn_facts(), 0)
        ask.assert_not_called()
        self.assertEqual(people._talks("Anna", []), "")


class TestNoticeContext(_NoticeTest):
    def test_the_model_reads_it_and_nobody_else_does(self) -> None:
        from helpers.automation.notify import notify

        notify("I missed the lights.", source="scheduler", context="job lights off, id abc")

        self.assertIn("job lights off, id abc", self.history()[-1]["content"])
        self.assertNotIn("job lights off", str(self.events))


class TestNotifications(unittest.TestCase):
    def test_wipe_erases_everything_but_the_web_port(self) -> None:
        """'Erase everything you know about me' covers reminders that already fired, but
        not web.port, which is not user data."""
        from helpers.memory import memory_db

        fresh_database(self.addCleanup)
        memory_db.set_kv("web.port", "54321")
        memory_db.set_kv("some.other.flag", "on")
        memory_db.save_routine("test routine", "do a thing")
        memory_db.insert_turn("hello", "hi")
        memory_db.insert_notification("your timer is done")

        memory_db.wipe_all()

        self.assertEqual(memory_db.get_kv("web.port", ""), "54321")
        self.assertEqual(memory_db.get_kv("some.other.flag", ""), "")
        self.assertEqual(memory_db.all_routines(), [])
        self.assertEqual(memory_db.recent_turns(10), [])
        self.assertEqual(memory_db.all_notifications(), [])

    def test_notify_survives_a_dead_database(self) -> None:
        """A poller must not die because the DB is locked — the message still
        has to reach a connected client."""
        from helpers.automation import notify as notify_mod
        from helpers.core import events

        seen = []
        events.subscribe(seen.append)
        try:
            with mock.patch(
                "helpers.memory.memory_db.insert_notification",
                side_effect=OSError("database is locked"),
            ), mock.patch("helpers.memory.conversation.Conversation.record_notice",
                          side_effect=OSError("database is locked")):
                notify_mod.notify("Timer done", kind="reminder", source="scheduler")
        finally:
            events.unsubscribe(seen.append)

        self.assertEqual(len(seen), 1, seen)
        self.assertEqual(seen[0]["type"], "notification")
        self.assertEqual(seen[0]["text"], "Timer done")

    def test_several_messages_arrive_as_one(self) -> None:
        """The pollers hand over a list; passing it straight through would put
        the word 'list' on the screen."""
        from helpers.automation import notify as notify_mod

        with mock.patch("helpers.memory.memory_db.insert_notification") as insert, \
                mock.patch("helpers.memory.conversation.Conversation.record_notice"):
            insert.side_effect = lambda text, kind, source: {
                "id": 1, "ts": "", "kind": kind, "source": source,
                "text": text, "acknowledged": False,
            }
            notify_mod.notify(["You have 2 new email(s).", "From: Ada"],
                              kind="alert", source="gmail")
            self.assertEqual(
                insert.call_args.args[0], "You have 2 new email(s). From: Ada"
            )

    def test_odd_messages_do_not_raise(self) -> None:
        # kind reaches the UI as a style name; an unknown one must not throw inside a background
        # thread.
        from helpers.automation import notify as notify_mod

        with mock.patch("helpers.memory.memory_db.insert_notification") as insert, \
                mock.patch("helpers.memory.conversation.Conversation.record_notice"):
            insert.side_effect = lambda text, kind, source: {
                "id": 1, "ts": "", "kind": kind, "source": source,
                "text": text, "acknowledged": False,
            }
            notify_mod.notify("hello", kind="klaxon", source="test")
            self.assertEqual(insert.call_args.kwargs["kind"], "info")

        # An empty list from a poller that found nothing must not become a blank row in the
        # notifications screen.

        with mock.patch("helpers.memory.memory_db.insert_notification") as insert:
            notify_mod.notify([])
            notify_mod.notify("   ")
            insert.assert_not_called()
