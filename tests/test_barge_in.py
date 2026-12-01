"""Talking over Wony: what was said while it was being detected is not lost."""
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import numpy as np
    import webrtcvad  # noqa: F401  (record_until_silence falls back to the real mic without it)

    from helpers import audio, mic
except ImportError as e:  # voice dependencies are optional
    raise unittest.SkipTest(f"voice stack not installed: {e}")

_FRAME = 480


def _frames(*speech: bool):
    """A fake vad_frame_stream: one numbered frame per flag."""
    def fake(stop, vad_aggressiveness=2):
        for number, flag in enumerate(speech, start=1):
            yield flag, np.full(_FRAME, number, dtype=np.float32)
    return fake


class TestBargeinListener(unittest.TestCase):
    def test_it_keeps_what_it_heard_up_to_the_interruption(self) -> None:
        interrupt = threading.Event()
        listener = audio.BargeinListener(interrupt)
        speech = [False] * 5 + [True] * audio._BARGEIN_SUSTAIN_FRAMES
        with mock.patch.object(mic, "vad_frame_stream", _frames(*speech)):
            listener._listen()
        self.assertTrue(interrupt.is_set())
        heard = listener.heard()
        # The silence before the speech is there too, so the onset survives.
        self.assertEqual(len(heard), len(speech) * _FRAME)
        self.assertEqual(float(heard[-1]), float(len(speech)))

    def test_nothing_heard_is_an_empty_array(self) -> None:
        self.assertEqual(len(audio.BargeinListener(threading.Event()).heard()), 0)


class TestLeadIn(unittest.TestCase):
    def test_a_capture_starts_from_the_audio_already_heard(self) -> None:
        lead_in = np.full(_FRAME * 15, 7.0, dtype=np.float32)
        # One frame of speech, then the silence that ends it.
        later = [True] + [False] * 40
        with mock.patch.object(mic, "vad_frame_stream", _frames(*later)):
            out = mic.record_until_silence(
                start_timeout=0.0, silence_ms=0, lead_in=lead_in, min_speech_ms=0
            )
        self.assertGreaterEqual(len(out), len(lead_in))
        self.assertTrue(np.array_equal(out[: len(lead_in)], lead_in))

    def test_without_a_lead_in_a_silent_start_gives_nothing(self) -> None:
        with mock.patch.object(mic, "vad_frame_stream", _frames(*[False] * 5)):
            out = mic.record_until_silence(start_timeout=0.0)
        self.assertEqual(len(out), 0)


if __name__ == "__main__":
    unittest.main()
