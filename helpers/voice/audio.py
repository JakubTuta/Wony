import collections
import importlib
import os
import queue
import re
import sys
import threading
import time
import typing
import urllib.request

import numpy as np

import helpers.core.diagnostics
from helpers.core.config import Config
from helpers.core.decorators import is_agent_active
from helpers.core.paths import REPO_ROOT as _REPO_ROOT
from helpers.system.compute import _GPU_FIX_HINT, select_onnx_provider


def _abs_path(path: str) -> str:
    """Resolve a config-supplied relative path against the repo root, not the process CWD."""
    return path if os.path.isabs(path) else os.path.join(_REPO_ROOT, path)


_tts_warned = False
_tts_lock = threading.Lock()  # Kokoro is not re-entrant; serialize calls

# Audio synthesized before the first sample plays, so a slow first synthesis on
# CPU does not stutter. Skipped on CUDA (see _playback).
_PREBUFFER_MS = 600

# Consecutive 30 ms speech frames before barge-in fires: long enough to ignore
# speaker bleed and a cough, short enough to feel immediate.
_BARGEIN_SUSTAIN_FRAMES = 15
# Frames kept from before the trigger as well, so the first word of an
# interruption still has its onset when it is transcribed.
_BARGEIN_LEAD_FRAMES = 10
# webrtcvad aggressiveness (0-3) for the barge-in listener and for command
# capture. 2 is the balance point: 3 clips quiet speakers, 1 trips on noise.
_VAD_AGGRESSIVENESS = 2

# Past this a capture is almost always a stuck VAD, not someone still talking.
_MAX_CAPTURE_SECONDS = 12.0

# How long the mic waits for the first word before giving up. Also the follow-up
# window after Wony asks a question (modules/employer.py).
START_TIMEOUT_SECONDS = 4.0

# Tone when a listening turn opens while muted, so it does not look broken.
_EARCON_WHEN_MUTED = True

# "auto" uses the GPU when onnxruntime has a working CUDA provider, else the
# CPU, including after a recorded CUDA failure (see _setup_onnx_provider).
_TTS_DEVICE = "auto"
_tts_singleton: typing.Optional["TTS_Engine"] = None

# One speech session plays at a time. RLock: play_cached()'s live-TTS fallback
# re-enters on the same thread.
_playback_lane = threading.RLock()

# The interrupt event of the current speech, set only while _playback_lane is held.
_active_tts_interrupt: typing.Optional[threading.Event] = None
_active_tts_interrupt_lock = threading.Lock()


def interrupt_current_speech() -> None:
    """Interrupt the currently playing TTS stream, if any."""
    with _active_tts_interrupt_lock:
        ev = _active_tts_interrupt
    if ev is not None:
        ev.set()


CACHED_CLIPS: dict[str, str] = {
    "Yes?": "voice/bot/yes.wav",
    "I'm ready!": "voice/bot/ready.wav",
    "Exiting program. o7": "voice/bot/exiting.wav",
    "Closing computer. o7": "voice/bot/closing_computer.wav",
    "I didn't catch that.": "voice/bot/didnt_catch.wav",
    "Sorry, I couldn't process that.": "voice/bot/couldnt_process.wav",
    "One moment.": "voice/bot/one_moment.wav",
}


def _resolve_kokoro_lang(voice: str) -> str:
    """Kokoro voice names are "{lang}{gender}_{name}" — "b" is British English,
    every other prefix in Wony's English-only voice set is American English."""
    return "en-gb" if voice.lower().startswith("b") else "en-us"


def _download_model_files(onnx_path: str, voices_path: str) -> None:
    """Download Kokoro model files if absent."""
    base_url = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
    files = {
        onnx_path: "kokoro-v1.0.onnx",
        voices_path: "voices-v1.0.bin",
    }
    os.makedirs(os.path.dirname(onnx_path) or ".", exist_ok=True)
    for dest, name in files.items():
        if os.path.exists(dest):
            continue
        url = base_url + name
        helpers.core.diagnostics.add("info", "TTS", f"Downloading {name} → {dest} …")
        tmp_dest = dest + ".part"
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                with open(tmp_dest, "wb") as f:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
            os.replace(tmp_dest, dest)
        except Exception:
            if os.path.exists(tmp_dest):
                os.remove(tmp_dest)
            raise
        helpers.core.diagnostics.add("info", "TTS", f"Downloaded {name}.")


def _add_nvidia_dll_dirs() -> None:
    """Register nvidia pip-wheel DLL dirs so onnxruntime's CUDA loader finds them.

    Must be called before onnxruntime/kokoro_onnx are imported.
    nvidia.* are namespace packages (__file__ is None); use __path__ to locate them.
    """
    for pkg_name in ("nvidia.cudnn", "nvidia.cublas", "nvidia.cuda_runtime"):
        try:
            pkg = importlib.import_module(pkg_name)
            pkg_root = next(iter(getattr(pkg, "__path__", [])), None)
            if not pkg_root:
                continue
            dll_dir = os.path.join(pkg_root, "bin")
            if not os.path.isdir(dll_dir):
                continue
            os.add_dll_directory(dll_dir)
            if dll_dir.lower() not in os.environ.get("PATH", "").lower():
                os.environ["PATH"] = dll_dir + os.pathsep + os.environ.get("PATH", "")
        except (ImportError, StopIteration, OSError):
            pass


def _ort_version() -> str:
    try:
        import onnxruntime as ort
        return str(ort.__version__)
    except Exception:
        return ""


def _setup_onnx_provider() -> None:
    """Set ONNX_PROVIDER env var before Kokoro() construction.

    Must be called before constructing Kokoro() since the ONNX session is built inside its constructor.
    """
    device = _TTS_DEVICE
    provider = select_onnx_provider(device)
    if provider and device != "cuda":
        # A recorded CUDA failure for this onnxruntime build skips straight to CPU.
        # An explicit voice.tts_device: cuda tries CUDA anyway.
        from helpers.core.cache import Cache
        failed = Cache.get_value("tts_cuda_failed")
        if failed and failed.get("ort_version") == _ort_version():
            helpers.core.diagnostics.add(
                "info", "TTS",
                f"Skipping CUDA (previously failed: {failed.get('reason')}) — using CPU.",
            )
            provider = None
    if provider:
        os.environ["ONNX_PROVIDER"] = provider
        helpers.core.diagnostics.add("info", "TTS", f"Using {provider} (GPU).")
    else:
        os.environ.pop("ONNX_PROVIDER", None)
        if device == "cuda":
            helpers.core.diagnostics.add("warning", "TTS", "CUDA requested but CUDAExecutionProvider unavailable — using CPU.", hint=_GPU_FIX_HINT)


_tts_last_used: float = 0.0


def _get_tts_singleton() -> "TTS_Engine":
    global _tts_singleton, _tts_last_used
    if _tts_singleton is None:
        _tts_singleton = TTS_Engine()
        # Loading counts as use, or the idle sweeper unloads a fresh engine.
        _tts_last_used = time.monotonic()
    return _tts_singleton


def warm_tts_async() -> None:
    """Kick off TTS engine load on a daemon thread if not already loaded/loading.
    Used to overlap load time with the wake ack + user speaking, when
    models.preload is off. Safe to call repeatedly."""
    if _tts_singleton is not None:
        return

    def _warm() -> None:
        with _tts_lock:
            _get_tts_singleton()

    threading.Thread(target=_warm, daemon=True, name="tts-warm").start()


def unload_tts_if_idle(idle_seconds: float) -> None:
    """Free the TTS engine if unused for idle_seconds. No-op if never loaded,
    or if it's currently in use (synthesis holds _tts_lock for its duration,
    so this can never yank the engine mid-use)."""
    global _tts_singleton
    with _tts_lock:
        if _tts_singleton is None or time.monotonic() - _tts_last_used < idle_seconds:
            return
        _tts_singleton = None
    import gc
    gc.collect()
    helpers.core.diagnostics.add("info", "TTS", "Engine unloaded (idle).")


class TTS_Engine:
    def __init__(self) -> None:
        # Must register nvidia DLL dirs before kokoro_onnx/onnxruntime import.
        if sys.platform == "win32":
            _add_nvidia_dll_dirs()

        import espeakng_loader
        from kokoro_onnx import Kokoro
        from kokoro_onnx.config import EspeakConfig

        self._voice = Config.get("voice.tts_voice", "af_heart")
        self._speed = float(Config.get("voice.speed", 1.0))
        self._volume = float(Config.get("voice.volume", 0.6))
        self._lang = _resolve_kokoro_lang(self._voice)

        onnx_path = _abs_path(Config.get("voice.model_path", "models/kokoro-v1.0.onnx"))
        voices_path = _abs_path(Config.get("voice.voices_path", "models/voices-v1.0.bin"))

        _download_model_files(onnx_path, voices_path)

        espeak_cfg = EspeakConfig(
            lib_path=espeakng_loader.get_library_path(),
            data_path=espeakng_loader.get_data_path(),
        )

        # Store for inference-time CPU fallback (cuDNN errors surface on first create() call,
        # not during session construction, so we need to be able to rebuild here too).
        self._onnx_path = onnx_path
        self._voices_path = voices_path
        self._espeak_cfg = espeak_cfg

        _setup_onnx_provider()
        try:
            self._kokoro = Kokoro(onnx_path, voices_path, espeak_config=espeak_cfg)
        except Exception as e:
            if os.environ.get("ONNX_PROVIDER", ""):
                helpers.core.diagnostics.add("warning", "TTS", f"GPU provider init failed ({e}) — retrying on CPU.", hint=_GPU_FIX_HINT)
                from helpers.core.cache import Cache
                Cache.set_value("tts_cuda_failed", {"reason": type(e).__name__, "ort_version": _ort_version()})
                os.environ.pop("ONNX_PROVIDER", None)
                self._kokoro = Kokoro(onnx_path, voices_path, espeak_config=espeak_cfg)
            else:
                raise

    def _rebuild_on_cpu(self, reason: str) -> None:
        from kokoro_onnx import Kokoro

        helpers.core.diagnostics.add("warning", "TTS", f"CUDA inference failed ({reason}) — rebuilt on CPU.", hint=_GPU_FIX_HINT)
        from helpers.core.cache import Cache
        Cache.set_value("tts_cuda_failed", {"reason": reason, "ort_version": _ort_version()})
        os.environ.pop("ONNX_PROVIDER", None)
        self._kokoro = Kokoro(self._onnx_path, self._voices_path, espeak_config=self._espeak_cfg)

    def synthesize(self, text: str) -> typing.Tuple[np.ndarray, int]:
        try:
            samples, sr = self._kokoro.create(
                text, voice=self._voice, speed=self._speed, lang=self._lang
            )
        except Exception as e:
            # Only a CUDA failure warrants a CPU rebuild; other synthesis errors would fail
            # the same way on CPU.
            msg = str(e).lower()
            if os.environ.get("ONNX_PROVIDER", "") and any(tok in msg for tok in ("cuda", "cudnn", "cublas")):
                self._rebuild_on_cpu(type(e).__name__)
                samples, sr = self._kokoro.create(
                    text, voice=self._voice, speed=self._speed, lang=self._lang
                )
            else:
                raise
        if self._volume != 1.0:
            samples = (samples * self._volume).astype(np.float32)
        return samples, sr

    def save_to_file(self, text: str, filename: str) -> None:
        import soundfile as sf

        samples, sr = self.synthesize(text)
        os.makedirs(os.path.dirname(filename) or ".", exist_ok=True)
        sf.write(filename, samples, sr)


_notify_q: "queue.Queue[str]" = queue.Queue()
_notify_dispatcher_thread: typing.Optional[threading.Thread] = None
_notify_dispatcher_lock = threading.Lock()


def _lane_busy() -> bool:
    acquired = _playback_lane.acquire(blocking=False)
    if acquired:
        _playback_lane.release()
        return False
    return True


def _ensure_notify_dispatcher() -> None:
    global _notify_dispatcher_thread
    with _notify_dispatcher_lock:
        if _notify_dispatcher_thread is not None and _notify_dispatcher_thread.is_alive():
            return
        _notify_dispatcher_thread = threading.Thread(
            target=_notify_dispatcher_loop, daemon=True, name="notify-dispatcher"
        )
        _notify_dispatcher_thread.start()


def _notify_dispatcher_loop() -> None:
    from helpers.voice import capture

    while True:
        text = _notify_q.get()
        batch = [text]
        while True:
            try:
                batch.append(_notify_q.get_nowait())
            except queue.Empty:
                break

        # Wait for any conversation and speech to finish rather than talk over them.
        while capture.voice_session.locked() or _lane_busy():
            time.sleep(0.5)

        combined = " ".join(t for t in batch if t)
        if combined:
            stream_text_to_speech([combined])


def _play_cached_wav(path: str) -> None:
    """Play a WAV file with the same interrupt-slot registration as streamed
    TTS, so tray "Stop speaking" / web `stop` can interrupt cached clips too."""
    import soundfile as sf

    from helpers.voice import playback

    samples, sr = sf.read(path, dtype="float32", always_2d=False)

    interrupt_event = threading.Event()
    with _active_tts_interrupt_lock:
        global _active_tts_interrupt
        _active_tts_interrupt = interrupt_event
    try:
        with playback.playback_session() as out:
            out.play(samples, sr, interrupt_event)
    finally:
        with _active_tts_interrupt_lock:
            if _active_tts_interrupt is interrupt_event:
                _active_tts_interrupt = None


class Audio:
    @staticmethod
    def save_text_to_file(text: str, filename: str) -> None:
        engine = _get_tts_singleton()
        engine.save_to_file(text, filename)

    @staticmethod
    def play_cached(text: str) -> None:
        """Play a pre-rendered WAV clip if available, else live TTS. Run scripts/render_voice_clips.py to generate clips."""
        if is_agent_active():
            return
        from helpers.core.cache import Cache
        if not Cache.get_audio():
            return

        with _playback_lane:
            from helpers.voice.media_pause import pause_media
            with pause_media():
                wav = CACHED_CLIPS.get(text)
                wav_path = _abs_path(wav) if wav else None
                if wav_path and os.path.exists(wav_path):
                    try:
                        _play_cached_wav(wav_path)
                        return
                    except Exception as e:
                        helpers.core.diagnostics.add("warning", "Audio", f"Cached playback failed ({e}) — falling back to TTS")

                stream_text_to_speech([text])

    @staticmethod
    def text_to_speech(
        text: str,
        interrupt_event: typing.Optional[threading.Event] = None,
    ) -> None:
        if is_agent_active():
            return
        if not text or not str(text).strip():
            return
        # Pipelined sentence-by-sentence path: first audio after one sentence's
        # synthesis instead of the whole text's.
        stream_text_to_speech([str(text)], interrupt_event)

    @staticmethod
    def notify(text: typing.Union[str, typing.List[str]]) -> None:
        """Queue a proactive background notification (timer, reminder, poller)
        to be spoken once any active conversation/speech finishes — never
        talks over the user. No-op when audio is off. Accepts a list to batch
        multiple messages under one duck."""
        from helpers.core.cache import Cache

        if not text or not Cache.get_audio():
            return
        combined = " ".join(t for t in text if t) if isinstance(text, list) else str(text)
        if not combined:
            return
        _ensure_notify_dispatcher()
        _notify_q.put(combined)

    @staticmethod
    def record_command(
        start_timeout: typing.Optional[float] = None,
        lead_in: typing.Optional[np.ndarray] = None,
    ) -> np.ndarray:
        """Record a spoken command with VAD endpointing. Returns float32 @16kHz mono.

        lead_in: audio already heard that is the start of this command."""
        from helpers.core import events
        from helpers.voice import mic

        return mic.record_until_silence(
            max_seconds=_MAX_CAPTURE_SECONDS,
            start_timeout=start_timeout if start_timeout is not None else START_TIMEOUT_SECONDS,
            silence_ms=int(Config.get("voice.stt.silence_ms", 700)),
            vad_aggressiveness=_VAD_AGGRESSIVENESS,
            cancel_event=events.session_cancel,
            lead_in=lead_in,
        )


def _split_sentences(text: str) -> typing.List[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


class BargeinListener:
    """VAD listener on the mic during playback: sustained speech sets
    `interrupt_event` to stop TTS. Its stream is closed before the caller opens one
    for STT, and what it heard (heard()) becomes the start of that capture.
    """

    def __init__(self, interrupt_event: threading.Event) -> None:
        self._interrupt = interrupt_event
        self._stop = threading.Event()
        self._thread: typing.Optional[threading.Thread] = None
        self._recent: typing.Deque[np.ndarray] = collections.deque(
            maxlen=_BARGEIN_SUSTAIN_FRAMES + _BARGEIN_LEAD_FRAMES
        )

    def heard(self) -> np.ndarray:
        """The last moments of mic audio, which hold the start of the interruption."""
        return np.concatenate(self._recent) if self._recent else np.zeros(0, dtype=np.float32)

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._listen, daemon=True, name="barge-in-vad")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _listen(self) -> None:
        try:
            from helpers.voice import mic
        except ImportError:
            return

        speech_frames = 0
        gen = mic.vad_frame_stream(self._stop, vad_aggressiveness=_VAD_AGGRESSIVENESS)
        try:
            for is_speech, frame in gen:
                self._recent.append(frame)
                if is_speech:
                    speech_frames += 1
                    if speech_frames >= _BARGEIN_SUSTAIN_FRAMES:
                        self._interrupt.set()
                        break
                else:
                    speech_frames = max(0, speech_frames - 1)
        except Exception:
            pass
        finally:
            gen.close()


def _warn_tts_unavailable(e: Exception) -> None:
    """Emit one actionable TTS failure diagnostic and reset a broken engine."""
    global _tts_warned, _tts_singleton
    if isinstance(e, ImportError):
        if not _tts_warned:
            helpers.core.diagnostics.add(
                "error", "TTS", "kokoro-onnx not installed.",
                hint="Run install.bat again and tick Voice.",
            )
            _tts_warned = True
        return
    if not _tts_warned:
        helpers.core.diagnostics.add(
            "error", "TTS", f"Unavailable: {e}",
            hint="Check voice.tts_voice / voice.model_path in config.yaml.",
        )
        _tts_warned = True
    # Engine may be broken; reset so the next call builds a fresh one.
    _tts_singleton = None


def stream_text_to_speech(
    text_gen: typing.Union[typing.Generator[str, None, None], typing.Iterable[str]],
    interrupt_event: typing.Optional[threading.Event] = None,
) -> typing.Tuple[str, typing.List[str]]:
    """Speak streamed model text sentence by sentence, synthesizing the next one
    while the current one plays. interrupt_event is checked every 50 ms, so speech
    stops mid-sentence.

    Returns (spoken_text, remaining_sentences): what was said aloud, and what was
    still buffered when interrupted.
    """
    from helpers.voice import playback, portaudio

    if interrupt_event is None:
        interrupt_event = threading.Event()

    with _playback_lane:
        # Follow the OS default output device from one session to the next.
        if portaudio.output_endpoint_stale():
            if not portaudio.try_reinitialize_portaudio():
                portaudio.request_portaudio_reinit()

        with _active_tts_interrupt_lock:
            global _active_tts_interrupt
            _active_tts_interrupt = interrupt_event

        spoken_parts: typing.List[str] = []
        pending_playback: typing.List[str] = []  # reached playback but interrupted
        pending_synth: typing.List[str] = []     # never reached playback
        buffer = ""

        # Bounded so synthesis stays only a few sentences ahead of playback.
        audio_q: "queue.Queue" = queue.Queue(maxsize=3)

        def _playback() -> None:
            interrupted = False

            prebuffer_ms = _PREBUFFER_MS
            if os.environ.get("ONNX_PROVIDER", "") == "CUDAExecutionProvider":
                prebuffer_ms = 0
            prebuffering = prebuffer_ms > 0
            prebuffered: typing.List[typing.Tuple[str, np.ndarray, int]] = []
            prebuffered_ms = 0.0

            def _emit(out, item) -> None:
                nonlocal interrupted
                sentence, samples, sr = item
                if interrupted or interrupt_event.is_set():
                    pending_playback.append(sentence)
                    return
                try:
                    if out.play(samples, sr, interrupt_event):
                        spoken_parts.append(sentence)
                    else:
                        interrupted = True
                        pending_playback.append(sentence)
                except Exception as e:
                    # Report it, ask for a PortAudio reinit, and keep draining so the producer
                    # never blocks.
                    helpers.core.diagnostics.add("error", "Audio", f"Output device failed: {e}")
                    portaudio.request_portaudio_reinit()
                    interrupted = True
                    pending_playback.append(sentence)

            def _consume(out) -> None:
                nonlocal prebuffering, prebuffered, prebuffered_ms
                while True:
                    item = audio_q.get()

                    if item is None:
                        for pending_item in prebuffered:
                            _emit(out, pending_item)
                        prebuffered = []
                        return

                    if prebuffering:
                        prebuffered.append(item)
                        prebuffered_ms += (len(item[1]) / item[2]) * 1000.0
                        if interrupted or interrupt_event.is_set() or prebuffered_ms >= prebuffer_ms:
                            prebuffering = False
                            for pending_item in prebuffered:
                                _emit(out, pending_item)
                            prebuffered = []
                        continue

                    _emit(out, item)

            # One session for the whole reply: no gap or device switch between sentences.
            try:
                with playback.playback_session() as out:
                    _consume(out)
            except Exception as e:
                # The producer blocks on a bounded audio_q, so if this thread died the reply
                # would deadlock. Keep draining to the end marker.
                helpers.core.diagnostics.add("error", "Audio", f"Playback unavailable: {e}")
                portaudio.request_portaudio_reinit()
                for sentence, _samples, _sr in iter(audio_q.get, None):
                    pending_playback.append(sentence)

        def _synth_and_queue(sentence: str) -> None:
            global _tts_last_used
            if interrupt_event.is_set():
                pending_synth.append(sentence)
                return
            if not any(ch.isalnum() for ch in sentence):
                return  # nothing phonemizable (e.g. a lone trailing emoji) — nothing to speak

            try:
                with _tts_lock:
                    engine = _get_tts_singleton()
            except Exception as e:
                _warn_tts_unavailable(e)  # engine itself is broken — reset for next call
                return

            try:
                with _tts_lock:
                    samples, sr = engine.synthesize(sentence)
                    _tts_last_used = time.monotonic()
            except Exception as e:
                # One bad fragment does not mean a broken engine: skip it and carry on.
                helpers.core.diagnostics.add("warning", "TTS", f"Skipping fragment ({e}).")
                return

            audio_q.put((sentence, samples, sr))

        from helpers.voice.media_pause import pause_media
        with pause_media():
            player = threading.Thread(target=_playback, daemon=True, name="tts-playback")
            player.start()

            try:
                for chunk in text_gen:
                    buffer += chunk
                    if interrupt_event.is_set():
                        continue  # keep buffering; remainder lands in pending below

                    sentences = _split_sentences(buffer)
                    if len(sentences) > 1:
                        buffer = sentences[-1]
                        for s in sentences[:-1]:
                            _synth_and_queue(s)

                if buffer.strip():
                    if interrupt_event.is_set():
                        pending_synth.append(buffer.strip())
                    else:
                        _synth_and_queue(buffer.strip())
                        buffer = ""
            finally:
                audio_q.put(None)
                player.join()

        with _active_tts_interrupt_lock:
            if _active_tts_interrupt is interrupt_event:
                _active_tts_interrupt = None

        return " ".join(spoken_parts), pending_playback + pending_synth


def play_earcon() -> None:
    """Short non-verbal acknowledgement tone (~120ms). Used when the wake word
    lands while audio is muted — confirms the assistant heard the user without
    a spoken "Yes?" that the mute toggle is meant to suppress."""
    from helpers.voice import playback

    sr = 24000
    duration = 0.12
    t = np.linspace(0, duration, int(sr * duration), endpoint=False)
    tone = (0.15 * np.sin(2 * np.pi * 880 * t)).astype(np.float32)
    fade = min(200, len(tone) // 4)  # short fade in/out to avoid a click
    if fade > 0:
        tone[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
        tone[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    try:
        playback.play_array(tone, sr, blocking=True)
    except Exception:
        pass


def acknowledge_wake() -> None:
    """Say aloud that a listening turn opened, then warm the models. Every path that
    opens one comes here; the caller holds a pause_media() block.

    The ack plays before the warm-up: loading faster-whisper or Kokoro holds the
    GIL, and stalled the ack by about 10 s on a cold cache.
    """
    from helpers.core.cache import Cache
    from helpers.voice.recognizer import warm_async

    if Cache.get_audio():
        Audio.play_cached("Yes?")
    elif _EARCON_WHEN_MUTED:
        # Muted: no spoken ack, but a tone still shows the turn landed.
        play_earcon()

    warm_async()
    warm_tts_async()


def preload_tts() -> None:
    """Warm the TTS engine at startup so the first response has no cold-start lag."""
    try:
        engine = _get_tts_singleton()
        engine.synthesize("warm up")  # loads ONNX session into memory, no playback needed
        helpers.core.diagnostics.add("info", "TTS", "Engine loaded.")
    except Exception as e:
        helpers.core.diagnostics.add("warning", "TTS", f"Preload failed (non-fatal): {e}")


def cleanup() -> None:
    """Release TTS resources on shutdown. Safe to call multiple times."""
    global _tts_singleton
    with _tts_lock:
        _tts_singleton = None
