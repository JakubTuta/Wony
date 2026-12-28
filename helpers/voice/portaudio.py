"""PortAudio itself: the count of open streams and re-reading the device list.

  input   FrameReader -> capture_hub          wake word, STT/VAD, barge-in
  output  playback_session() -> playback_hub  clips, earcon, TTS

No code outside devices, capture and playback opens a PortAudio stream.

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
- Lock order: never take devices._resolved_input_lock or capture._CaptureHub._lock
  while holding _pa_lock, and run a hub's open-failure reinit outside its own _lock.
"""
import contextlib
import ctypes
import sys
import threading
import time
import typing

import sounddevice as sd

# The rate the speech models take.
SR_TARGET = 16000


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


_pa_lock = threading.Lock()
_pa_stream_count = 0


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


def open_stream_with_retry(factory: typing.Callable[[], typing.Any]) -> typing.Tuple[typing.Any, typing.Any]:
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


# Default render endpoint at the last PortAudio (re)init, compared at playback
# time so output follows the OS default.
_pa_render_id: typing.Optional[str] = None


def default_render_endpoint_id() -> typing.Optional[str]:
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
    current = default_render_endpoint_id()
    return current is not None and current != _pa_render_id


_reinit_requested = threading.Event()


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


def try_reinitialize_portaudio() -> bool:
    """Re-enumerate PortAudio's devices. Returns False while any stream is open.

    Unthrottled, for requested reinits; recovery from a failed open uses
    reinitialize_portaudio_throttled().
    """
    global _pa_render_id
    from helpers.voice import capture, devices, playback

    # The hubs hold the only long-lived streams, so pa_stream_guard's count can
    # never reach zero until they let go. Done before taking _pa_lock — see the
    # module's lock-ordering rules.
    capture.capture_hub.close_if_idle()
    playback.playback_hub.close_if_idle()
    with _pa_lock:
        if _pa_stream_count > 0:
            return False
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            return False
    devices.invalidate_input_device()
    devices.invalidate_output_device()
    _pa_render_id = default_render_endpoint_id()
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
