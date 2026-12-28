"""The one shared output stream, and playing audio through it."""
import collections
import contextlib
import os
import threading
import time
import typing

import numpy as np
import sounddevice as sd
import soundfile as sf

from helpers.core.paths import REPO_ROOT as _REPO_ROOT
from helpers.voice.devices import output_format, resolve_output_device
from helpers.voice.portaudio import SR_TARGET, open_stream_with_retry, reinitialize_portaudio_throttled


def adapt_for_output(samples: np.ndarray, sr: int, target_sr: int, target_ch: int) -> np.ndarray:
    """Resample `samples` to `target_sr` (soxr VHQ) and lay it out over `target_ch`
    channels: mono goes to the front pair, surround channels stay silent."""
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    samples = samples.astype(np.float32, copy=False)

    if sr != target_sr and len(samples):
        try:
            import soxr
            samples = soxr.resample(samples, sr, target_sr, quality="VHQ").astype(np.float32)
        except Exception:
            n = int(round(len(samples) * target_sr / sr))
            samples = np.interp(
                np.linspace(0, len(samples), n, endpoint=False),
                np.arange(len(samples)),
                samples,
            ).astype(np.float32)

    if target_ch <= 1:
        return samples.reshape(-1, 1)
    out = np.zeros((len(samples), target_ch), dtype=np.float32)
    out[:, 0] = samples
    out[:, 1] = samples
    return out


_FADE_MS = 5.0


def fade_edges(block: np.ndarray, sr: int, fade_in: bool = False, fade_out: bool = False) -> np.ndarray:
    """Ramp the first/last 5 ms to silence: starting or stopping on a non-zero
    sample is an audible click."""
    n = int(sr * _FADE_MS / 1000.0)
    if n <= 0 or len(block) < 2 * n or not (fade_in or fade_out):
        return block
    block = block.copy()
    ramp = np.linspace(0.0, 1.0, n, dtype=np.float32).reshape(-1, 1)
    if fade_in:
        block[:n] *= ramp
    if fade_out:
        block[-n:] *= ramp[::-1]
    return block


# Shared playback stream

# Long enough to span an entire voice turn — wake ack, up to 12s of listening,
# then the reply — so one turn costs one device open instead of three.
_PLAYBACK_LINGER_SECONDS = 20.0
# Audio queued ahead of the device. Bounds how long an interrupt takes to go
# quiet, and how much slack there is for a slow synthesis step.
_PLAYBACK_HIGH_WATER_MS = 250.0
_PLAYBACK_CHUNK_MS = 50.0
# How long the queue may fail to drain at all before the device is declared
# dead. Generous — normal back-pressure drains continuously.
_PLAYBACK_STALL_SECONDS = 5.0


class _PlaybackWriter:
    """Handle for writing to the shared output stream. Holds the writer lock, so
    nothing interleaves into a reply."""

    def __init__(self, hub: "_PlaybackHub") -> None:
        self._hub = hub
        self._first_write = True

    @property
    def samplerate(self) -> int:
        return self._hub.samplerate

    @property
    def channels(self) -> int:
        return self._hub.channels

    def play(
        self,
        samples: np.ndarray,
        sr: int,
        interrupt_event: typing.Optional[threading.Event] = None,
    ) -> bool:
        """Adapt `samples` to the device and queue them, blocking while the queue is
        full. Returns False if interrupted; the queue is then ramped to zero.
        """
        arr = adapt_for_output(samples, sr, self.samplerate, self.channels)
        if self._first_write:
            # Coming off silence: ramp in so the DAC doesn't step off zero.
            arr = fade_edges(arr, self.samplerate, fade_in=True)
            self._first_write = False

        chunk = max(1, int(self.samplerate * _PLAYBACK_CHUNK_MS / 1000.0))
        for i in range(0, len(arr), chunk):
            if not self._hub._submit(arr[i : i + chunk], interrupt_event):
                self._hub._cut()
                return False
        return True


class _PlaybackHub:
    """The process-wide output stream. The callback emits silence when nothing is
    queued, so the stream stays open between clips and an underrun is only a gap.
    """

    def __init__(self) -> None:
        # Lock order is _writer_lock → _lock → _buf_lock. acquire() takes them
        # in that order, so anything holding _lock (mark_stale, close_if_idle,
        # the linger timer) may only ever try _writer_lock non-blocking.
        self._lock = threading.RLock()
        self._writer_lock = threading.RLock()
        self._buf_lock = threading.Lock()
        self._stream: typing.Any = None
        self._guard: typing.Any = None
        self._rate = 0
        self._channels = 0
        self._pending: typing.Deque[np.ndarray] = collections.deque()
        self._pending_frames = 0
        self._last_frame: typing.Optional[np.ndarray] = None
        self._linger_timer: typing.Optional[threading.Timer] = None
        self._stale = False

    @property
    def samplerate(self) -> int:
        return self._rate

    @property
    def channels(self) -> int:
        return self._channels

    # Consumer API

    def acquire(self) -> _PlaybackWriter:
        """Take the writer lock and make sure the stream is open."""
        self._writer_lock.acquire()
        try:
            try:
                self._ensure_open()
            except Exception:
                # Same stale-device-list recovery as _CaptureHub.subscribe().
                # Outside _lock for the same lock-ordering reason.
                if not reinitialize_portaudio_throttled():
                    raise
                self._ensure_open()
            return _PlaybackWriter(self)
        except Exception:
            self._writer_lock.release()
            raise

    def _ensure_open(self) -> None:
        with self._lock:
            self._cancel_linger()
            if self._stream is not None and self._stale:
                self._close_locked()
            if self._stream is None:
                self._open_locked()
                self._stale = False

    def release(self) -> None:
        with self._lock:
            if self._stale:
                self._close_locked()
            else:
                self._start_linger()
        self._writer_lock.release()

    def mark_stale(self) -> None:
        """Report the endpoint as changed. Rebuilt on the next acquire."""
        with self._lock:
            if self._stream is None:
                return
            self._stale = True
            if self._writer_lock.acquire(blocking=False):
                try:
                    self._close_locked()
                finally:
                    self._writer_lock.release()

    def close_if_idle(self) -> bool:
        """Close the stream if nobody is writing (including during a linger).

        Must NOT be called while holding _pa_lock — see the module's
        lock-ordering rules.
        """
        with self._lock:
            self._cancel_linger()
            if not self._writer_lock.acquire(blocking=False):
                return False
            try:
                self._close_locked()
            finally:
                self._writer_lock.release()
            return True

    # Internals

    def _open_locked(self) -> None:
        import helpers.core.diagnostics

        device = resolve_output_device()
        self._rate, self._channels = output_format(device)
        with self._buf_lock:
            self._pending.clear()
            self._pending_frames = 0
            self._last_frame = None

        self._stream, self._guard = open_stream_with_retry(
            lambda: sd.OutputStream(
                samplerate=self._rate, channels=self._channels, dtype="float32",
                device=device, callback=self._on_data,
            )
        )
        helpers.core.diagnostics.add(
            "info", "Audio",
            f"Output stream open @ {self._rate} Hz / {self._channels}ch.",
        )

    def _close_locked(self) -> None:
        stream, guard = self._stream, self._guard
        self._stream, self._guard = None, None
        if stream is not None:
            try:
                stream.stop()  # drain what's queued rather than cutting the DAC
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if guard is not None:
            try:
                guard.__exit__(None, None, None)
            except Exception:
                pass

    def _on_data(self, outdata, frames, time_info, status) -> None:
        filled = 0
        with self._buf_lock:
            while filled < frames and self._pending:
                block = self._pending[0]
                take = min(frames - filled, len(block))
                outdata[filled : filled + take] = block[:take]
                if take == len(block):
                    self._pending.popleft()
                else:
                    self._pending[0] = block[take:]
                self._pending_frames -= take
                filled += take
        if filled < frames:
            outdata[filled:] = 0

    def _submit(
        self, block: np.ndarray, interrupt_event: typing.Optional[threading.Event]
    ) -> bool:
        high_water = int(self._rate * _PLAYBACK_HIGH_WATER_MS / 1000.0)
        stall_deadline = time.monotonic() + _PLAYBACK_STALL_SECONDS
        lowest_seen: typing.Optional[int] = None
        while True:
            if interrupt_event is not None and interrupt_event.is_set():
                return False
            with self._buf_lock:
                if self._pending_frames <= high_water:
                    self._pending.append(block)
                    self._pending_frames += len(block)
                    if len(block):
                        self._last_frame = block[-1].copy()
                    return True
                pending_now = self._pending_frames

            # Back-pressure is normal; the callback draining nothing at all is
            # not. Without this a dead output device would block the speaking
            # thread forever instead of surfacing as a device failure.
            if lowest_seen is None or pending_now < lowest_seen:
                lowest_seen = pending_now
                stall_deadline = time.monotonic() + _PLAYBACK_STALL_SECONDS
            elif time.monotonic() > stall_deadline:
                self._stale = True
                raise RuntimeError("output stream stopped consuming audio")
            time.sleep(0.005)

    def _cut(self) -> None:
        """Drop queued audio, keeping a short ramp so it ends at zero."""
        n = max(1, int(self._rate * _FADE_MS / 1000.0))
        with self._buf_lock:
            head = self._pending[0] if self._pending else None
            self._pending.clear()
            self._pending_frames = 0
            self._last_frame = None
            if head is None or not len(head):
                return
            take = min(n, len(head))
            ramp = np.linspace(1.0, 0.0, take, dtype=np.float32).reshape(-1, 1)
            self._pending.append(head[:take] * ramp)
            self._pending_frames = take

    def _queue_tail_ramp(self) -> None:
        """End on a ramp to zero if the last sample written wasn't silent."""
        with self._buf_lock:
            frame = self._last_frame
            if frame is None or not np.any(frame):
                return
            n = max(1, int(self._rate * _FADE_MS / 1000.0))
            ramp = np.linspace(1.0, 0.0, n, dtype=np.float32).reshape(-1, 1)
            self._pending.append(frame.reshape(1, -1) * ramp)
            self._pending_frames += n
            self._last_frame = None

    def _drain(self, interrupt_event: typing.Optional[threading.Event] = None) -> None:
        with self._buf_lock:
            queued_seconds = self._pending_frames / float(self._rate or SR_TARGET)
        # Bounded by what is actually queued, so a stalled device ends the wait
        # instead of holding the caller forever.
        deadline = time.monotonic() + queued_seconds + _PLAYBACK_STALL_SECONDS
        while True:
            if interrupt_event is not None and interrupt_event.is_set():
                return
            with self._buf_lock:
                if self._pending_frames <= 0:
                    break
            if time.monotonic() > deadline:
                self._stale = True
                break
            time.sleep(0.01)
        # The device still holds whatever the callback already collected.
        try:
            latency = float(self._stream.latency) if self._stream is not None else 0.0
        except Exception:
            latency = 0.0
        time.sleep(min(0.5, max(0.02, latency)))

    def _start_linger(self) -> None:
        self._cancel_linger()
        timer = threading.Timer(_PLAYBACK_LINGER_SECONDS, self._linger_expired)
        timer.daemon = True
        self._linger_timer = timer
        timer.start()

    def _cancel_linger(self) -> None:
        if self._linger_timer is not None:
            self._linger_timer.cancel()
            self._linger_timer = None

    def _linger_expired(self) -> None:
        with self._lock:
            self._linger_timer = None
            if self._writer_lock.acquire(blocking=False):
                try:
                    self._close_locked()
                finally:
                    self._writer_lock.release()


playback_hub = _PlaybackHub()


@contextlib.contextmanager
def playback_session() -> typing.Generator[_PlaybackWriter, None, None]:
    """Exclusive use of the shared output stream for one speech session. Every
    playback path goes through this. Waits for queued audio before releasing.
    """
    writer = playback_hub.acquire()
    try:
        yield writer
    finally:
        try:
            playback_hub._queue_tail_ramp()
            playback_hub._drain()
        except Exception:
            pass
        playback_hub.release()


def _play(data: np.ndarray, sr: int, blocking: bool) -> None:
    def _do_play() -> None:
        try:
            with playback_session() as out:
                out.play(data, sr)
        except Exception as e:
            import helpers.core.diagnostics
            helpers.core.diagnostics.add("warning", "Audio", f"Playback failed: {e}")

    if blocking:
        _do_play()
    else:
        threading.Thread(target=_do_play, daemon=True).start()


def play_wav(filename: str, blocking: bool = False) -> None:
    """Play a WAV file; relative paths are against the repo root. blocking=False
    plays on a daemon thread."""
    if not os.path.isabs(filename):
        filename = os.path.join(_REPO_ROOT, filename)
    data, sr = sf.read(filename, dtype="float32", always_2d=False)
    _play(data, sr, blocking)


def play_array(samples: np.ndarray, sr: int, blocking: bool = True) -> None:
    """Play a float32 array; blocking=False plays on a daemon thread."""
    _play(samples, sr, blocking)
