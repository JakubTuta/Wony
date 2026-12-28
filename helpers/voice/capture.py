"""The one shared microphone stream, fanned out to whoever is listening."""
import queue
import threading
import time
import typing

import numpy as np
import sounddevice as sd

from helpers.voice.devices import resolve_input_device
from helpers.voice.portaudio import SR_TARGET, open_stream_with_retry, reinitialize_portaudio_throttled

# Process-wide arbiter for anything that wants exclusive mic access outside
# the wake-word loop's own pause()/resume() handshake (tray "Listen now",
# global push-to-talk hotkey). Non-blocking acquire — skip cleanly if busy.
voice_session = threading.Lock()


# Every block wakes Python from the audio thread. 30 ms is one speech-detection
# frame, so interrupting by voice hears a word no later than it did at 10 ms.
_HUB_BLOCK_MS = 30.0
# Hold the stream open this long after the last subscriber leaves, so the
# close-then-immediately-reopen hand-offs in a voice turn reuse it.
_HUB_LINGER_SECONDS = 5.0
# ~480ms of slack per subscriber. Dropping is preferable to ever blocking the
# PortAudio callback thread.
_HUB_QUEUE_BLOCKS = 16


class _Subscription:
    """One consumer's view of the shared capture stream.

    The hub delivers fixed _HUB_BLOCK_MS chunks; this re-blocks them into
    whatever frame count the consumer asked for.
    """

    def __init__(self, hub: "_CaptureHub", rate: int) -> None:
        self.rate = rate
        self.queue: "queue.Queue" = queue.Queue(maxsize=_HUB_QUEUE_BLOCKS)
        self._hub = hub
        self._pending: typing.List[np.ndarray] = []
        self._pending_frames = 0
        self._closed = False

    def read(self, frames: int, timeout: float) -> np.ndarray:
        """Return exactly `frames` samples. Raises queue.Empty if the device
        stalls for longer than `timeout` before the block is complete."""
        deadline = time.monotonic() + timeout
        while self._pending_frames < frames:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise queue.Empty
            block = self.queue.get(timeout=remaining)
            self._pending.append(block)
            self._pending_frames += len(block)

        buf = self._pending[0] if len(self._pending) == 1 else np.concatenate(self._pending)
        out, rest = buf[:frames], buf[frames:]
        self._pending = [rest] if len(rest) else []
        self._pending_frames = len(rest)
        return out

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._hub._unsubscribe(self)


class _CaptureHub:
    """The process-wide capture stream, fanned out to subscribers. Blocks are shared
    read-only: no consumer may change one in place."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stream: typing.Any = None
        self._guard: typing.Any = None
        self._rate = 0
        # Replaced (never mutated) under _lock so the PortAudio callback can
        # read it without taking a lock.
        self._subs: typing.Tuple[_Subscription, ...] = ()
        self._linger_timer: typing.Optional[threading.Timer] = None
        # Set when a caller reports the device as dead/changed; the stream is
        # then rebuilt as soon as the last subscriber lets go.
        self._stale = False

    # Consumer API

    def subscribe(self) -> _Subscription:
        try:
            return self._subscribe_once()
        except Exception:
            # PortAudio freezes its device list at init; after sleep or a driver restart
            # every open fails until it is re-enumerated, so retry once after that.
            # Outside _lock: the reinit takes the other hub's locks (lock-order inversion).
            if not reinitialize_portaudio_throttled():
                raise
        return self._subscribe_once()

    def _subscribe_once(self) -> _Subscription:
        with self._lock:
            self._cancel_linger()
            if self._stream is not None and self._stale and not self._subs:
                self._close_locked()
            if self._stream is None:
                self._open_locked()
                self._stale = False
            sub = _Subscription(self, self._rate)
            self._subs = self._subs + (sub,)
            return sub

    def _unsubscribe(self, sub: _Subscription) -> None:
        with self._lock:
            self._subs = tuple(s for s in self._subs if s is not sub)
            if self._subs:
                return
            if self._stale:
                self._close_locked()  # no point lingering a dead stream
            else:
                self._start_linger()

    def mark_stale(self) -> None:
        """Report the device as dead or changed. The stream is rebuilt on the
        next subscribe once every current subscriber has let go."""
        with self._lock:
            if self._stream is None:
                return
            self._stale = True
            if not self._subs:
                self._close_locked()

    def close_if_idle(self) -> bool:
        """Close the stream if nothing is subscribed (including during a
        linger). True if no stream is open afterwards.

        Must NOT be called while holding _pa_lock — see the module's
        lock-ordering rules.
        """
        with self._lock:
            self._cancel_linger()
            if self._subs:
                return False
            self._close_locked()
            return True

    @property
    def rate(self) -> int:
        return self._rate

    # Internals, all called under _lock

    def _open_locked(self) -> None:
        device = resolve_input_device()
        info = sd.query_devices(device, "input")
        rate = int(info["default_samplerate"]) or SR_TARGET
        blocksize = max(1, int(round(rate * _HUB_BLOCK_MS / 1000.0)))

        self._stream, self._guard = open_stream_with_retry(
            lambda: sd.InputStream(
                samplerate=rate, channels=1, dtype="float32",
                blocksize=blocksize, device=device, callback=self._on_data,
            )
        )
        self._rate = rate

    def _close_locked(self) -> None:
        stream, guard = self._stream, self._guard
        self._stream, self._guard = None, None
        if stream is not None:
            try:
                stream.abort()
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

    def _on_data(self, indata, frames, time_info, status) -> None:
        block = indata[:, 0].copy()
        for sub in self._subs:  # atomic tuple read — no lock on the audio thread
            try:
                sub.queue.put_nowait(block)
            except Exception:
                pass  # full — drop rather than block the PortAudio callback

    def _start_linger(self) -> None:
        self._cancel_linger()
        timer = threading.Timer(_HUB_LINGER_SECONDS, self._linger_expired)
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
            if not self._subs:
                self._close_locked()


capture_hub = _CaptureHub()


class FrameReader:
    """Reads blocks from the shared capture stream with a timeout: a blocking
    InputStream.read() hangs for good on some WASAPI devices.

    `samplerate` is the rate the caller expected; the real one is `.rate`, which
    callers must resample from. `blocksize` is scaled to keep the same duration.
    """

    def __init__(self, samplerate: int, blocksize: int, timeout: float = 3.0) -> None:
        self.timeout = timeout
        self._sub = capture_hub.subscribe()
        self.rate = self._sub.rate
        self.blocksize = (
            max(1, int(round(blocksize * self.rate / samplerate))) if samplerate else blocksize
        )

    def read(self) -> np.ndarray:
        """Return the next block. Raises queue.Empty if the device stalls."""
        return self._sub.read(self.blocksize, self.timeout)

    def close(self) -> None:
        self._sub.close()
