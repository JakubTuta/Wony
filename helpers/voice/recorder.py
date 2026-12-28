"""Recording a meeting: the microphone and the computer's sound, apart.

Two tracks of 16 kHz mono 16-bit sound with no header, written as it arrives, so
a crash loses seconds and leaves files that still read. Both are kept in step
with the clock: whatever a device did not deliver is silence, so a time in one
track is the same moment in the other (helpers/voice/transcripts.py relies on it).
"""
import os
import queue
import threading
import time
import typing

import numpy as np

from helpers.core.logger import logger

RATE = 16000
YOU, OTHERS = "you.pcm", "others.pcm"
MAX_SECONDS = 4 * 3600.0
# A gap smaller than this is a device's ordinary unevenness, not silence.
_GAP_SECONDS = 0.5
_BLOCK = RATE // 10


class _Track:
    def __init__(self, path: str, started: float, clock: typing.Callable[[], float]) -> None:
        self._file = open(path, "ab")
        self._started, self._clock = started, clock
        self._written = 0
        self._resampler: typing.Any = None
        self._rate = RATE
        self._lock = threading.Lock()

    def write(self, samples: np.ndarray, rate: int) -> None:
        with self._lock:
            if self._file.closed:
                return
            if rate != RATE:
                if self._resampler is None or rate != self._rate:
                    import soxr

                    self._resampler, self._rate = soxr.ResampleStream(rate, RATE, 1, dtype="float32"), rate
                samples = self._resampler.resample_chunk(samples.astype(np.float32))
            self._fill(len(samples))
            self._put(samples)

    def _fill(self, coming: int) -> None:
        missing = int((self._clock() - self._started) * RATE) - self._written - coming
        if missing > _GAP_SECONDS * RATE:
            self._put(np.zeros(missing, dtype=np.float32))

    def _put(self, samples: np.ndarray) -> None:
        self._file.write((np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes())
        self._file.flush()
        self._written += len(samples)

    def close(self) -> None:
        with self._lock:
            if not self._file.closed:
                self._fill(0)
                self._file.close()


class Recording:
    """One meeting being recorded into `folder`. Raises OSError when the
    microphone cannot be opened; `has_others` is False when the computer's own
    sound could not be captured."""

    def __init__(
        self, folder: str, on_limit: typing.Callable[[], None], clock: typing.Callable[[], float] = time.monotonic
    ) -> None:
        os.makedirs(folder, exist_ok=True)
        self.folder = folder
        self._clock = clock
        self.started = clock()
        self._stop = threading.Event()
        self._on_limit = on_limit
        self._you = _Track(os.path.join(folder, YOU), self.started, clock)
        self._others = _Track(os.path.join(folder, OTHERS), self.started, clock)
        self._loopback: typing.Any = None
        try:
            self._reader = _microphone()
        except Exception as e:
            self._you.close()
            self._others.close()
            raise OSError(f"I couldn't open the microphone: {e}") from e
        try:
            from helpers.voice import loopback

            self._loopback = loopback.Stream(self._others.write)
        except Exception as e:
            logger.log_error(str(e), "recorder.loopback")
        self.has_others = self._loopback is not None
        self._thread = threading.Thread(target=self._run, daemon=True, name="meeting-recorder")
        self._thread.start()

    def _run(self) -> None:
        followed = self._clock()
        while not self._stop.is_set():
            try:
                self._you.write(self._reader.read(), self._reader.rate)
            except queue.Empty:
                self._reopen_microphone()
            except Exception as e:
                logger.log_error(str(e), "recorder.read")
                self._stop.wait(1.0)
            now = self._clock()
            if self._loopback is not None and now - followed >= 5.0:
                followed = now
                self._loopback.follow()
            if now - self.started >= MAX_SECONDS:
                threading.Thread(target=self._on_limit, daemon=True, name="meeting-limit").start()
                return

    def _reopen_microphone(self) -> None:
        """A microphone that stopped delivering: unplugged, or the PC slept."""
        try:
            from helpers.voice import capture

            capture.capture_hub.mark_stale()
            self._reader.close()
            self._reader = _microphone()
        except Exception as e:
            logger.log_error(str(e), "recorder.reopen")
            self._stop.wait(2.0)

    def seconds(self) -> float:
        return self._clock() - self.started

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(10)
        if self._loopback is not None:
            self._loopback.close()
        try:
            self._reader.close()
        except Exception:
            pass
        self._you.close()
        self._others.close()


def _microphone() -> typing.Any:
    """A reader of the shared capture stream, so the wake word keeps hearing."""
    from helpers.voice import capture

    return capture.FrameReader(RATE, _BLOCK)


def read_track(path: str) -> np.ndarray:
    """A track's samples as float32, empty for one that is not there."""
    try:
        with open(path, "rb") as track:
            data = track.read()
    except OSError:
        return np.zeros(0, dtype=np.float32)
    # A crash can leave half a sample at the end.
    return np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
