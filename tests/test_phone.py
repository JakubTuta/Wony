"""Calling and saving numbers, without a phone number ever reaching the AI."""
import unittest
from unittest import mock

from tests import pc_only

_DIGITS = "600 700 800"


def _people(*people):
    contacts = mock.Mock()
    contacts.search.return_value = list(people)
    return contacts


class TestCallPerson(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.core.registry import ServiceRegistry
        from modules.contacts import Person, Phone

        self.tom = Person("Tom Nowak", ["tom@x.com"], [Phone("mobile", f"+48 {_DIGITS}")])
        self.services = {"contacts": _people(self.tom)}
        self.opened = []
        for patcher in (
            mock.patch.object(ServiceRegistry, "get_service_instance", side_effect=lambda n: self.services.get(n)),
            mock.patch("os.startfile", side_effect=self.opened.append, create=True),
            mock.patch("modules.phone._tel_handler", return_value="PhoneLink.tel"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _call(self, **kwargs) -> str:
        from helpers.safety.turn_context import user_request
        from modules import phone

        with user_request("call tom"):
            return phone.call_person(**kwargs)

    def test_the_number_is_filled_in_and_the_user_presses_call(self) -> None:
        result = self._call(name="Tom")
        self.assertEqual(self.opened, ["tel:+48600700800"])
        self.assertIn("Press Call", result)
        self.assertNotIn("700", result)

    def test_several_numbers_are_asked_about_by_kind(self) -> None:
        from modules.contacts import Phone

        self.tom.phones.append(Phone("work", "+48 111 222 333"))
        result = self._call(name="Tom")
        self.assertEqual(self.opened, [])
        self.assertIn("mobile and work", result)
        self.assertNotIn("222", result)

        self._call(name="Tom", which="work")
        self.assertEqual(self.opened, ["tel:+48111222333"])

    def test_what_it_needs_is_said_when_it_is_missing(self) -> None:
        self.services.pop("contacts")
        result = self._call(name="Tom")
        self.assertIn("Google account", result)
        self.assertIn("Phone Link", result)
        with mock.patch("modules.phone._tel_handler", return_value=""):
            self.services["contacts"] = _people(self.tom)
            self.assertIn("Default apps", self._call(name="Tom"))
        self.assertEqual(self.opened, [])

    def test_not_from_a_phone_chat(self) -> None:
        from helpers.safety.turn_context import user_request
        from modules import phone

        with user_request("call tom", at_machine=False):
            self.assertIn("at it", phone.call_person(name="Tom"))
        self.assertEqual(self.opened, [])

    def test_nothing_reads_the_screen_or_presses_call(self) -> None:
        import modules.phone as phone

        self.assertFalse(hasattr(phone, "_press_call"))
        self.assertFalse(phone.call_person._job_confirms)


class TestAddNumber(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.safety import undo
        from modules import contacts

        undo.reset()
        self.contacts = contacts
        self.service = contacts.Contacts.__new__(contacts.Contacts)
        self.api = mock.Mock()
        self.people = self.api.people.return_value
        self.people.get.return_value.execute.return_value = {"etag": "e1", "phoneNumbers": []}
        for patcher in (
            mock.patch("helpers.providers.google_auth.service", return_value=self.api),
            mock.patch("helpers.core.config.Config.get",
                       side_effect=lambda key, default=None: True if key == "modules.contacts.allow_write" else default),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _add(self, **kwargs) -> str:
        from helpers.safety.turn_context import user_request

        with user_request("add ann's phone"):
            return self.contacts.Contacts.contact(self.service, "add_number", **kwargs)

    def test_a_new_person_is_created_and_undo_removes_them(self) -> None:
        from helpers.safety import undo

        self.people.searchContacts.return_value.execute.return_value = {}
        self.people.createContact.return_value.execute.return_value = {"resourceName": "people/1"}
        result = self._add(name="Ann", number=_DIGITS)
        body = self.people.createContact.call_args.kwargs["body"]
        self.assertEqual(body["phoneNumbers"], [{"value": _DIGITS, "type": "mobile"}])
        self.assertNotIn("700", result)
        undo.undo()
        self.people.deleteContact.assert_called_with(resourceName="people/1")

    @pc_only
    def test_off_until_the_user_allows_it(self) -> None:
        with mock.patch("helpers.core.config.Config.get", return_value=False):
            self.assertIn("not allowed", self._add(name="Ann", number=_DIGITS))
        self.people.createContact.assert_not_called()


class TestDictatedNumbersStayLocal(unittest.TestCase):
    """The user's own sentence holds the number; the model gets a placeholder
    and the job gets the digits back."""

    def test_the_model_sees_a_placeholder_and_the_job_the_digits(self) -> None:
        from helpers.ai.agent import AgentResult
        from helpers.ai.turn import run_turn
        from helpers.core.registry import ServiceRegistry

        seen = {}

        def save(name: str = "", number: str = "") -> str:
            """Saves a number."""
            seen["number"] = number
            return f"Saved {number} for {name}."

        def fake_agent(**kwargs):
            seen["prompt"] = kwargs["user_input"]
            from helpers.ai import agent

            planned = [agent._plan({"id": "1", "name": "save", "args": {"name": "Ann", "number": "[number 1]"}},
                                   {"save": save}, lambda *a: None, True, lambda *a: None, "")]
            agent._run_planned(planned, True, lambda *a: None, None)
            from helpers.safety import private_numbers

            seen["to_model"] = private_numbers.conceal(planned[0]["result"])
            return AgentResult(text="Saved [number 1] for Ann.", calls=[])

        with mock.patch("helpers.ai.agent.run_agent", fake_agent), \
                mock.patch.dict(ServiceRegistry._jobs, {"save": save}), \
                mock.patch("helpers.system.bootstrap.get_ai_client", return_value=None), \
                mock.patch("modules.ai.build_agent_system_prompt", return_value=""), \
                mock.patch("helpers.memory.conversation.Conversation.get_messages", return_value=[]):
            result = run_turn("add Ann's phone as +48 600 700 800")

        self.assertEqual(seen["prompt"], "add Ann's phone as [number 1]")
        self.assertEqual(seen["number"], "+48 600 700 800")
        self.assertNotIn("700", seen["to_model"])
        self.assertEqual(result.text, "Saved +48 600 700 800 for Ann.")

    def test_history_goes_out_without_numbers_and_dates_survive(self) -> None:
        from helpers.safety.private_numbers import hide

        self.assertEqual(hide("call +48 600-700-800 on 2026-10-08 at 10:30"), "call [a number] on 2026-10-08 at 10:30")
        self.assertEqual(hide("set a timer for 25 minutes"), "set a timer for 25 minutes")


class TestNumberMasking(unittest.TestCase):
    """Numbers as people actually write them, and the dates and times that must
    not be mistaken for one."""

    HIDDEN = [
        ("+48 600 700 800", "[a number]"),
        ("600 700 800", "[a number]"),
        ("600-700-800", "[a number]"),
        ("600700800", "[a number]"),
        ("+48600700800", "[a number]"),
        ("0048 600 700 800", "[a number]"),
        ("(+48) 600 700 800", "[a number]"),
        ("+48 (22) 123 45 67", "[a number]"),
        ("(22) 123-45-67", "[a number]"),
        ("22 123 45 67", "[a number]"),
        ("(212) 555-0123", "[a number]"),
        ("1-800-555-0199", "[a number]"),
        ("+44 20 7946 0958", "[a number]"),
        ("07700 900123", "[a number]"),
        ("+33 6 12 34 56 78", "[a number]"),
        # Pasted text: a no-break space, an en dash.
        ("600 700 800", "[a number]"),
        ("600–700–800", "[a number]"),
        ("Call me at +48 600 700 800, thanks.", "Call me at [a number], thanks."),
        ("Tel. 600 700 800", "Tel. [a number]"),
        ("600 700 800 or 601 701 801", "[a number] or [a number]"),
        # Runs longer than fifteen digits are masked too.
        ("600 700 800 601 701 801", "[a number]"),
        ("2026-10-17 600 700 800", "2026-10-17 [a number]"),
        ("600 700 800 2026-10-17", "[a number] 2026-10-17"),
        ("17.10.2026 600700800", "17.10.2026 [a number]"),
        ("10.30 600 700 800", "10.30 [a number]"),
        ("call +48 600-700-800 on 2026-10-08 at 10:30", "call [a number] on 2026-10-08 at 10:30"),
        ("phone 600 700 800, price 1 250 000 zł", "phone [a number], price 1 250 000 zł"),
        ("1 250 000 is the code", "[a number] is the code"),
    ]

    UNCHANGED = [
        "Start: 2026-10-17 12:16",
        "'Train' (2026-10-17 12:16)",
        "17.10.2026 9:05",
        "17.10.26 12:16",
        "17/10/2026",
        "from 2026-10-17 to 2026-10-20",
        "2026-10-17 - 2026-10-20",
        "Meeting 10.30-12.45",
        "Open 8.00–16.00",
        "set a timer for 25 minutes",
        "room 1204, floor 12",
        "at 12:16",
        # Amounts: a currency on either side, with or without a space or decimals.
        "1 250 000 zł",
        "1 250 000 złotych",
        "1 250 000,50 PLN",
        "1 250 000 pln",
        "$1 250 000",
        "€ 1 250 000",
        "1 250 000 €",
        "£1 250 000.99",
        "USD 12 500 000",
        "12 500 000 CHF",
        "1.250.000",
        # Dots between digits: never a phone number.
        "192.168.1.100",
        "http://192.168.1.100:8123",
        "212.555.0123",
        "06.12.34.56.78",
    ]

    def test_numbers_are_hidden(self) -> None:
        from helpers.safety.private_numbers import hide

        for said, expected in self.HIDDEN:
            with self.subTest(said=said):
                self.assertEqual(hide(said), expected)


class TestTwoPeopleOneName(unittest.TestCase):
    def test_a_number_is_not_put_on_whichever_anna_came_first(self) -> None:
        from modules.contacts import Contacts

        service = mock.MagicMock()
        service.people().searchContacts().execute.return_value = {"results": [
            {"person": {"resourceName": "people/1", "names": [{"displayName": "Anna Nowak"}]}},
            {"person": {"resourceName": "people/2", "names": [{"displayName": "Anna Nowak"}]}},
        ]}
        with mock.patch("helpers.providers.google_auth.service", return_value=service), \
                mock.patch("helpers.core.config.Config.get", return_value=True):
            out = Contacts.__new__(Contacts)._add_number("Anna Nowak", "+48 600 100 200", "mobile", "")
        self.assertIn("2 contacts called Anna Nowak", out)
        service.people().updateContact.assert_not_called()
