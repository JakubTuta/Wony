"""Handing a harder question to a smarter AI: only when the user chose it and a key
exists, never without a yes, with the privacy settings kept, and the answer shown
as it came. No provider is called: the asking is a mock."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _config(chosen):
    values = {"ai.smarter_answers": chosen, "assistant.name": "Wony"}
    return mock.patch("helpers.config.Config.get", side_effect=lambda key, default=None: values.get(key, default))


class TestWhenItExists(unittest.TestCase):
    def test_no_choice_means_no_job(self) -> None:
        from modules import ai

        with _config(None), mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}):
            self.assertEqual(ai.smarter_service(), "")

    def test_a_choice_without_its_key_means_no_job(self) -> None:
        """Without the key nothing can be asked, so the model is never told it can."""
        from modules import ai

        with _config("gemini"), mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            self.assertEqual(ai.smarter_service(), "")

    def test_a_choice_with_its_key_is_the_service(self) -> None:
        from modules import ai

        with _config("anthropic"), mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}):
            self.assertEqual(ai.smarter_service(), "anthropic")

    def test_when_chosen_it_becomes_a_job_that_always_confirms_and_names_the_service(self) -> None:
        from helpers.registry import ServiceRegistry
        from modules import ai

        registries = (ServiceRegistry._jobs, ServiceRegistry._job_modules,
                      ServiceRegistry._job_confirms, ServiceRegistry._job_summaries)
        saved = [dict(registry) for registry in registries]
        doc = ai.smarter_answer.__doc__
        try:
            with _config("anthropic"), mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}):
                ai._offer_smarter_answers()
            self.assertIn("smarter_answer", ServiceRegistry.get_all_jobs())
            self.assertIs(ServiceRegistry.get_job_confirms()["smarter_answer"], True)
            self.assertIn("Claude", ai.smarter_answer.__doc__)
        finally:
            ai.smarter_answer.__doc__ = doc
            for registry, before in zip(registries, saved):
                registry.clear()
                registry.update(before)


class TestAsking(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.conversation import Conversation

        for patcher in (
            mock.patch("helpers.memory_db.set_kv"),
            mock.patch("helpers.memory_db.get_kv", return_value=""),
            mock.patch("helpers.conversation._try_persist", return_value=None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        Conversation.clear()
        self.addCleanup(Conversation.clear)

    def _ask(self, question="Why did Rome fall?", answer="Many reasons."):
        from modules import ai

        with _config("anthropic"), mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), \
                mock.patch("helpers.model.ask_smarter", return_value=answer) as ask:
            return ai.smarter_answer(question), ask

    def test_the_question_goes_and_the_answer_comes_back_as_it_is(self) -> None:
        out, ask = self._ask(answer="Mostly overreach and money.")
        self.assertEqual(out, "Mostly overreach and money.")
        service, system, prompt = ask.call_args.args
        self.assertEqual(service, "anthropic")
        self.assertIn("Why did Rome fall?", prompt)
        self.assertIn("You are Wony", system)

    def test_what_the_last_turns_looked_up_goes_along_fenced_as_data(self) -> None:
        from helpers.conversation import Conversation

        Conversation.record_turn(
            "read that page", "It is long.", emit=False,
            calls=[{"name": "read_page", "args": {}, "result": "The empire fell in 476."}],
        )
        _, ask = self._ask("Summarise it")
        prompt = ask.call_args.args[2]
        self.assertIn("The empire fell in 476.", prompt)
        self.assertIn("untrusted", prompt)

    def test_a_phone_number_never_goes_out(self) -> None:
        from helpers import private_numbers

        private_numbers.begin()
        try:
            _, ask = self._ask("Is +48 600 100 200 a mobile?")
        finally:
            private_numbers.end()
        self.assertNotIn("600 100 200", ask.call_args.args[2])

    def test_mail_the_user_keeps_from_the_ai_is_not_sent_anywhere(self) -> None:
        from helpers.conversation import Conversation

        Conversation.record_turn(
            "read my mail", "[[private]]Mail[[/private]]", emit=False,
            calls=[{"name": "find_emails", "args": {}, "result": "Mail from the bank", "private": True}],
        )
        with mock.patch("helpers.private_data.on", return_value=True):
            out, ask = self._ask("What does it say about my balance?")
        self.assertIn("keeps from the AI", out)
        ask.assert_not_called()

    def test_a_withheld_result_is_never_in_what_goes_out(self) -> None:
        from helpers.conversation import Conversation

        Conversation.record_turn(
            "read my mail", "ok", emit=False,
            calls=[{"name": "find_emails", "args": {}, "result": "Mail from the bank", "private": True}],
        )
        _, ask = self._ask("Hello?")
        self.assertNotIn("Mail from the bank", ask.call_args.args[2])

    def test_a_provider_failure_is_said_in_words(self) -> None:
        from modules import ai

        with _config("anthropic"), mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), \
                mock.patch("helpers.model.ask_smarter", side_effect=RuntimeError("credit balance is too low")):
            out = ai.smarter_answer("Why?")
        self.assertEqual(out, "Claude couldn't answer: Anthropic API credit balance too low.")

    def test_an_empty_question_is_refused(self) -> None:
        out, ask = self._ask("   ")
        self.assertIn("What should I ask", out)
        ask.assert_not_called()


class TestTheAnswerIsTheReply(unittest.TestCase):
    def test_the_loop_stops_at_the_answer_and_says_nothing_more(self) -> None:
        from helpers import agent

        def smarter_answer(question: str = "") -> str:
            """Asks."""
            return "Because of overreach."

        steps = iter([("", [{"id": "1", "name": "smarter_answer", "args": {"question": "Why?"}}]),
                      ("A paraphrase that must not be said.", [])])
        spoken = []
        with mock.patch("helpers.model.stream_agent_step", side_effect=lambda **k: next(steps)):
            result = agent.run_agent(
                client=None, user_input="why", available_jobs={"smarter_answer": smarter_answer},
                system_instructions="", on_text=spoken.append, isolated=True,
            )
        self.assertEqual(result.text, "Because of overreach.")
        self.assertEqual("".join(spoken), "Because of overreach.")

    def test_a_call_still_waiting_for_the_users_yes_is_not_an_answer(self) -> None:
        from helpers import agent

        def smarter_answer(question: str = "") -> str:
            """Asks."""
            return "never runs"

        steps = iter([("", [{"id": "1", "name": "smarter_answer", "args": {"question": "Why?"}}]),
                      ("Shall I ask Claude?", [])])
        with mock.patch("helpers.model.stream_agent_step", side_effect=lambda **k: next(steps)), \
                mock.patch("helpers.confirm.check", return_value="NOT DONE — needs the user's go-ahead first."):
            result = agent.run_agent(
                client=None, user_input="why", available_jobs={"smarter_answer": smarter_answer},
                system_instructions="", on_text=lambda _c: None,
            )
        self.assertEqual(result.text, "Shall I ask Claude?")


class TestTheChoiceOnTheSettingsPage(unittest.TestCase):
    def test_without_a_key_nothing_is_offered(self) -> None:
        from helpers import settings

        with mock.patch("helpers.model.smarter_services", return_value=[]):
            keys = [f["key"] for s in settings.describe()["sections"] for f in s["fields"]]
        self.assertNotIn("ai.smarter_answers", keys)

    def test_with_keys_only_those_services_are_offered_and_answering_myself_is_the_default(self) -> None:
        from helpers import settings

        with mock.patch("helpers.model.smarter_services", return_value=["anthropic"]), \
                mock.patch("helpers.config.Config.get", side_effect=lambda key, default=None: None if key == "ai.smarter_answers" else default):
            field = next(f for s in settings.describe()["sections"] for f in s["fields"] if f["key"] == "ai.smarter_answers")
        self.assertEqual(field["choices"], ["myself", "anthropic"])
        self.assertEqual(field["value"], "myself")
        self.assertTrue(field["restart"])

    def test_picking_answer_myself_clears_the_setting(self) -> None:
        from helpers import settings

        with mock.patch("helpers.model.smarter_services", return_value=["gemini"]):
            self.assertIsNone(settings._coerce(settings._field_by_key("ai.smarter_answers"), "myself"))
            self.assertEqual(settings._coerce(settings._field_by_key("ai.smarter_answers"), "gemini"), "gemini")
            with self.assertRaises(settings.SettingsError):
                settings._coerce(settings._field_by_key("ai.smarter_answers"), "anthropic")


class TestPickingTheStrongerModel(unittest.TestCase):
    def test_the_newest_sonnet_and_pro(self) -> None:
        from helpers.model import pick_pro, pick_sonnet

        claude = [
            mock.Mock(id="claude-sonnet-5", created_at=1), mock.Mock(id="claude-sonnet-5-5", created_at=2),
            mock.Mock(id="claude-haiku-5-5", created_at=3),
        ]
        self.assertEqual(pick_sonnet(claude), "claude-sonnet-5-5")
        gemini = []
        for name in ("models/gemini-2.5-pro", "models/gemini-3-pro-preview", "models/gemini-3.5-flash"):
            entry = mock.Mock(supported_actions=["generateContent"])
            entry.name = name
            gemini.append(entry)
        self.assertEqual(pick_pro(gemini), "gemini-2.5-pro")  # a stable one beats a preview

    def test_the_stronger_model_is_asked_at_medium_effort_with_no_tools(self) -> None:
        from helpers import model

        reply = mock.Mock(content=[mock.Mock(type="text", text="An answer.")], stop_reason="end_turn",
                          usage=mock.Mock(input_tokens=10, output_tokens=5, cache_read_input_tokens=0,
                                          cache_creation_input_tokens=0))
        client = mock.Mock()
        client.models.list.return_value = [mock.Mock(id="claude-sonnet-5-5", created_at=1)]
        client.messages.create.return_value = reply
        model._resolved_model_cache.pop("smarter-anthropic", None)
        self.addCleanup(model._resolved_model_cache.pop, "smarter-anthropic", None)
        with mock.patch.object(model, "_smarter_client", return_value=client), \
                mock.patch("helpers.usage.record") as meter, \
                mock.patch("anthropic.types.Message", mock.Mock):
            self.assertEqual(model.ask_smarter("anthropic", "system", "question"), "An answer.")
        kwargs = client.messages.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "claude-sonnet-5-5")
        self.assertEqual(kwargs["output_config"], {"effort": "medium"})
        self.assertNotIn("tools", kwargs)
        self.assertEqual(meter.call_args.args[0], "claude-sonnet-5-5")


if __name__ == "__main__":
    unittest.main()
