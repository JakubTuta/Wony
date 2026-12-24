"""Silence is kept from the wake-word models, and nothing they need is lost:
what led up to speech is replayed, and the frames after it still run.

Run directly: python tests/test_wakeword_gate.py
"""
import os
import sys
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


class _Speech:
    """Calls a frame speech when its first sample says so."""

    def is_speech(self, data: bytes, rate: int) -> bool:
        return data[0] != 0


class TestSpeechGate(unittest.TestCase):
    def setUp(self) -> None:
        import numpy as np

        from helpers import wakeword

        self.wakeword = wakeword
        self.gate = wakeword._SpeechGate()
        self.gate._vad = _Speech()
        self.np = np

    def _frame(self, number: int, speech: bool = False):
        frame = self.np.zeros(self.wakeword._FRAME_SIZE, self.np.int16)
        frame[0::320] = 1 if speech else 0
        frame[1] = number
        return frame

    def _numbers(self, frames):
        return [int(f[1]) for f in frames]

    def test_silence_stops_reaching_the_models_and_speech_brings_back_the_lead_in(self) -> None:
        hangover = self.wakeword._HANGOVER_FRAMES
        preroll = self.wakeword._PREROLL_FRAMES
        quiet = hangover + preroll + 10
        fed = [self.gate.feed(self._frame(n)) for n in range(quiet)]

        self.assertEqual(sum(1 for frames in fed if frames), hangover)
        woken = self._numbers(self.gate.feed(self._frame(200, speech=True)))
        self.assertEqual(woken, list(range(quiet - preroll, quiet)) + [200])
        self.assertEqual(self._numbers(self.gate.feed(self._frame(201))), [201])

    def test_without_the_detector_every_frame_runs(self) -> None:
        self.gate._vad = None
        for n in range(100):
            self.assertEqual(self._numbers(self.gate.feed(self._frame(n))), [n])

    def test_a_word_heard_in_the_replayed_frames_still_counts(self) -> None:
        listener = self.wakeword.WakeWordListener.__new__(self.wakeword.WakeWordListener)
        listener._oww = mock.Mock()
        listener._oww.predict.side_effect = [{"w": 0.1}, {"w": 0.9}, {"w": 0.8}, {"w": 0.0}]
        listener._model_key, listener._threshold = "w", 0.5

        detected, score, streak = listener._score_frames([1, 2, 3, 4], 0)

        self.assertEqual((detected, score, streak), (True, 0.8, 0))


if __name__ == "__main__":
    unittest.main()
