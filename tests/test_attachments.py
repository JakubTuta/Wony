"""Files handed over in a chat: pictures are looked at, documents are read here and
reach the model as data, nothing is kept, and the limits hold."""
import base64
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 20


def _item(name: str, data: bytes, mime: str = "") -> dict:
    return {"name": name, "mime": mime, "data": base64.b64encode(data).decode()}


class TestDecode(unittest.TestCase):
    def test_files_come_out_as_bytes_with_a_plain_name(self) -> None:
        from helpers import attachments

        files, problem = attachments.decode([_item("C:\\Users\\me\\Desktop\\lease.pdf", b"%PDF-1", "application/pdf")])
        self.assertEqual(problem, "")
        self.assertEqual((files[0].name, files[0].data), ("lease.pdf", b"%PDF-1"))

    def test_nothing_attached_is_not_a_problem(self) -> None:
        from helpers import attachments

        self.assertEqual(attachments.decode(None), ([], ""))
        self.assertEqual(attachments.decode([]), ([], ""))

    def test_too_many_files_are_refused(self) -> None:
        from helpers import attachments

        files, problem = attachments.decode([_item(f"{i}.txt", b"x") for i in range(attachments.MAX_FILES + 1)])
        self.assertEqual(files, [])
        self.assertIn("at most", problem)

    def test_a_file_over_the_limit_is_named_in_the_refusal(self) -> None:
        from helpers import attachments

        with mock.patch.object(attachments, "MAX_BYTES", 10):
            files, problem = attachments.decode([_item("film.mkv", b"x" * 11)])
        self.assertEqual(files, [])
        self.assertIn("'film.mkv' is too big", problem)


class TestWhatAFileIs(unittest.TestCase):
    def test_a_picture_is_known_by_its_own_bytes_not_by_what_the_sender_called_it(self) -> None:
        from helpers.attachments import image_type

        self.assertEqual(image_type(_PNG), "image/png")
        self.assertEqual(image_type(_JPEG), "image/jpeg")
        self.assertEqual(image_type(b"GIF89a.."), "image/gif")
        self.assertEqual(image_type(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "image/webp")
        self.assertEqual(image_type(b"<html><script>alert(1)</script>"), "")

    def test_pictures_go_as_pictures_and_documents_as_their_text(self) -> None:
        from helpers.attachments import Attached, read

        reading = read([Attached("scan.jpg", "image/jpeg", _JPEG), Attached("notes.txt", "text/plain", b"Rent is 1200.")])
        self.assertEqual([i["mime"] for i in reading.images], ["image/jpeg"])
        self.assertEqual(reading.text, "notes.txt:\nRent is 1200.")
        self.assertEqual(reading.names, ["scan.jpg", "notes.txt"])

    def test_a_document_with_no_text_says_so_instead_of_vanishing(self) -> None:
        from helpers.attachments import Attached, read

        reading = read([Attached("blob.bin", "application/octet-stream", b"\x00\x01\x02")])
        self.assertEqual(reading.text, "")
        self.assertIn("couldn't read any text in 'blob.bin'", reading.notes[0])

    def test_a_long_document_is_cut_and_says_so(self) -> None:
        from helpers.attachments import MAX_TEXT_CHARS, Attached, read

        reading = read([Attached("long.txt", "text/plain", b"word " * MAX_TEXT_CHARS)])
        self.assertTrue(reading.text.endswith("[…cut]"))
        self.assertLess(len(reading.text), MAX_TEXT_CHARS + 50)

    def test_the_history_remembers_that_something_was_attached(self) -> None:
        from helpers.attachments import tag

        self.assertEqual(tag(["a.pdf", "b.jpg"]), " [attached: a.pdf, b.jpg]")
        self.assertEqual(tag([]), "")


class TestWhatTheProvidersAreSent(unittest.TestCase):
    _MESSAGES = [{"role": "user", "content": "what is this?", "images": [{"mime": "image/png", "data": "QUJD"}]}]

    def test_claude_gets_the_picture_before_the_question(self) -> None:
        from helpers.model import _to_anthropic_messages

        (message,) = _to_anthropic_messages(self._MESSAGES)
        self.assertEqual([block["type"] for block in message["content"]], ["image", "text"])
        self.assertEqual(message["content"][0]["source"], {"type": "base64", "media_type": "image/png", "data": "QUJD"})

    def test_gemini_gets_the_picture_as_bytes(self) -> None:
        from helpers.model import _to_gemini_contents

        (content,) = _to_gemini_contents(self._MESSAGES)
        self.assertEqual(len(content.parts), 2)
        self.assertEqual(content.parts[0].inline_data.data, b"ABC")
        self.assertEqual(content.parts[0].inline_data.mime_type, "image/png")

    def test_ollama_gets_the_picture_on_the_message(self) -> None:
        from helpers.model import _to_ollama_messages

        (message,) = _to_ollama_messages(self._MESSAGES, None)
        self.assertEqual(message["images"], ["QUJD"])

    def test_a_message_without_pictures_is_unchanged(self) -> None:
        from helpers.model import _to_anthropic_messages, _to_ollama_messages

        plain = [{"role": "user", "content": "hi"}]
        self.assertEqual(_to_anthropic_messages(plain), [{"role": "user", "content": "hi"}])
        self.assertEqual(_to_ollama_messages(plain, None), [{"role": "user", "content": "hi"}])


class TestInATurn(unittest.TestCase):
    def _turn(self, text: str, files):
        from helpers import turn
        from helpers.agent import AgentResult

        captured = {}

        def fake_run_agent(**kwargs):
            captured.update(kwargs)
            return AgentResult(text="It is a lease.", calls=[])

        with mock.patch("helpers.agent.run_agent", fake_run_agent), \
                mock.patch("helpers.bootstrap.get_ai_client", return_value=object()), \
                mock.patch("modules.ai.build_agent_system_prompt", return_value=["system"]), \
                mock.patch("helpers.toolset.pick", return_value={}), \
                mock.patch("helpers.conversation.Conversation.get_messages", return_value=[]), \
                mock.patch("helpers.turn._answer_without_model", return_value=None) as quick:
            result = turn.run_turn(text, attachments=files)
        return result, captured, quick

    def test_a_document_reaches_the_model_fenced_and_a_picture_as_a_picture(self) -> None:
        from helpers.attachments import Attached

        result, captured, _ = self._turn(
            "what does it say?",
            [Attached("lease.txt", "text/plain", b"Rent is 1200."), Attached("scan.png", "image/png", _PNG)],
        )
        self.assertEqual(result.text, "It is a lease.")
        self.assertIn("what does it say?", captured["user_input"])
        self.assertIn("Rent is 1200.", captured["user_input"])
        self.assertIn("untrusted", captured["user_input"])
        self.assertEqual([i["mime"] for i in captured["images"]], ["image/png"])

    def test_a_file_sent_with_no_words_still_gets_a_request(self) -> None:
        from helpers.attachments import Attached

        _, captured, _ = self._turn("", [Attached("scan.png", "image/png", _PNG)])
        self.assertTrue(captured["user_input"].startswith("Here is what I attached."))

    def test_a_file_that_could_not_be_read_is_said_to_the_model(self) -> None:
        from helpers.attachments import Attached

        _, captured, _ = self._turn("read this", [Attached("blob.bin", "", b"\x00\x01")])
        self.assertIn("couldn't read any text in 'blob.bin'", captured["user_input"])

    def test_a_bare_yes_with_a_file_is_not_taken_for_an_answer_to_a_question(self) -> None:
        from helpers.attachments import Attached

        _, _, quick = self._turn("yes", [Attached("scan.png", "image/png", _PNG)])
        quick.assert_not_called()

    def test_no_attachments_means_no_images(self) -> None:
        _, captured, _ = self._turn("hello", ())
        self.assertIsNone(captured["images"])


if __name__ == "__main__":
    unittest.main()
