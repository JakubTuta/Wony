"""Shared audio I/O. No code outside this module opens a PortAudio stream.

  input   FrameReader -> _CaptureHub          wake word, STT/VAD, barge-in
  output  playback_session() -> _PlaybackHub  clips, earcon, TTS

Input trusts the OS default device, which respects the user's routing (Sonar,
VoiceMeeter, NVIDIA Broadcast expose the processed mic as the default); it is
only overridden when the default is a loopback capture, which would hear Wony
itself and trigger the wake word.

Opening or closing a stream is audible on real hardware, so each direction has
one shared stream that lingers after its last user. Both use the device's native
mix format (WASAPI shared mode accepts nothing else) and adapt audio to it.

Rules:
- Wrap every open stream in pa_stream_guard(). It gives the thread the COM
  apartment WASAPI needs, and lets try_reinitialize_portaudio() know when no
  stream is open: re-enumerating devices destroys every open stream.
- PortAudio's device list is frozen at init, so a failed open is retried once
  after a re-enumeration (after sleep, every open fails until then).
- Lock order: never take _resolved_input_lock or _CaptureHub._lock while holding
  _pa_lock, and run a hub's open-failure reinit outside its own _lock.
"""
import collections
import contextlib
import ctypes
import os
import queue
import sys
import threading
import time
import typing

import numpy as np
import sounddevice as sd
import soundfile as sf

from helpers.core.paths import REPO_ROOT as _REPO_ROOT

_SR_TARGET = 16000

# Probe tuning: short enough to not stall startup/recovery, long enough to
# average out a couple of audio blocks.
_PROBE_SECONDS = 0.35
_PROBE_DEADLINE = 1.5

# Less voiced audio than this is dropped: Whisper answers near-silence with fluent filler.
_MIN_SPEECH_MS = 250

# Lowercase names of devices that carry system playback (loopback): the only hard capture
# exclusion. Virtual microphones (VoiceMeeter, NVIDIA Broadcast) are deliberately absent.
_LOOPBACK_PATTERNS: typing.Tuple[str, ...] = (
    "stereo mix",
    "miks stereo",
    "stereomix",
    "what u hear",
    "what you hear",
    "loopback",
    "wave out mix",
    "rec. playback",
    "miksaż",
    "summe",
    "sonar - stream",   # SteelSeries Sonar system/game mix (playback), not the mic
    "sonar - game",
    "sonar - chat",     # chat mix aggregate, not the raw mic
)

# Aggregate / mapper pseudo-devices — not real capture endpoints; never choose
# them, but they are never the OS default either.
_MAPPER_PATTERNS: typing.Tuple[str, ...] = (
    "sound mapper",
    "primary sound capture",
    "primary sound driver",
)

_resolved_input_device: typing.Optional[int] = None
_resolved_input_lock = threading.Lock()
_resolution_degraded = False

_resolved_output_device: typing.Optional[int] = None
_resolved_output_lock = threading.Lock()

# Default render endpoint at the last PortAudio (re)init, compared at playback
# time so output follows the OS default.
_pa_render_id: typing.Optional[str] = None
_reinit_requested = threading.Event()

# Process-wide arbiter for anything that wants exclusive mic access outside
# the wake-word loop's own pause()/resume() handshake (tray "Listen now",
# global push-to-talk hotkey). Non-blocking acquire — skip cleanly if busy.
voice_session = threading.Lock()

_pa_lock = threading.Lock()
_pa_stream_count = 0


def _is_loopback(name: str) -> bool:
    n = name.lower()
    return any(pat in n for pat in _LOOPBACK_PATTERNS)


def _is_excluded_input(name: str) -> bool:
    """True when a device must never be a capture source (loopback or mapper)."""
    n = name.lower()
    return any(pat in n for pat in _LOOPBACK_PATTERNS) or any(pat in n for pat in _MAPPER_PATTERNS)


def _get_extended_names(base_name: str, all_devs: typing.List[dict]) -> typing.List[str]:
    """Longer names of this device from other host APIs: MME truncates names, and
    the full WASAPI one may show it is a loopback."""
    base = base_name.strip()
    return [
        d["name"]
        for d in all_devs
        if d["max_input_channels"] > 0 and d["name"].startswith(base) and len(d["name"]) > len(base)
    ]


def device_is_excluded(name: str, all_devs: typing.List[dict]) -> bool:
    """True if `name`, or a longer form of it (the WASAPI full name), is never
    picked as a capture device."""
    if _is_excluded_input(name):
        return True
    return any(_is_excluded_input(n) for n in _get_extended_names(name, all_devs))


def default_devices() -> typing.Tuple[int, int]:
    """Return (default_input_index, default_output_index) as PortAudio sees them."""
    return sd.default.device[0], sd.default.device[1]


# Host API selection


_PREFERRED_HOSTAPI = "wasapi"


def _preferred_hostapi_index() -> typing.Optional[int]:
    """Index of the preferred host API, or None if it isn't available (non-
    Windows, or a stripped PortAudio build) — callers then fall back to
    PortAudio's own default."""
    try:
        for i, ha in enumerate(sd.query_hostapis()):
            if _PREFERRED_HOSTAPI in ha.get("name", "").lower():
                return i
    except Exception:
        pass
    return None


def _hostapi_default_device(kind: str) -> typing.Optional[int]:
    """Default input/output device index within WASAPI, or None. PortAudio's own
    default on Windows is the MME device, which resamples twice and clicks on
    virtual endpoints; WASAPI's default is the same device, undamaged.
    """
    api = _preferred_hostapi_index()
    if api is None:
        return None
    try:
        idx = sd.query_hostapis(api).get(f"default_{kind}_device", -1)
    except Exception:
        return None
    if idx is None or int(idx) < 0:
        return None
    try:
        info = sd.query_devices(int(idx))
    except Exception:
        return None
    channels = info["max_input_channels"] if kind == "input" else info["max_output_channels"]
    return int(idx) if channels > 0 else None


def output_format(device: typing.Optional[int] = None) -> typing.Tuple[int, int]:
    """Native (samplerate, channels) of the output device. WASAPI shared mode opens
    only at the endpoint's exact mix format, so playback adapts audio to the device.
    """
    if device is None:
        device = resolve_output_device()
    try:
        info = sd.query_devices(device, "output") if device is not None else sd.query_devices(kind="output")
        return int(info["default_samplerate"]), max(1, int(info["max_output_channels"]))
    except Exception:
        return 24000, 1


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


def _rank_candidate(item: typing.Tuple[int, dict]) -> typing.Tuple[int, int]:
    """WASAPI > WDM-KS > MME/DirectSound > other, then device index."""
    idx, dev = item
    ha = dev.get("hostapi", -1)
    try:
        ha_info = sd.query_hostapis(ha)
        name_lower = ha_info.get("name", "").lower()
    except Exception:
        name_lower = ""
    if "wasapi" in name_lower:
        api_rank = 0
    elif "wdm" in name_lower or "ks" in name_lower:
        api_rank = 1
    elif "mme" in name_lower or "directsound" in name_lower:
        api_rank = 2
    else:
        api_rank = 3
    return (api_rank, idx)


def _invalidate_input_device() -> None:
    """Forget the resolved device and mark the shared capture stream stale, so the
    linger cannot hand a dead stream to the next subscriber."""
    global _resolved_input_device
    with _resolved_input_lock:
        _resolved_input_device = None
    _capture_hub.mark_stale()


def resolution_is_degraded() -> bool:
    """True when the OS default was a loopback and a substitute mic is in use."""
    return _resolution_degraded


def _invalidate_output_device() -> None:
    global _resolved_output_device
    with _resolved_output_lock:
        _resolved_output_device = None
    _playback_hub.mark_stale()


def _get_default_render_endpoint_id() -> typing.Optional[str]:
    """The OS default output endpoint's ID, via one cheap COM call, or None."""
    try:
        import comtypes
        from comtypes import GUID
        from pycaw.pycaw import IMMDeviceEnumerator

        comtypes.CoInitialize()
        try:
            CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
            enumerator = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator)
            # eRender=0, eConsole=0
            device = enumerator.GetDefaultAudioEndpoint(0, 0)
            return str(device.GetId())
        finally:
            comtypes.CoUninitialize()
    except Exception:
        return None


def output_endpoint_stale() -> bool:
    """True if the OS default render device has changed since the last
    PortAudio (re)init — i.e. output is still bound to a stale/possibly-dead
    device and should be reinitialized before the next playback session."""
    if _pa_render_id is None:
        return False
    current = _get_default_render_endpoint_id()
    return current is not None and current != _pa_render_id


def request_portaudio_reinit() -> None:
    """Ask the wake-word loop to reinit PortAudio on its next idle iteration
    (it holds the only long-lived input stream, so it's the one place a
    reinit can safely run — see pa_stream_guard's stream-count == 0 rule)."""
    _reinit_requested.set()


def reinit_pending() -> bool:
    """True while a reinit request is outstanding. Lets a caller do its own
    prep (closing its stream) before consuming the request."""
    return _reinit_requested.is_set()


def consume_reinit_request() -> bool:
    """True (once) if a reinit was requested. Clears the flag."""
    if _reinit_requested.is_set():
        _reinit_requested.clear()
        return True
    return False


# PortAudio stream registry


_com_apartment = threading.local()
_COINIT_MULTITHREADED = 0x0
# The thread already joined a different apartment — someone else's CoInitialize
# got there first, which serves us just as well.
_RPC_E_CHANGED_MODE = -2147417850


def _ensure_com_apartment() -> None:
    """Give the calling thread a COM apartment before it touches PortAudio.

    Without one, every WASAPI stream started from a worker thread fails with
    paUnanticipatedHostError. A PortAudio re-init only appears to fix it, for the
    thread that ran it. Never uninitialized: the apartment has to outlive the
    thread's streams.
    """
    if getattr(_com_apartment, "ready", False):
        return
    _com_apartment.ready = True  # one attempt per thread, success or not
    if sys.platform != "win32":
        return
    try:
        hr = ctypes.windll.ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
    except Exception as e:
        import helpers.core.diagnostics
        helpers.core.diagnostics.add("warning", "Audio", f"COM init failed on {threading.current_thread().name} ({e}) — audio on this thread may fail.")
        return
    if hr < 0 and hr != _RPC_E_CHANGED_MODE:
        import helpers.core.diagnostics
        helpers.core.diagnostics.add("warning", "Audio", f"CoInitializeEx returned 0x{hr & 0xFFFFFFFF:08X} on {threading.current_thread().name} — audio on this thread may fail.")


@contextlib.contextmanager
def pa_stream_guard() -> typing.Generator[None, None, None]:
    """Hold for the full lifetime of any sounddevice stream. Enter it before the
    stream is created: it sets up the thread's COM apartment."""
    global _pa_stream_count
    _ensure_com_apartment()
    with _pa_lock:
        _pa_stream_count += 1
    try:
        yield
    finally:
        with _pa_lock:
            _pa_stream_count -= 1


_OPEN_ATTEMPTS = 3
_OPEN_RETRY_DELAY = 0.15


def _open_stream_with_retry(factory: typing.Callable[[], typing.Any]) -> typing.Tuple[typing.Any, typing.Any]:
    """Open and start a stream, retrying. Returns (stream, guard). The first open
    of a virtual or wireless device often fails while it spins up."""
    last: typing.Optional[Exception] = None
    for attempt in range(_OPEN_ATTEMPTS):
        guard = pa_stream_guard()
        guard.__enter__()
        try:
            stream = factory()
            stream.start()
            return stream, guard
        except Exception as e:
            guard.__exit__(None, None, None)
            last = e
            if attempt < _OPEN_ATTEMPTS - 1:
                time.sleep(_OPEN_RETRY_DELAY)
    raise last if last is not None else RuntimeError("stream open failed")


def try_reinitialize_portaudio() -> bool:
    """Re-enumerate PortAudio's devices. Returns False while any stream is open.

    Unthrottled, for requested reinits; recovery from a failed open uses
    reinitialize_portaudio_throttled().
    """
    global _pa_render_id
    # The hubs hold the only long-lived streams, so pa_stream_guard's count can
    # never reach zero until they let go. Done before taking _pa_lock — see the
    # module's lock-ordering rules.
    _capture_hub.close_if_idle()
    _playback_hub.close_if_idle()
    with _pa_lock:
        if _pa_stream_count > 0:
            return False
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            return False
    _invalidate_input_device()
    _invalidate_output_device()
    _pa_render_id = _get_default_render_endpoint_id()
    return True


# Floor between automatic re-inits: each one pokes every audio device on the
# machine, audible as clicks in whatever else is playing.
_MIN_REINIT_INTERVAL = 60.0
_last_reinit_time = 0.0
_reinit_throttle_lock = threading.Lock()


def reinitialize_portaudio_throttled() -> bool:
    """try_reinitialize_portaudio(), at most once per _MIN_REINIT_INTERVAL. A
    refused attempt does not use up the interval. The lock is held throughout, so
    two failing directions cannot both reinit.
    """
    global _last_reinit_time
    arrived = time.monotonic()
    with _reinit_throttle_lock:
        if _last_reinit_time > arrived:
            # Re-enumerated while we waited for the lock: the caller's retry is worth it.
            return True
        if arrived - _last_reinit_time < _MIN_REINIT_INTERVAL:
            return False
        if not try_reinitialize_portaudio():
            return False
        _last_reinit_time = time.monotonic()
        return True


# Signal probe


def probe_input_device(
    idx: int, seconds: float = _PROBE_SECONDS, deadline: float = _PROBE_DEADLINE
) -> typing.Tuple[bool, str]:
    """Open device `idx` briefly and check it delivers finite, non-silent audio.
    Returns (ok, why not). Callback-based: a blocking read can hang for good.
    """
    try:
        info = sd.query_devices(idx, "input")
    except Exception as e:
        return False, f"query failed: {e}"

    rate = int(info["default_samplerate"]) or 16000
    frames_needed = int(rate * seconds)
    collected: typing.List[np.ndarray] = []
    done = threading.Event()

    def _callback(indata, frames, time_info, status) -> None:
        if done.is_set():
            return
        collected.append(indata[:, 0].copy())
        if sum(len(c) for c in collected) >= frames_needed:
            done.set()

    with pa_stream_guard():
        stream = None
        try:
            stream = sd.InputStream(
                samplerate=rate, channels=1, dtype="float32", device=idx, callback=_callback,
            )
            stream.start()
            if not done.wait(deadline):
                return False, "timeout — device did not deliver audio"
        except Exception as e:
            return False, f"open failed: {e}"
        finally:
            if stream is not None:
                try:
                    stream.abort()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass

    if not collected:
        return False, "no audio delivered"
    samples = np.concatenate(collected)
    if not np.all(np.isfinite(samples)):
        return False, "non-finite samples (garbage device)"
    rms = float(np.sqrt(np.mean(np.square(samples))))
    # Never reject on low RMS: a headset mic idles near-silent after opening, and a quiet
    # room looks the same. Loopback devices are excluded by name instead.
    tag = "ok" if rms >= 1e-4 else "ok, quiet"
    return True, f"{tag} (rms={rms:.6f})"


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
        rate = int(info["default_samplerate"]) or _SR_TARGET
        blocksize = max(1, int(round(rate * _HUB_BLOCK_MS / 1000.0)))

        self._stream, self._guard = _open_stream_with_retry(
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


_capture_hub = _CaptureHub()


class FrameReader:
    """Reads blocks from the shared capture stream with a timeout: a blocking
    InputStream.read() hangs for good on some WASAPI devices.

    `samplerate` is the rate the caller expected; the real one is `.rate`, which
    callers must resample from. `blocksize` is scaled to keep the same duration.
    """

    def __init__(self, samplerate: int, blocksize: int, timeout: float = 3.0) -> None:
        self.timeout = timeout
        self._sub = _capture_hub.subscribe()
        self.rate = self._sub.rate
        self.blocksize = (
            max(1, int(round(blocksize * self.rate / samplerate))) if samplerate else blocksize
        )

    def read(self) -> np.ndarray:
        """Return the next block. Raises queue.Empty if the device stalls."""
        return self._sub.read(self.blocksize, self.timeout)

    def close(self) -> None:
        self._sub.close()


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

        self._stream, self._guard = _open_stream_with_retry(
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
            queued_seconds = self._pending_frames / float(self._rate or _SR_TARGET)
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


_playback_hub = _PlaybackHub()


@contextlib.contextmanager
def playback_session() -> typing.Generator[_PlaybackWriter, None, None]:
    """Exclusive use of the shared output stream for one speech session. Every
    playback path goes through this. Waits for queued audio before releasing.
    """
    writer = _playback_hub.acquire()
    try:
        yield writer
    finally:
        try:
            _playback_hub._queue_tail_ramp()
            _playback_hub._drain()
        except Exception:
            pass
        _playback_hub.release()


def device_names(kind: str) -> typing.List[str]:
    """Input or output device names for the settings page, WASAPI copies only."""
    channels = "max_input_channels" if kind == "input" else "max_output_channels"
    api = _preferred_hostapi_index()
    names: typing.List[str] = []
    for dev in sd.query_devices():
        if dev[channels] <= 0 or (api is not None and dev["hostapi"] != api):
            continue
        if kind == "input" and _is_excluded_input(dev["name"]):
            continue
        if dev["name"] not in names:
            names.append(dev["name"])
    return names


def resolve_output_device() -> typing.Optional[int]:
    """Index of the output device: voice.output_device if set, else the OS default;
    None lets sounddevice decide. Cached until PortAudio is reinitialized.
    """
    global _resolved_output_device
    with _resolved_output_lock:
        if _resolved_output_device is not None:
            return _resolved_output_device

        import helpers.core.diagnostics as diagnostics

        try:
            from helpers.core.config import Config
            override = Config.get("voice.output_device", None)
        except Exception:
            override = None

        if override is None:
            # The OS default, reached through WASAPI rather than MME.
            _resolved_output_device = _hostapi_default_device("output")
            if _resolved_output_device is not None:
                info = sd.query_devices(_resolved_output_device)
                api = sd.query_hostapis(info["hostapi"])["name"]
                diagnostics.add(
                    "info", "Audio",
                    f"Output [{_resolved_output_device}] {info['name']} via {api} "
                    f"@ {int(info['default_samplerate'])} Hz / {info['max_output_channels']}ch",
                )
            return _resolved_output_device

        try:
            if isinstance(override, int):
                info = sd.query_devices(override, "output")
                _resolved_output_device = override
                diagnostics.add("info", "Audio", f"Using configured output device [{override}] {info['name']}")
                return _resolved_output_device
            needle = str(override).lower()
            # Preferred host API first, so a name match doesn't land on the MME
            # copy of a device that also exists under WASAPI.
            api = _preferred_hostapi_index()
            devices = list(enumerate(sd.query_devices()))
            ordered = [it for it in devices if it[1]["hostapi"] == api] + [it for it in devices if it[1]["hostapi"] != api]
            for i, dev in ordered:
                if dev["max_output_channels"] > 0 and needle in dev["name"].lower():
                    _resolved_output_device = i
                    diagnostics.add("info", "Audio", f"Using configured output device [{i}] {dev['name']}")
                    return _resolved_output_device
            diagnostics.add("warning", "Audio", f"voice.output_device '{override}' not found — falling back to OS default")
        except Exception as e:
            diagnostics.add("warning", "Audio", f"voice.output_device override failed ({e}) — falling back to OS default")

        _resolved_output_device = _hostapi_default_device("output")
        return _resolved_output_device


def resolve_input_device() -> int:
    """Index of the capture device: voice.input_device (index or part of a name) if
    set, else the OS default unless that is a loopback, then the first real mic.
    Cached until _invalidate_input_device().
    """
    global _resolved_input_device, _resolution_degraded
    with _resolved_input_lock:
        if _resolved_input_device is not None:
            return _resolved_input_device

        import helpers.core.diagnostics as diagnostics

        all_devs = list(sd.query_devices())

        # Manual override
        try:
            from helpers.core.config import Config
            override = Config.get("voice.input_device", None)
        except Exception:
            override = None

        if override is not None:
            try:
                if isinstance(override, int):
                    info = sd.query_devices(override, "input")
                    _resolved_input_device = override
                    _resolution_degraded = False
                    diagnostics.add("info", "MIC", f"Using configured input device [{override}] {info['name']}")
                    return _resolved_input_device
                needle = str(override).lower()
                # Preferred host API first, so a name match doesn't land on the
                # MME copy of a device that also exists under WASAPI.
                api = _preferred_hostapi_index()
                ordered = [it for it in enumerate(all_devs) if it[1]["hostapi"] == api]
                ordered += [it for it in enumerate(all_devs) if it[1]["hostapi"] != api]
                for i, dev in ordered:
                    if dev["max_input_channels"] > 0 and needle in dev["name"].lower():
                        _resolved_input_device = i
                        _resolution_degraded = False
                        diagnostics.add("info", "MIC", f"Using configured input device [{i}] {dev['name']}")
                        return _resolved_input_device
                diagnostics.add("warning", "MIC", f"voice.input_device '{override}' not found — falling back to OS default")
            except Exception as e:
                diagnostics.add("warning", "MIC", f"voice.input_device override failed ({e}) — falling back to OS default")

        # Trust the OS default unless it carries system playback. Its WASAPI entry
        # first: native 48 kHz, a clean 3:1 down to 16 kHz.
        default_idx = _hostapi_default_device("input")
        if default_idx is None:
            default_idx = sd.default.device[0]
        try:
            default_info = sd.query_devices(default_idx, "input")
            default_name = default_info["name"]
        except Exception:
            _resolved_input_device = default_idx
            _resolution_degraded = False
            return _resolved_input_device

        if not _is_loopback(default_name) and not any(
            _is_loopback(n) for n in _get_extended_names(default_name, all_devs)
        ):
            _resolved_input_device = default_idx
            _resolution_degraded = False
            diagnostics.add("info", "MIC", f"Using OS default input [{default_idx}] '{default_name}'")
            return _resolved_input_device

        # Default is a loopback/mix — substitute the first real (non-loopback,
        # non-mapper) mic, WASAPI-preferred.
        candidates = [
            (idx, dev)
            for idx, dev in enumerate(all_devs)
            if dev["max_input_channels"] > 0 and not device_is_excluded(dev["name"], all_devs)
        ]
        candidates.sort(key=_rank_candidate)
        if candidates:
            idx, dev = candidates[0]
            _resolved_input_device = idx
            _resolution_degraded = True
            diagnostics.add(
                "warning", "MIC",
                f"OS default [{default_idx}] '{default_name}' is a loopback/mix device — "
                f"using [{idx}] '{dev['name']}' instead to avoid capturing system audio.",
            )
            return _resolved_input_device

        # No real mic found — keep the default rather than hard-break capture.
        diagnostics.add(
            "error", "MIC",
            f"OS default [{default_idx}] '{default_name}' looks like loopback and no other mic was found — "
            "using it anyway; capture may include system audio.",
        )
        _resolved_input_device = default_idx
        _resolution_degraded = True
        return _resolved_input_device


def default_input_rate() -> int:
    """Return the native sample rate of the resolved physical mic input device."""
    idx = resolve_input_device()
    info = sd.query_devices(idx, "input")
    return int(info["default_samplerate"])


def to_16k_mono_f32(samples: np.ndarray, in_rate: int) -> np.ndarray:
    """Resample mono float32 array to 16 kHz. Uses soxr; falls back to linear interp."""
    if in_rate == _SR_TARGET:
        return samples.astype(np.float32)
    try:
        import soxr
        return soxr.resample(samples.astype(np.float32), in_rate, _SR_TARGET)
    except Exception:
        n = int(round(len(samples) * _SR_TARGET / in_rate))
        return np.interp(
            np.linspace(0, len(samples), n, endpoint=False),
            np.arange(len(samples)),
            samples,
        ).astype(np.float32)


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


def record_native(seconds: float) -> typing.Tuple[np.ndarray, int]:
    """Record from the resolved mic. Returns (mono float32, native rate)."""
    native = default_input_rate()
    block = max(1, int(native * 0.05))  # 50ms blocks

    reader = FrameReader(native, block)
    native = reader.rate  # the shared stream is authoritative, not our guess
    target_frames = int(native * seconds)
    collected: typing.List[np.ndarray] = []
    total = 0
    try:
        while total < target_frames:
            try:
                chunk = reader.read()
            except queue.Empty:
                raise RuntimeError("input device stalled during record_native()")
            collected.append(chunk)
            total += len(chunk)
    finally:
        reader.close()

    if not collected:
        return np.zeros(0, dtype=np.float32), native
    recording = np.concatenate(collected)[:target_frames]
    return recording, native


def record_16k(seconds: float) -> np.ndarray:
    """Record from the default input and resample to 16 kHz mono float32."""
    raw, rate = record_native(seconds)
    return to_16k_mono_f32(raw, rate)


def vad_frame_stream(
    stop_event: threading.Event,
    vad_aggressiveness: int = 2,
) -> typing.Generator[typing.Tuple[bool, np.ndarray], None, None]:
    """Yield (is_speech, frame_16k_float32) for each 30ms mic frame until stop_event is set.

    Opens and owns a single InputStream; closes it on exit (GeneratorExit or StopIteration).
    Caller must ensure no other input stream is open (single-stream contract).
    Silently returns immediately if webrtcvad is not installed.
    """
    try:
        import webrtcvad
    except ImportError:
        return

    vad = webrtcvad.Vad(int(vad_aggressiveness))
    native = default_input_rate()
    frame_ms = 30
    out_frame = int(_SR_TARGET * frame_ms / 1000)  # 480 samples @16k
    native_block = int(round(native * out_frame / _SR_TARGET))

    reader = FrameReader(native, native_block)
    native = reader.rate  # the shared stream is authoritative, not our guess
    t0 = time.monotonic()
    delivered_ms = 0.0
    try:
        while not stop_event.is_set():
            try:
                mono = reader.read()
            except Exception:
                import helpers.core.diagnostics as diagnostics
                diagnostics.add("warning", "MIC", "Input device stalled during capture — reopening.")
                _invalidate_input_device()
                break  # device stalled — end the utterance rather than hang forever

            delivered_ms += frame_ms
            elapsed = time.monotonic() - t0
            # A healthy device delivers ~1 frame per frame_ms. If delivery has
            # fallen behind wall clock by more than half (checked only after a
            # couple of seconds to avoid false positives on stream startup),
            # the device is dribbling frames — same effective hang as
            # queue.Empty, just slow enough not to trip the read timeout.
            if elapsed >= 2.0 and delivered_ms < elapsed * 1000 * 0.5:
                import helpers.core.diagnostics as diagnostics
                diagnostics.add("warning", "MIC", "Input device delivering audio too slowly — reopening.")
                _invalidate_input_device()
                break

            f16 = to_16k_mono_f32(mono, native)
            if len(f16) < out_frame:
                f16 = np.pad(f16, (0, out_frame - len(f16)))
            else:
                f16 = f16[:out_frame]
            pcm16 = np.clip(f16 * 32768.0, -32768, 32767).astype(np.int16)
            yield vad.is_speech(pcm16.tobytes(), _SR_TARGET), f16
    finally:
        reader.close()


def record_until_silence(
    max_seconds: float = 12.0,
    start_timeout: float = 4.0,
    silence_ms: int = 700,
    vad_aggressiveness: int = 2,
    preroll_ms: int = 300,
    cancel_event: typing.Optional[threading.Event] = None,
    min_speech_ms: int = _MIN_SPEECH_MS,
    lead_in: typing.Optional[np.ndarray] = None,
) -> np.ndarray:
    """Record until trailing silence (webrtcvad). Returns 16 kHz mono float32,
    empty if no speech began; a fixed 3 s window without webrtcvad.

    start_timeout: give up if no speech begins within this.
    silence_ms: trailing silence that ends the utterance.
    preroll_ms: audio kept from before the speech onset.
    cancel_event: aborts and returns empty, never a half capture.
    lead_in: speech already heard that is the start of this one (a barge-in).
    min_speech_ms: discard unless this much was *voiced*. The pre-roll and silence
        make even a door slam about a second long, which Whisper turns into
        confident nonsense.

    Deadlines are wall-clock, so a slow mic cannot stretch the window. No other
    input stream may be open.
    """
    try:
        import webrtcvad
        del webrtcvad
    except ImportError:
        return record_16k(3)

    frame_ms = 30
    preroll_frames = max(1, int(preroll_ms / frame_ms))
    silence_needed_s = silence_ms / 1000.0

    ring: typing.Deque[np.ndarray] = collections.deque(maxlen=preroll_frames)
    voiced: typing.List[np.ndarray] = []
    started = False
    speech_frames = 0
    last_voice_t = 0.0

    t0 = time.monotonic()
    if lead_in is not None and len(lead_in):
        voiced.append(lead_in)
        started = True
        speech_frames = max(1, len(lead_in) * 1000 // (_SR_TARGET * frame_ms))
        last_voice_t = t0

    stop = threading.Event()
    gen = vad_frame_stream(stop, vad_aggressiveness)
    try:
        for is_speech, f16 in gen:
            now = time.monotonic()

            if cancel_event is not None and cancel_event.is_set():
                voiced = []
                break
            if now - t0 >= max_seconds:
                break
            if not started and now - t0 >= start_timeout:
                break

            if not started:
                ring.append(f16)
                if is_speech:
                    started = True
                    speech_frames = 1
                    voiced.extend(ring)
                    ring.clear()
                    last_voice_t = now
            else:
                voiced.append(f16)
                if is_speech:
                    speech_frames += 1
                    last_voice_t = now
                elif now - last_voice_t >= silence_needed_s:
                    break
    finally:
        gen.close()
        stop.set()

    if not voiced:
        return np.zeros(0, dtype=np.float32)

    speech_ms = speech_frames * frame_ms
    if speech_ms < min_speech_ms:
        import helpers.core.diagnostics as diagnostics
        diagnostics.add(
            "info", "MIC",
            f"Discarded capture — only {speech_ms}ms of speech (need {min_speech_ms}ms).",
        )
        return np.zeros(0, dtype=np.float32)

    return np.concatenate(voiced).astype(np.float32)
