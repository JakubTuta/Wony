"""Background jobs: what pausing, stopping tasks and stopping everything each end."""
import threading
import unittest


class TestBackgroundJobSuspend(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.core.jobs import BackgroundJobs

        self.jobs = BackgroundJobs
        self.jobs.stop_all()

    def tearDown(self) -> None:
        self.jobs.stop_all()

    def test_suspended_jobs_come_back_and_stop_all_is_final(self) -> None:
        # Pausing the assistant must not drop the pollers the user asked for.
        ran = threading.Event()

        self.assertTrue(self.jobs.start("poller", ran.set, interval=0.05))
        self.assertTrue(ran.wait(2.0))

        self.assertEqual(self.jobs.suspend_all(), ["poller"])
        self.assertEqual(self.jobs.list_jobs(), [])

        ran.clear()
        self.assertEqual(self.jobs.resume_suspended(), ["poller"])
        self.assertTrue(ran.wait(2.0))

        self.jobs.start("poller", lambda: None, interval=60)
        self.jobs.stop_all()
        self.assertEqual(self.jobs.resume_suspended(), [])

    def test_stopping_tasks_leaves_the_services_running(self) -> None:
        """'Stop background jobs' must leave Telegram, the watchers and the learner
        running."""
        self.jobs.start("telegram", lambda: None, interval=60)
        self.jobs.start("browse", lambda: None, interval=60, user_task=True)

        self.assertEqual(self.jobs.list_jobs(tasks_only=True), ["browse"])
        self.assertEqual(self.jobs.stop_tasks(), ["browse"])
        self.assertEqual(self.jobs.list_jobs(), ["telegram"])
