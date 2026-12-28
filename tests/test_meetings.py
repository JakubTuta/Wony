"""Meeting notes, with a made-up microphone, speech model and AI."""
import json
import os
import tempfile
import time
import types
import typing
import unittest
from unittest import mock

import numpy as np

from helpers.core.registry import ServiceRegistry
from helpers.memory import memory_db
from helpers.safety import confirm, turn_context
from helpers.voice import meetings, recorder, transcripts
from tests import pc_only

RATE = recorder.RATE


def _tone(seconds: float) -> np.ndarray:
    return (0.3 * np.sin(np.arange(int(seconds * RATE)) / 5.0)).astype(np.float32)


def _write(path: str, samples: np.ndarray) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as track:
        track.write((samples * 32767).astype("<i2").tobytes())


class _Model:
    """Whisper's shape: a track is told apart by how long it is."""

    def __init__(self, tracks: typing.Dict[int, typing.Tuple[str, list]]) -> None:
        self.tracks, self.asked = tracks, []

    def transcribe(self, samples, language=None, **how):
        spoken, lines = self.tracks[len(samples)]
        self.asked.append((len(samples), language))
        segments = [
            types.SimpleNamespace(start=a, end=b, text=text, no_speech_prob=doubt, avg_logprob=-0.2)
            for a, b, text, doubt in lines
        ]
        speech = sum(b - a for a, b, _t, doubt in lines if doubt < 0.6)
        return segments, types.SimpleNamespace(language=spoken, duration_after_vad=speech)


@pc_only
class TestRecorder(unittest.TestCase):
    def test_both_tracks_keep_step_with_the_clock(self) -> None:
        now = [100.0]
        with tempfile.TemporaryDirectory() as folder:
            track = recorder._Track(os.path.join(folder, "t.pcm"), 100.0, lambda: now[0])
            now[0] = 101.0
            track.write(_tone(1.0), RATE)
            now[0] = 111.0  # nothing was playing for nine seconds
            track.write(_tone(1.0), RATE)
            now[0] = 113.0
            track.close()
            samples = recorder.read_track(os.path.join(folder, "t.pcm"))
        self.assertAlmostEqual(len(samples) / RATE, 13.0, places=2)
        self.assertEqual(float(np.abs(samples[2 * RATE: 9 * RATE]).max()), 0.0)
        self.assertGreater(float(np.abs(samples[int(10.2 * RATE): int(10.8 * RATE)]).max()), 0.2)

    def test_it_records_the_microphone_and_says_when_it_hears_only_that(self) -> None:
        def read():
            time.sleep(0.02)
            return _tone(0.02)

        reader = types.SimpleNamespace(rate=RATE, read=read, close=lambda: None)
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(recorder, "_microphone", return_value=reader), \
                mock.patch("helpers.voice.loopback.Stream", side_effect=OSError("no loopback")):
            running = recorder.Recording(folder, on_limit=lambda: None)
            time.sleep(0.2)
            running.stop()
            self.assertFalse(running.has_others)
            self.assertGreaterEqual(len(recorder.read_track(os.path.join(folder, recorder.YOU))), RATE // 10)

    def test_half_a_sample_left_by_a_crash_still_reads(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "t.pcm")
            with open(path, "wb") as track:
                track.write(b"\x00\x01\x00")
            self.assertEqual(len(recorder.read_track(path)), 1)
            self.assertEqual(len(recorder.read_track(path + ".missing")), 0)


@pc_only
class TestTranscript(unittest.TestCase):
    def heard(self, model: _Model, you: np.ndarray, others: np.ndarray):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(transcripts, "_load_model", lambda: model):
            _write(os.path.join(folder, "you.pcm"), you)
            _write(os.path.join(folder, "others.pcm"), others)
            return transcripts.transcribe(os.path.join(folder, "you.pcm"), os.path.join(folder, "others.pcm"))

    def test_lines_are_in_order_and_marked_and_the_echo_of_the_speakers_goes(self) -> None:
        model = _Model({
            3 * RATE: ("en", [
                (0.0, 2.0, "Morning, shall we start?", 0.1),
                (5.0, 8.0, "the budget is due on friday", 0.1),  # the speakers, heard again
                (20.0, 21.0, "I'll send it.", 0.1),
                (30.0, 31.0, "Thank you.", 0.9),  # silence filled in
            ]),
            4 * RATE: ("en", [(5.2, 8.1, "The budget is due on Friday.", 0.1)]),
        })
        lines, language = self.heard(model, _tone(3), _tone(4))
        self.assertEqual(language, "en")
        self.assertEqual(
            [(line.who, line.text) for line in lines],
            [("You", "Morning, shall we start?"), ("Others", "The budget is due on Friday."), ("You", "I'll send it.")],
        )
        self.assertEqual(transcripts.as_text(lines).splitlines()[0], "[00:00:00] You: Morning, shall we start?")

    def test_the_language_of_whoever_spoke_most_is_used_for_both(self) -> None:
        model = _Model({
            3 * RATE: ("en", [(0.0, 1.0, "mhm", 0.1)]),
            4 * RATE: ("pl", [(2.0, 40.0, "Budżet jest gotowy.", 0.1)]),
        })
        _lines, language = self.heard(model, _tone(3), _tone(4))
        self.assertEqual(language, "pl")
        self.assertEqual([asked for _length, asked in model.asked[-2:]], ["pl", "pl"])

    def test_silence_is_not_sent_to_the_speech_model(self) -> None:
        with mock.patch.object(transcripts, "_load_model", side_effect=AssertionError("loaded")):
            with tempfile.TemporaryDirectory() as folder:
                _write(os.path.join(folder, "you.pcm"), np.zeros(RATE, dtype=np.float32))
                found = transcripts.transcribe(os.path.join(folder, "you.pcm"), os.path.join(folder, "none.pcm"))
        self.assertEqual(found, ([], ""))

    def test_a_long_meeting_is_cut_where_it_is_quiet(self) -> None:
        samples = np.ones(25 * RATE, dtype=np.float32)
        samples[int(10.5 * RATE): 11 * RATE] = 0.0
        with mock.patch.object(transcripts, "_PIECE_SECONDS", 10), mock.patch.object(transcripts, "_CUT_SEARCH_SECONDS", 2):
            pieces = list(transcripts._pieces(samples))
        self.assertGreater(len(pieces), 1)
        self.assertTrue(10.5 <= pieces[1][0] <= 11.0, pieces[1][0])
        self.assertEqual(sum(len(piece) for _at, piece in pieces), len(samples))


class _Recording:
    """Stands in for recorder.Recording: an hour of sound at once."""

    has_others = True

    def __init__(self, folder: str, on_limit) -> None:
        _write(os.path.join(folder, recorder.YOU), _tone(2))

    def seconds(self) -> float:
        return 1800.0

    def stop(self) -> None:
        pass


NOTES = {
    "title": "Budget review", "summary": "The budget was agreed.", "decisions": ["Spend 3000 zł."],
    "actions": [
        {"owner": "You", "task": "Send the budget", "due": "2027-01-08"},
        {"owner": "Anna", "task": "Book the room", "due": "soon"},
    ],
}
LINES = [
    transcripts.Line(0.0, 2.0, "You", "Shall we look at the budget?"),
    transcripts.Line(3.0, 6.0, "Others", "Yes, three thousand for the dishwasher."),
]


@pc_only
class _Meetings(unittest.TestCase):
    def setUp(self) -> None:
        memory_db.wipe_all()
        self.addCleanup(memory_db.wipe_all)
        meetings._recording = None
        self.asked: typing.List[str] = []
        self.reply = json.dumps(NOTES)
        self.said: typing.List[str] = []

        def ask(prompt: str) -> str:
            self.asked.append(prompt)
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

        for patcher in (
            mock.patch.object(recorder, "Recording", _Recording),
            mock.patch.object(transcripts, "transcribe", lambda you, others: (LINES, "en")),
            mock.patch.object(meetings, "_ask", ask),
            mock.patch.object(meetings, "_condensed", lambda text: text),
            mock.patch.object(meetings, "kick"),
            mock.patch.object(meetings, "_index"),
            mock.patch("helpers.providers.calendar_core.services", return_value=[]),
            mock.patch("helpers.memory.semantic.is_available", return_value=False),
            mock.patch("helpers.safety.private_data.on", return_value=False),
            mock.patch("helpers.automation.notify.notify", lambda text, **how: self.said.append(text)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def meet(self) -> typing.Dict:
        meetings.start()
        meetings.stop()
        row, = memory_db.meeting_rows()
        meetings.process(row["id"])
        return memory_db.get_meeting(row["id"])


@pc_only
class TestMeetings(_Meetings):
    def test_from_recording_to_notes(self) -> None:
        self.assertIn("consent", meetings.start())
        self.assertIsNotNone(meetings.recording())
        self.assertRaises(meetings.Problem, meetings.start)
        meetings.stop()
        self.assertIsNone(meetings.recording())
        self.assertRaises(meetings.Problem, meetings.stop)
        row, = memory_db.meeting_rows()
        self.assertEqual((row["status"], row["minutes"]), ("writing", 30))
        meetings.process(row["id"])

        meeting = memory_db.get_meeting(row["id"])
        self.assertEqual((meeting["status"], meeting["title"]), ("done", "Budget review"))
        self.assertIn("Others: Yes, three thousand", meeting["transcript"])
        self.assertLess(self.asked[0].index("untrusted"), self.asked[0].index("Shall we look"), "fenced")
        self.assertFalse(os.path.exists(meetings._folder(row["id"])), "the sound is deleted")
        self.assertIn("Spend 3000 zł.", self.said[-1])
        meetings.start()
        self.assertNotIn("consent", meetings.stop())

    def test_the_sound_is_kept_when_asked(self) -> None:
        with mock.patch("helpers.core.config.Config.get", lambda key, default=None: key == "modules.meetings.keep_audio"):
            meeting = self.meet()
        self.assertTrue(os.path.exists(meetings._tracks(meeting["id"])[0]))
        meetings.delete(meeting["id"])
        self.assertFalse(os.path.exists(meetings._folder(meeting["id"])))
        self.assertEqual(memory_db.meeting_rows(), [])

    def test_notes_that_failed_can_be_written_again_from_the_transcript(self) -> None:
        self.reply = RuntimeError("no internet")
        meeting = self.meet()
        self.assertEqual(meeting["status"], "failed")
        self.assertTrue(meeting["transcript"])
        self.assertIn("no internet", self.said[-1])
        self.reply = json.dumps(NOTES)
        meetings.redo(meeting["id"])
        meetings.process(meeting["id"])
        self.assertEqual(memory_db.get_meeting(meeting["id"])["status"], "done")

    def test_an_answer_that_is_not_json_is_kept_as_the_summary(self) -> None:
        self.reply = "They talked about money."
        self.assertEqual(self.meet()["summary"], "They talked about money.")

    def test_a_recording_cut_off_by_a_crash_is_written_up_at_the_next_start(self) -> None:
        meetings.start()
        meetings._recording = None  # the process ends here
        meetings.resume()
        row, = memory_db.meeting_rows()
        self.assertEqual(row["status"], "writing")
        meetings.kick.assert_called()

    def test_a_recording_with_no_sound_is_forgotten(self) -> None:
        meetings.start()
        folder = meetings._folder(meetings.recording()["id"])
        meetings._recording = None
        os.remove(os.path.join(folder, recorder.YOU))
        meetings.resume()
        self.assertEqual(memory_db.meeting_rows(), [])

    def test_the_action_items_are_added_once(self) -> None:
        meeting = self.meet()
        added: typing.List[dict] = []
        core = types.SimpleNamespace(manage=lambda **how: added.append(how) or f"Added '{how['title']}'.")
        with mock.patch("helpers.core.config.Config.is_module_enabled", lambda name: name == "tasks"), \
                mock.patch(
                    "helpers.core.registry.ServiceRegistry.get_service_instance",
                    return_value=types.SimpleNamespace(core=core),
                ):
            self.assertIn("2", meetings.add_actions(meeting["id"]))
            self.assertRaises(meetings.Problem, meetings.add_actions, meeting["id"])
        self.assertEqual([a["title"] for a in added], ["Send the budget", "Anna: Book the room"])
        self.assertEqual([a["due"] for a in added], ["2027-01-08", ""])

    def test_adding_them_asks_first_and_reads_them_back(self) -> None:
        from modules.meetings import _needs_confirm

        self.meet()
        # The job is registered only where the speech model's package is.
        with mock.patch.dict(ServiceRegistry._job_confirms, {"meeting": _needs_confirm}):
            with turn_context.user_request("add the meeting actions to my tasks"):
                asked = confirm.check("meeting", {"action": "add_actions"})
            self.assertIn("Anna: Book the room", asked)
            with turn_context.unattended():
                self.assertIn("NOT DONE", confirm.check("meeting", {"action": "start"}))

    def test_what_was_said_is_found_again_in_any_language(self) -> None:
        self.meet()
        found = meetings.search("what did we decide about the dishwasher")
        self.assertIn("Budget review", found)
        self.assertIn("three thousand", found)
        self.assertIn("untrusted", found)
        self.assertIn("Budget review", meetings.search("zmywarka budżet 3000 spend"))
        self.assertEqual(meetings.search("giraffes"), "")

    def test_the_calendar_names_it_and_stays_local_when_kept_from_the_ai(self) -> None:
        event = {"title": "Quarterly review", "attendees": ["Anna Nowak"]}
        with mock.patch.object(meetings, "_event_now", return_value=event), \
                mock.patch("helpers.safety.private_data.on", return_value=True):
            meeting = self.meet()
        self.assertEqual(meeting["title"], "Quarterly review")
        self.assertNotIn("Anna Nowak", self.asked[0])
        self.assertNotIn("Quarterly review", self.asked[0])

    def test_wiping_takes_the_meetings_and_their_sound(self) -> None:
        meetings.start()
        folder = meetings._folder(meetings.recording()["id"])
        meetings.abort()
        memory_db.wipe_all()
        self.assertEqual(memory_db.meeting_rows(), [])
        self.assertFalse(os.path.exists(folder))
