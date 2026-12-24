"""
openWakeWord-based wake-word listener.

Detection flow: sounddevice captures audio from the resolved input device
(see helpers.mic.resolve_input_device — trusts the OS default, no liveness
probe at resolve time) at its native sample rate, resampled to 16 kHz mono
int16 for openWakeWord. On trigger:
  1. Acquire mic.voice_session (so tray "Listen now" / hotkey can't collide)
  2. Release the mic (sounddevice stream stopped/closed)
  3. Ack + warm the voice models (helpers.audio.acknowledge_wake — shared with
     the push-to-talk path, so every way of opening a turn sounds the same)
  4. STT via faster-whisper (Recognizer.recognize_speech_from_mic)
  5. Pass transcript to employer.handle_utterance (acquires agent_lock internally)
  6. Reopen the mic stream and reset the model buffer, release voice_session

The main loop never dies on a capture error: read/open failures are
contained per-iteration, trigger cache invalidation + escalating backoff,
and — after repeated failures — a guarded PortAudio re-enumeration (see
helpers.mic.try_reinitialize_portaudio) so a device that came back (e.g. a
wireless headset powered back on) can be rediscovered without a restart.

Single-input-stream contract: the listener closes its stream before STT records.

Config keys (voice.wake_word.*):
  enabled          bool  - master switch
  phrase           str   - a built-in phrase ("hey jarvis", "alexa", "hey mycroft",
                          "hey rhasspy") or a custom one trained into
                          models/<phrase_with_underscores>.onnx
  threshold       float - detection score cutoff, 0..1 (default 0.5)

False-trigger tuning lives in the constants below (_PATIENCE_FRAMES,
_VAD_THRESHOLD, _COOLDOWN_SECONDS) rather than config.yaml — they are
developer knobs, not settings a user should have to understand to get a
working app.

Required pip packages: openwakeword onnxruntime sounddevice soxr numpy
No account or API key required.
"""

import collections
import os
import queue
import re
import threading
import time
import typing

import helpers.diagnostics as diagnostics

_FRAME_SIZE = 1280  # 80 ms at 16 kHz
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_MAX_BACKOFF = 5.0
_DEGRADED_RECHECK_INTERVAL = 300.0  # 5 min
# Consecutive FrameReader read timeouts (0.5s each) tolerated before the stream
# is considered stalled and reopened. See the read() call site.
_MAX_READ_TIMEOUTS = 4
_BUILTIN_PHRASES = {"hey jarvis", "alexa", "hey mycroft", "hey rhasspy"}
# Consecutive frames (80 ms each) that must all clear `threshold` before firing. A spoken
# wake word stays confident across frames; a clack or chirp spikes one. Preferred over a
# higher `threshold`, which the hey_wony model is too weak on real voice to survive.
_PATIENCE_FRAMES = 2
# Silero speech check (openWakeWord's own): a score is zeroed when it heard no
# speech around it. The wake-word model still runs on that audio, so this cuts
# false triggers, not CPU. Raise toward 0.7 if music or game audio triggers.
_VAD_THRESHOLD = 0.5
# The CPU saver is _SpeechGate below: webrtcvad, far cheaper than the models, keeps
# silence from reaching them. Mode 1 of 0-3 leans towards calling a sound speech.
_GATE_MODE = 1
# How much is held back while quiet and replayed when speech starts, and how long
# the models keep running after it stops, in 80 ms frames (about 1.6 s each). The
# models look back that far, so both decide whether "hey" is still in view.
_PREROLL_FRAMES = 20
_HANGOVER_FRAMES = 20
# Ignore further detections for this long after one fires — covers the tail of
# the spoken phrase still sitting in the model's buffer.
_COOLDOWN_SECONDS = 2.0
# Speex noise suppression helps in noisy/far-field rooms, but the speexdsp-ns
# package is effectively Linux-only, so it is off by default and the Model
# construction below falls back when it isn't available.
_NOISE_SUPPRESSION = False


class _SpeechGate:
    """Which frames the wake-word models need to see: speech, what led up to it
    and what trails after. Without webrtcvad, all of them."""

    def __init__(self) -> None:
        try:
            import webrtcvad

            self._vad: typing.Any = webrtcvad.Vad(_GATE_MODE)
        except ImportError:
            self._vad = None
        self._held: typing.Deque[typing.Any] = collections.deque(maxlen=_PREROLL_FRAMES)
        self._quiet = 0  # frames since speech; opens awake so the models fill up

    def feed(self, pcm16: typing.Any) -> typing.List[typing.Any]:
        """The frames to run now, oldest first: none while it stays quiet."""
        if self._vad is None:
            return [pcm16]
        # webrtcvad takes 10, 20 or 30 ms; a frame is four 20 ms pieces.
        heard = any(
            self._vad.is_speech(pcm16[start:start + 320].tobytes(), 16000)
            for start in range(0, len(pcm16) - 319, 320)
        )
        self._quiet = 0 if heard else self._quiet + 1
        if self._quiet > _HANGOVER_FRAMES:
            self._held.append(pcm16)
            return []
        frames = list(self._held) + [pcm16]
        self._held.clear()
        return frames

    def reset(self) -> None:
        self._held.clear()
        self._quiet = 0


def custom_model_path(phrase: str) -> typing.Optional[str]:
    """Where a trained model for `phrase` lives; None for a built-in phrase.

    Same naming as the training scripts and `setup.py wakeword`: "hey wony" ->
    models/hey_wony.onnx.
    """
    name = phrase.strip().lower()
    if name in _BUILTIN_PHRASES:
        return None
    stem = re.sub(r"[^a-z0-9]+", "_", name).strip("_") or "wake_word"
    return os.path.join(_REPO_ROOT, "models", stem + ".onnx")


class WakeWordListener:
    def __init__(
        self,
        employer: typing.Any,
        exit_event: typing.Optional[threading.Event] = None,
    ) -> None:
        self._employer = employer
        self._exit_event = exit_event
        self._stop_event = threading.Event()
        self._paused = threading.Event()
        self._resume_event = threading.Event()
        self._mic_released = threading.Event()
        self._mic_released.set()  # no stream open yet
        self._thread: typing.Optional[threading.Thread] = None
        self._enabled = False

        self._reader: typing.Any = None
        self._native_rate: int = 16000
        # Session tallies, reported on every detection so the false-trigger
        # rate is readable straight off the log instead of needing a count.
        self._detections = 0
        self._false_triggers = 0

        try:
            self._enabled = self._init_engine()
        except Exception as e:
            diagnostics.add("error", "WakeWord", f"Disabled — init failed: {e}", hint="Check openwakeword install and config voice.wake_word.phrase.")

    # ── Init ──────────────────────────────────────────────────────────────────

    def _init_engine(self) -> bool:
        from helpers.config import Config

        cfg = Config.get("voice.wake_word", {})
        if not cfg.get("enabled", False):
            return False

        try:
            import openwakeword
            from openwakeword.model import Model
        except ImportError:
            diagnostics.add("warning", "WakeWord", "Disabled — openwakeword not installed.", hint="Run install.bat again and tick Wake word.")
            return False

        try:
            import sounddevice  # noqa: F401
        except ImportError:
            diagnostics.add("warning", "WakeWord", "Disabled — sounddevice not installed.", hint="Run install.bat again and tick Wake word.")
            return False

        try:
            import numpy  # noqa: F401
        except ImportError:
            diagnostics.add("warning", "WakeWord", "Disabled — numpy not installed.", hint="Run install.bat again and tick Wake word.")
            return False

        phrase = cfg.get("phrase", "hey jarvis")

        # Scoped to the configured phrase: with no model_names it downloads every built-in wake word.
        try:
            import openwakeword

            openwakeword.utils.download_models(
                model_names=[phrase.strip().lower().replace(" ", "_")]
            )
        except Exception as e:
            diagnostics.add("warning", "WakeWord", f"Model download failed (offline?): {e} — continuing with cached models.")
        model_path = custom_model_path(phrase)
        self._threshold = float(cfg.get("threshold", 0.5))
        self._cooldown = _COOLDOWN_SECONDS
        self._last_trigger = 0.0

        # A missing/invalid custom model or an unrecognized phrase must never
        # silently disable wake word — fall back to a working built-in instead.
        fell_back = False
        if model_path and not os.path.exists(model_path):
            diagnostics.add(
                "error", "WakeWord",
                f"No model for '{phrase}' at {model_path} — falling back to a built-in phrase.",
                hint="Pick a built-in phrase in Settings, or train your own (docs/developers.md).",
            )
            model_path = None
            fell_back = True

        if model_path is None and phrase.lower() not in _BUILTIN_PHRASES:
            diagnostics.add(
                "warning", "WakeWord",
                f"'{phrase}' is not a built-in phrase — using 'hey jarvis' instead.",
                hint='Valid built-in phrases: "hey jarvis", "alexa", "hey mycroft", "hey rhasspy". '
                "For a custom phrase, train a model (training/train_hey_wony.ipynb or .sh).",
            )
            phrase = "hey jarvis"
            fell_back = True

        if fell_back:
            # A threshold tuned for a specific (possibly weak) custom model
            # would false-fire constantly on a different model — don't carry it over.
            self._threshold = max(self._threshold, 0.5)

        # Silero VAD check cuts false triggers from non-speech noise.
        vad_threshold = _VAD_THRESHOLD
        noise_suppression = _NOISE_SUPPRESSION
        models = [model_path] if model_path else [phrase]

        from openwakeword.model import Model

        def _build(model_list: list) -> typing.Any:
            kwargs: dict = {
                "wakeword_models": model_list,
                "inference_framework": "onnx",
                "vad_threshold": vad_threshold,
            }
            if noise_suppression:
                kwargs["enable_speex_noise_suppression"] = True
            try:
                return Model(**kwargs)
            except Exception as inner:
                # Retry without speex NS (unavailable on this platform) and/or
                # without newer kwargs (older openwakeword).
                if noise_suppression:
                    diagnostics.add("warning", "WakeWord", f"Noise suppression unavailable ({inner}) — continuing without it.")
                kwargs.pop("enable_speex_noise_suppression", None)
                try:
                    return Model(**kwargs)
                except TypeError:
                    return Model(wakeword_models=model_list, inference_framework="onnx")

        try:
            self._oww = _build(models)
        except Exception as e:
            if models == ["hey jarvis"]:
                diagnostics.add(
                    "error", "WakeWord", f"Disabled — openWakeWord init failed: {e}",
                    hint='Valid built-in phrases: "hey jarvis", "alexa", "hey mycroft", "hey rhasspy"',
                )
                return False
            diagnostics.add(
                "warning", "WakeWord",
                f"Model init failed for '{models[0]}' ({e}) — retrying with built-in 'hey jarvis'.",
            )
            phrase = "hey jarvis"
            models = [phrase]
            self._threshold = max(self._threshold, 0.5)
            try:
                self._oww = _build(models)
            except Exception as e2:
                diagnostics.add("error", "WakeWord", f"Disabled — openWakeWord init failed even with built-in fallback: {e2}")
                return False

        # Resolve the model key from the constructed model (avoids hardcoding)
        keys = (
            list(self._oww.prediction_buffer.keys())
            if hasattr(self._oww, "prediction_buffer")
            else []
        )
        if not keys:
            self._model_key = phrase.lower().replace(" ", "_")
        else:
            phrase_norm = phrase.lower().replace(" ", "_")
            self._model_key = next(
                (k for k in keys if phrase_norm in k.lower().replace(" ", "_")),
                keys[0],
            )

        diagnostics.add(
            "info", "WakeWord",
            f"Ready — listening for '{phrase}' (key: {self._model_key}, "
            f"threshold {self._threshold}, patience {_PATIENCE_FRAMES} frames).",
        )
        return True

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        if not self._enabled:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="wakeword",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._resume_event.set()  # wake a paused loop so it notices stop promptly
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)

    def pause(self) -> None:
        """Release mic so another caller can open it. Blocks until the stream is closed.

        Never gives up: proceeding while the wake-word loop still holds the
        stream would violate the single-input-stream contract, so this keeps
        waiting (logging periodically) instead of racing ahead.
        """
        if not self._enabled:
            return
        self._paused.set()
        while not self._mic_released.wait(2.0):
            diagnostics.add("warning", "WakeWord", "pause() still waiting for mic release...")

    def resume(self) -> None:
        """Let the listener reopen the mic stream."""
        self._paused.clear()
        self._resume_event.set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ── Stream lifecycle ──────────────────────────────────────────────────────

    def _open_stream(self) -> None:
        """Subscribe to the shared capture stream (see helpers.mic._CaptureHub).

        Backed by mic.FrameReader (callback-based) rather than a manual
        blocking InputStream.read() — the latter has been observed to hang
        indefinitely on some WASAPI endpoints. This does not necessarily touch
        the device: the hub reuses an already-open stream, which is why
        subscribing and unsubscribing around a voice turn is silent.
        """
        from helpers import mic

        native_rate = mic.default_input_rate()
        native_block = int(round(native_rate * _FRAME_SIZE / 16000))

        # Short read timeout so a paused/stalled loop reliably notices within
        # pause()'s 2s wait window — normal frame cadence (~80ms) never hits it.
        self._reader = mic.FrameReader(native_rate, native_block, timeout=0.5)
        self._native_rate = self._reader.rate  # shared stream's actual rate
        self._mic_released.clear()

    def _close_stream(self) -> None:
        if self._reader is not None:
            try:
                self._reader.close()
            except Exception:
                pass
            self._reader = None
        self._mic_released.set()

    # ── Main loop ─────────────────────────────────────────────────────────────

    def _run(self) -> None:
        try:
            import numpy as np

            from helpers import mic
        except ImportError:
            return

        failures = 0
        streak = 0  # consecutive frames at/above threshold (see _PATIENCE_FRAMES)
        gate = _SpeechGate()
        last_degraded_check = time.monotonic()
        read_timeouts = 0

        def _recover() -> None:
            nonlocal failures
            failures += 1
            mic._invalidate_input_device()
            # Reopening the stream is cheap and is retried on every failure; the
            # re-init is the heavy hammer (see mic._MIN_REINIT_INTERVAL for what
            # it costs), so only reach for it once reopening has clearly stopped
            # working. No-op if another stream is active or one ran recently.
            if failures >= 3:
                mic.reinitialize_portaudio_throttled()
            backoff = min(_MAX_BACKOFF, 0.5 * (2 ** (min(failures, 5) - 1)))
            time.sleep(backoff)

        def _service_reinit_request() -> None:
            """Run a reinit the output side asked for, keeping the request
            alive if a stream was still open — dropping it would leave output
            bound to a dead device until something else failed."""
            if not mic.consume_reinit_request():
                return
            if mic.try_reinitialize_portaudio():
                diagnostics.add("info", "WakeWord", "PortAudio reinitialized for output device change.")
            else:
                mic.request_portaudio_reinit()

        try:
            while not self._stop_event.is_set():
                try:
                    # Paused (STT / push-to-talk owns the mic) or suspended by
                    # the user: let go of the stream and idle until that clears.
                    if self._paused.is_set():
                        if self._reader is not None:
                            self._close_stream()
                            gate.reset()
                            streak = 0
                            read_timeouts = 0
                        # Serve reinit requests while paused too: a voice turn
                        # is exactly what pauses us, so that is when the output
                        # side hits a dead device and asks for one.
                        _service_reinit_request()
                        self._resume_event.clear()
                        # Timeout only so stop_event still gets checked periodically.
                        self._resume_event.wait(timeout=1.0)
                        continue

                    if self._reader is None:
                        try:
                            self._open_stream()
                        except Exception as e:
                            diagnostics.add("warning", "WakeWord", f"Failed to open mic stream: {e} — retrying.")
                            _recover()
                            continue

                    # Periodic upgrade check: once degraded (running on a
                    # fallback device), re-probe every few minutes so a
                    # returned preferred device (e.g. headset powered back on)
                    # gets rediscovered without waiting for a read failure.
                    now = time.monotonic()
                    if mic.resolution_is_degraded() and now - last_degraded_check > _DEGRADED_RECHECK_INTERVAL:
                        last_degraded_check = now
                        self._close_stream()
                        if mic.try_reinitialize_portaudio():
                            diagnostics.add("info", "WakeWord", "PortAudio reinitialized — re-checking for a better input device.")
                        continue

                    # Output side asked for a PortAudio reinit. This loop holds the only
                    # long-lived input stream, so only it can close and re-enumerate safely.
                    if mic.reinit_pending():
                        self._close_stream()
                        _service_reinit_request()
                        continue

                    try:
                        mono = self._reader.read()
                        read_timeouts = 0
                        if failures > 0:
                            # Recovery is audio arriving, not a stream opening: a stale endpoint
                            # reopens fine and delivers nothing, and resetting on open would
                            # keep _recover()'s re-enumeration out of reach.
                            diagnostics.add("info", "WakeWord", f"Mic capture recovered on [{mic.resolve_input_device()}].")
                            failures = 0
                    except queue.Empty:
                        # A single late block is a hiccup, not a dead device, and
                        # tearing the stream down costs more than it fixes: the
                        # reopen toggles the mic off and on, which on a wireless
                        # headset re-negotiates the link (audible in whatever
                        # else is playing). Only give up after a real stall.
                        read_timeouts += 1
                        if read_timeouts < _MAX_READ_TIMEOUTS:
                            continue
                        diagnostics.add(
                            "warning", "WakeWord",
                            f"No mic audio for {read_timeouts * self._reader.timeout:.1f}s — reopening.",
                        )
                        read_timeouts = 0
                        self._close_stream()
                        _recover()
                        continue
                    except Exception as e:
                        diagnostics.add("warning", "WakeWord", f"Mic read failed: {type(e).__name__}: {e} — reopening.")
                        read_timeouts = 0
                        self._close_stream()
                        _recover()
                        continue

                    frame16 = mic.to_16k_mono_f32(mono, self._native_rate)
                    pcm16 = np.clip(frame16 * 32768.0, -32768, 32767).astype(np.int16)
                    frames = gate.feed(pcm16)
                    if not frames:
                        streak = 0
                        continue

                    detected, score, streak = self._score_frames(frames, streak)

                    if detected:
                        streak = 0
                        trigger_now = time.monotonic()
                        if trigger_now - self._last_trigger < self._cooldown:
                            continue
                        self._last_trigger = trigger_now
                        self._detections += 1
                        # Logged to tune threshold/patience. dedupe=False: the default would
                        # fold a burst of identical scores into one line.
                        diagnostics.add(
                            "info", "WakeWord",
                            f"Detected #{self._detections} (score {score:.2f}, "
                            f"{self._false_triggers} false so far).",
                            dedupe=False,
                        )

                        if not mic.voice_session.acquire(blocking=False):
                            continue  # mic busy elsewhere (tray Listen now / hotkey)

                        self._close_stream()
                        try:
                            self._handle_detection()
                        finally:
                            mic.voice_session.release()
                            if not self._stop_event.is_set() and not self._paused.is_set():
                                gate.reset()
                                try:
                                    self._oww.reset()
                                except Exception:
                                    pass
                                try:
                                    self._open_stream()
                                except Exception as e:
                                    diagnostics.add("warning", "WakeWord", f"Failed to reopen mic after detection: {e} — recovering.")
                                    _recover()

                except Exception as e:
                    # Containment of last resort: nothing in this loop may kill
                    # the thread — a dead wake-word thread means the assistant
                    # goes permanently deaf.
                    diagnostics.add("error", "WakeWord", f"Listener loop error: {e} — recovering.")
                    self._close_stream()
                    _recover()
        finally:
            self._close_stream()

    def _score_frames(
        self, frames: typing.List[typing.Any], streak: int
    ) -> typing.Tuple[bool, float, int]:
        """(wake word heard, the score that said so, the streak so far)."""
        score = 0.0
        for frame in frames:
            scores = self._oww.predict(frame)

            # Pick score for our target model key
            score = scores.get(self._model_key)
            if score is None:
                score = max(scores.values()) if scores else 0.0

            # Require the score to hold across consecutive frames —
            # see _PATIENCE_FRAMES. This is what stops "Wony woke up
            # on its own".
            streak = streak + 1 if score >= self._threshold else 0
            if streak >= _PATIENCE_FRAMES:
                return True, score, 0
        return False, score, streak

    def _handle_detection(self) -> None:
        from helpers.audio import Audio, acknowledge_wake
        from helpers.events import clear_cancel, emit_state
        from helpers.media_pause import pause_media
        from helpers.recognizer import Recognizer

        clear_cancel()  # new session — a cancel from a prior turn must not leak in
        emit_state("listening")
        with pause_media():
            acknowledge_wake()

            text = Recognizer.recognize_speech_from_mic()
            if not text:
                from helpers.events import session_cancel
                if Recognizer.last_capture_empty and not Recognizer.last_call_failed:
                    # Woke up, then heard nothing at all — treat it as a false
                    # trigger and say nothing rather than announcing it.
                    self._false_triggers += 1
                    diagnostics.add(
                        "info", "WakeWord",
                        f"Triggered but no speech followed — false trigger "
                        f"#{self._false_triggers} of {self._detections} detections.",
                        hint="Raise voice.wake_word.threshold or patience if this happens often.",
                        dedupe=False,
                    )
                elif not session_cancel.is_set():
                    msg = "Sorry, I couldn't process that." if Recognizer.last_call_failed else "I didn't catch that."
                    Audio.play_cached(msg)
                emit_state("idle")
                return

            try:
                self._employer.handle_utterance(text)
            except SystemExit:
                from modules.employer import Employer

                if Employer._exit_hook is not None:
                    Employer._exit_hook()
                elif self._exit_event is not None:
                    self._stop_event.set()
                    self._exit_event.set()
            except Exception as e:
                diagnostics.add("error", "WakeWord", f"Utterance error: {e}")
                Audio.text_to_speech(f"Sorry, something went wrong: {e}")
            finally:
                emit_state("idle")
