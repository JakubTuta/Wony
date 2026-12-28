"""Routines: stored instructions that run later, and what they may do."""
import unittest

from tests import fresh_database


def _confirm_applies(declared: object, action: str) -> bool:
    from helpers.safety import confirm

    return confirm._applies(declared, {"action": action})


class TestRoutines(unittest.TestCase):
    """Routines are stored instructions that run later. Every guard here is
    about what they may and may not do."""

    def setUp(self) -> None:
        fresh_database(self.addCleanup)

    def test_run_returns_the_steps_and_never_starts_a_nested_turn(self) -> None:
        """routine(action='run') is called from inside a turn that already holds
        agent_lock. Running the routine through run_turn() there would deadlock
        the whole assistant, so it hands the steps back to the turn in progress."""
        from unittest import mock

        from modules import routines

        with mock.patch("helpers.ai.turn.run_turn") as run:
            answer = routines.routine(action="run", name="briefing")
        run.assert_not_called()
        self.assertIn("briefing", answer)
        self.assertIn("Greet me", answer)

    def test_saving_and_removing_a_routine_confirms_first(self) -> None:
        """A routine is an instruction that runs later, possibly unattended. If
        content Wony merely read could get itself saved as one, that is a
        persistent foothold — so writing the list is gated like a deletion."""
        from modules import routines

        # Read off the job itself rather than the registry: the registry only
        # holds modules this machine has switched on.
        declared = getattr(routines.routine, "_job_confirms", False)
        self.assertTrue(declared, "routine must declare confirms")
        for action in ("add", "remove"):
            with self.subTest(action=action):
                self.assertTrue(_confirm_applies(declared, action))
        self.assertFalse(_confirm_applies(declared, "run"))
        self.assertFalse(_confirm_applies(declared, "list"))

    def test_the_briefing_is_seeded_once_and_stays_deleted(self) -> None:
        """Seeding on every start would undo 'forget the briefing' silently."""
        from helpers.memory.memory_db import all_routines
        from modules import routines

        routines.routine(action="list")
        routines.routine(action="remove", name=routines.BRIEFING)
        routines._seed()
        self.assertEqual([r["name"] for r in all_routines()], [])
