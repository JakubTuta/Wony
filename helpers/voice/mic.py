"""Recording from the microphone: a fixed window, or until the speaker stops."""
import collections
import queue
import threading
import time
import typing

import numpy as np

from helpers.voice.capture import FrameReader
from helpers.voice.devices import default_input_rate, invalidate_input_device
from helpers.voice.portaudio import SR_TARGET

# Less voiced audio than this is dropped: Whisper answers near-silence with fluent filler.
_MIN_SPEECH_MS = 250


def to_16k_mono_f32(samples: np.ndarray, in_rate: int) -> np.ndarray:
    """Resample mono float32 array to 16 kHz. Uses soxr; falls back to linear interp."""
    if in_rate == SR_TARGET:
        return samples.astype(np.float32)
    try:
        import soxr
        return soxr.resample(samples.astype(np.float32), in_rate, SR_TARGET)
    except Exception:
        n = int(round(len(samples) * SR_TARGET / in_rate))
        return np.interp(
            np.linspace(0, len(samples), n, endpoint=False),
            np.arange(len(samples)),
            samples,
        ).astype(np.float32)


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
    out_frame = int(SR_TARGET * frame_ms / 1000)  # 480 samples @16k
    native_block = int(round(native * out_frame / SR_TARGET))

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
                invalidate_input_device()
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
                invalidate_input_device()
                break

            f16 = to_16k_mono_f32(mono, native)
            if len(f16) < out_frame:
                f16 = np.pad(f16, (0, out_frame - len(f16)))
            else:
                f16 = f16[:out_frame]
            pcm16 = np.clip(f16 * 32768.0, -32768, 32767).astype(np.int16)
            yield vad.is_speech(pcm16.tobytes(), SR_TARGET), f16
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
        speech_frames = max(1, len(lead_in) * 1000 // (SR_TARGET * frame_ms))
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
