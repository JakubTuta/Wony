"""The confirm gate, and the argument check that runs before it."""
import typing
import unittest


def _probe(action: typing.Literal["add", "remove"] = "add") -> str:
    return "ran"


class TestConfirmGate(unittest.TestCase):
    """Which calls ask first is declared on the job and enforced for voice as well as
    the UI."""

    def setUp(self) -> None:
        from helpers.safety import confirm

        confirm.reset()

    def test_every_confirming_name_is_a_real_job(self) -> None:
        import modules  # noqa: F401
        from helpers.core.registry import ServiceRegistry

        jobs = ServiceRegistry.get_all_jobs()
        confirming = {n for n, v in ServiceRegistry.get_job_confirms().items() if v}
        # Only the modules this environment could load are registered, so check
        # the ones that are here rather than demanding the full set.
        self.assertTrue(confirming, "no job declares confirms=")
        for name in confirming:
            with self.subTest(job=name):
                self.assertIn(name, jobs)

    def test_a_confirming_job_is_refused_until_a_later_turn(self) -> None:
        """A model that just retries in the same turn must not be able to
        confirm on the user's behalf — that is the whole gate."""
        from unittest import mock

        from helpers.safety import confirm
        from helpers.safety.turn_context import user_request

        with mock.patch(
            "helpers.core.registry.ServiceRegistry.get_job_confirms",
            return_value={"delete_it": True},
        ), user_request("delete everything"):
            confirm.begin_turn()
            first = confirm.check("delete_it", {"what": "everything"})
            self.assertIsNotNone(first)
            # Same turn: still refused.
            self.assertIsNotNone(confirm.check("delete_it", {"what": "everything"}))

            confirm.begin_turn()
            self.assertIsNone(confirm.check("delete_it", {"what": "everything"}))
            # And the confirmation is spent, not standing.
            self.assertIsNotNone(confirm.check("delete_it", {"what": "everything"}))

    def test_confirming_one_call_does_not_confirm_another(self) -> None:
        from unittest import mock

        from helpers.safety import confirm

        with mock.patch(
            "helpers.core.registry.ServiceRegistry.get_job_confirms",
            return_value={"delete_it": True},
        ):
            confirm.begin_turn()
            confirm.check("delete_it", {"what": "one email"})
            confirm.begin_turn()
            self.assertIsNotNone(confirm.check("delete_it", {"what": "everything"}))

    def test_a_read_only_action_is_not_gated(self) -> None:
        """The merged jobs default to a read action — listing drafts must not
        make the user confirm a question."""
        from unittest import mock

        from helpers.safety import confirm

        with mock.patch(
            "helpers.core.registry.ServiceRegistry.get_job_confirms",
            return_value={"manage_drafts": {"delete"}},
        ):
            confirm.begin_turn()
            self.assertIsNone(confirm.check("manage_drafts", {"action": "list"}))
            self.assertIsNotNone(confirm.check("manage_drafts", {"action": "delete"}))

    def test_an_unattended_turn_cannot_arm_or_spend_a_confirmation(self) -> None:
        """A trigger turn (from_user=False) has nobody to ask, and must not be
        able to arm a confirmation a later real turn would then spend, nor
        spend one a real turn armed earlier."""
        from unittest import mock

        from helpers.safety import confirm

        with mock.patch(
            "helpers.core.registry.ServiceRegistry.get_job_confirms",
            return_value={"delete_it": True},
        ):
            confirm.reset()
            confirm.begin_turn()
            # No turn_context.user_request() active: nobody is present.
            self.assertIsNotNone(confirm.check("delete_it", {"what": "everything"}))
            confirm.begin_turn()
            # Had the first call armed it, this would now be spent (None).
            self.assertIsNotNone(confirm.check("delete_it", {"what": "everything"}))


class TestValidateArgs(unittest.TestCase):

    def test_an_unknown_action_is_rejected_before_the_job_runs(self) -> None:
        """A value outside the job's enum must reach neither the gate nor the job."""
        from unittest import mock

        from helpers.ai import agent
        from modules.routines import routine

        with mock.patch.object(
            agent, "_extract_all_tool_calls",
            return_value=[{"id": "1", "name": "routine", "args": {"action": "update", "name": "x"}}],
        ), mock.patch("helpers.ai.model.send_agent_messages", return_value=object()), \
                mock.patch("helpers.ai.model.get_text_from_response", return_value=""):
            result = agent.run_agent(
                client=None, user_input="rename my routine",
                available_jobs={"routine": routine}, system_instructions="", max_steps=1,
            )
        self.assertIn("must be one of", result.calls[0]["result"])

    def test_a_value_outside_the_enum_is_rejected(self) -> None:
        from helpers.ai.tools import validate_args

        self.assertIsNotNone(validate_args(_probe, {"action": "update"}))
        self.assertIsNone(validate_args(_probe, {"action": "add"}))

        # remember's confirm predicate only knows "save" and "forget".
        from modules.ai import AI

        self.assertIsNotNone(validate_args(AI.remember, {"action": "store"}))
