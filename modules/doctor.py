import os

from helpers.paths import repo_path
from helpers.requirements import Requirement, evaluate

_NON_MODULE_CHECKS = [
    (
        "Better memory",
        Requirement(
            pip_modules=["fastembed"],
            setup_hint="Run install.bat again and tick Better memory.",
        ),
        False,
    ),
    (
        "Voice",
        Requirement(
            pip_modules=[
                "kokoro_onnx",
                "espeakng_loader",
                "sounddevice",
                "soundfile",
                "soxr",
                "faster_whisper",
                "pynput",
            ],
            setup_hint="Run install.bat again and tick Voice.",
        ),
        True,
    ),
    (
        "Wake word",
        Requirement(
            pip_modules=["openwakeword", "onnxruntime", "sounddevice", "soxr", "numpy"],
            setup_hint="Run install.bat again and tick Wake word, then switch it on in Settings.",
        ),
        True,
    ),
]


def _module_checks(voice_mode: bool) -> list:
    """(label, Requirement) for every module that declared one, plus the
    non-module features. Modules are read from the registry so this never
    drifts from what the modules themselves require."""
    from helpers.registry import ServiceRegistry

    from helpers.config import Config

    # Only what the user switched on: a failing check for a feature nobody
    # asked for reads as something broken, not as something optional.
    checks = [
        (name, req)
        for name, req in sorted(ServiceRegistry.get_module_requirements().items())
        if Config.is_module_enabled(name)
    ]
    wake_word_on = bool(Config.get("voice.wake_word.enabled", False))
    checks += [
        (label, req)
        for label, req, needs_voice in _NON_MODULE_CHECKS
        if (voice_mode or not needs_voice) and (label != "Wake word" or wake_word_on)
    ]
    return checks


def run_doctor(voice_mode: bool = False) -> str:
    """Run all setup checks and return a formatted report."""
    from helpers.model import describe_readiness

    lines = ["Setup diagnostics:"]

    if os.path.exists(repo_path(".env")):
        lines.append("  ✓ .env file found.")
    else:
        lines.append("  ! No keys saved yet — add an AI key in Settings → AI.")

    if os.path.exists(repo_path("config.yaml")):
        lines.append("  ✓ config.yaml found.")
    else:
        lines.append("  ! No settings saved yet — using the defaults.")

    ai_ok, ai_msg = describe_readiness()
    prefix = "✓" if ai_ok else "✗"
    lines.append(f"  {prefix} AI: {ai_msg}")

    for label, req in _module_checks(voice_mode):
        ok, reason = evaluate(req)
        if ok:
            lines.append(f"  ✓ {label}")
        else:
            lines.append(f"  ✗ {label}: {reason}")
            if req.setup_hint:
                lines.append(f"    Fix: {req.setup_hint}")

    lines.extend(_ollama_check())
    lines.extend(_compute_selftest())
    lines.extend(_location_check())
    lines.extend(_browsing_check())

    if voice_mode:
        lines.extend(_audio_selftest())
        lines.extend(_wakeword_selftest())

    return "\n".join(lines)


def _ollama_check() -> list:
    """Whether the local model can hold what Wony sends it."""
    from helpers.config import Config

    if (Config.get("ai.provider") or "") != "ollama":
        return []
    name = Config.get("ai.ollama_model") or ""
    if not name:
        return []
    try:
        import ollama

        from helpers.model import _OLLAMA_CONTEXT_STEPS

        info = ollama.Client().show(name).modelinfo or {}
        limit = next((int(v) for k, v in info.items() if k.endswith(".context_length")), 0)
    except Exception as e:
        return [f"\n  Ollama: couldn't ask about '{name}' ({e}). Is the Ollama app running?"]
    wanted = _OLLAMA_CONTEXT_STEPS[0]
    if limit and limit < wanted:
        return [
            f"\n  Ollama: ✗ '{name}' holds only {limit} tokens; Wony needs {wanted} or more. "
            "Pick a model with a longer context."
        ]
    holds = f"; the model holds up to {limit}" if limit else ""
    return [f"\n  Ollama: ✓ Wony asks '{name}' for a context of {wanted} tokens or more{holds}."]


def _location_check() -> list:
    """Where 'near me' comes from, and which maps service answers."""
    from helpers.config import Config

    if not (Config.is_module_enabled("maps") or Config.is_module_enabled("weather")):
        return []
    lines = ["\n  Location & maps:"]
    try:
        from helpers.location import here, windows_status

        lines.append(f"    Windows location: {windows_status()}")
        place = here()
        if place is None:
            lines.append("    ✗ No location — turn on Windows location or set a home address in Settings.")
        else:
            lines.append(f"    ✓ Using: {place.source}" + (" (approximate)" if place.approximate else ""))
    except Exception as e:
        lines.append(f"    ✗ Location check failed: {e}")

    if Config.is_module_enabled("maps"):
        if os.environ.get("GOOGLE_MAPS_API_KEY"):
            from modules.maps import usage_this_month

            used = usage_this_month()
            counted = ", ".join(f"{name}: {n}" for name, n in used.items()) or "none yet"
            lines.append(f"    ✓ Google Maps key set — requests this month: {counted}")
        else:
            lines.append(
                "    . Maps uses OpenStreetMap (no ratings, live traffic or public transport). "
                "Add a Google Maps key in Settings for those."
            )
    return lines


def _browsing_check() -> list:
    from helpers.config import Config

    if not Config.is_module_enabled("web"):
        return []
    from helpers import browser

    if not browser.available():
        return ["\n  Web browsing: off — reading pages works; clicking through them needs "
                "Web browsing ticked in install.bat."]
    lines = ["\n  Web browsing: installed."]
    if (Config.get("ai.provider") or "") == "ollama":
        lines.append("    ! Local Ollama models often can't drive a browser; tasks may end with "
                     "'I couldn't finish that'.")
    return lines


def _compute_selftest() -> list:
    try:
        from helpers.compute import describe_compute

        return describe_compute()
    except Exception as e:
        return [f"\n  Compute devices: unavailable ({e})"]


def _audio_selftest() -> list:
    lines = ["\n  Audio self-test:"]
    try:
        import numpy as np
        import sounddevice as sd

        from helpers import mic
    except Exception as e:
        lines.append(f"  ✗ Audio self-test unavailable: {e}")
        return lines

    try:
        in_idx, out_idx = mic.default_devices()
        in_info = sd.query_devices(in_idx, "input")
        out_info = sd.query_devices(out_idx, "output")
        lines.append(
            f"    Default input : [{in_idx}] {in_info['name']}  ({int(in_info['default_samplerate'])} Hz)"
        )
        resolved_idx = mic.resolve_input_device()
        if resolved_idx != in_idx:
            resolved_info = sd.query_devices(resolved_idx, "input")
            lines.append(
                f"    Capture input : [{resolved_idx}] {resolved_info['name']}  ({int(resolved_info['default_samplerate'])} Hz)  (virtual default bypassed)"
            )
        lines.append(f"    Default output: [{out_idx}] {out_info['name']}")
    except Exception as e:
        lines.append(f"  ✗ Could not query devices: {e}")
        return lines

    lines.append("\n    Input device matrix (→ marks the resolved capture device):")
    try:
        all_devs = list(sd.query_devices())
        hostapis = list(sd.query_hostapis())
        for idx, dev in enumerate(all_devs):
            if dev["max_input_channels"] <= 0:
                continue
            ha_name = (
                hostapis[dev["hostapi"]]["name"]
                if dev["hostapi"] < len(hostapis)
                else "?"
            )
            marker = "→ " if idx == resolved_idx else "  "
            if mic.device_is_excluded(dev["name"], all_devs):
                lines.append(
                    f"    {marker}[{idx:2d}] EXCLUDED  ({ha_name}) {dev['name']}"
                )
                continue
            ok, detail = mic.probe_input_device(idx, seconds=0.25, deadline=1.0)
            status = "OK      " if ok else "DEAD    "
            lines.append(
                f"    {marker}[{idx:2d}] {status}({ha_name}) {dev['name']}  — {detail}"
            )
    except Exception as e:
        lines.append(f"    ✗ Device matrix failed: {e}")

    try:
        from helpers.media_pause import pause_media

        with pause_media():
            mic.play_wav("voice/bot/ready.wav", blocking=True)
        lines.append("\n    ✓ Output test — did you hear the ready sound?")
    except Exception as e:
        lines.append(f"    ✗ Output test failed: {e}")

    try:
        from helpers import audio as _audio

        out_idx = mic.resolve_output_device()
        out_name = (
            "(OS default)"
            if out_idx is None
            else sd.query_devices(out_idx, "output")["name"]
        )
        endpoint_id = mic._get_default_render_endpoint_id()
        lane_free = _audio._playback_lane.acquire(blocking=False)
        if lane_free:
            _audio._playback_lane.release()
        lines.append(
            f"    ✓ Output device — resolved: [{out_idx if out_idx is not None else 'default'}] {out_name}"
        )
        lines.append(
            f"    ✓ Default render endpoint ID: {endpoint_id or '(unavailable)'}"
        )
        lines.append(f"    ✓ Playback lane free: {lane_free}")
    except Exception as e:
        lines.append(f"    ✗ Output device report failed: {e}")

    try:
        from helpers import recognizer as _recognizer
        from helpers.config import Config as _Config

        from helpers.bootstrap import _IDLE_UNLOAD_MINUTES

        preload = bool(_Config.get("models.preload", False))
        stt_loaded = _recognizer._model is not None
        tts_loaded = _audio._tts_singleton is not None
        lines.append(
            f"    ✓ Models — preload: {preload}, idle unload after {_IDLE_UNLOAD_MINUTES:.0f} min, "
            f"STT loaded: {stt_loaded}, TTS loaded: {tts_loaded}"
        )
    except Exception as e:
        lines.append(f"    ✗ Models report failed: {e}")

    try:
        import asyncio

        from helpers.media_pause import _IS_WINDOWS

        if not _IS_WINDOWS:
            lines.append(
                "    ! Media-pause — Windows only, skipped (not running on Windows)."
            )
        else:
            try:
                from winrt.windows.media.control import (
                    GlobalSystemMediaTransportControlsSessionManager as _SessionManager,
                )

                backend_available = True
            except ImportError:
                backend_available = False

            if not backend_available:
                lines.append(
                    "    ✗ Media-pause backend (winrt) not installed — media won't be paused automatically."
                )
                lines.append("      Run install.bat again and tick Voice.")
            else:

                async def _list_sessions():
                    mgr = await _SessionManager.request_async()
                    return mgr.get_sessions()

                sessions = asyncio.run(_list_sessions())
                if not sessions:
                    lines.append(
                        "    ✓ Media-pause backend ready — no active media sessions right now."
                    )
                else:
                    lines.append(
                        f"    ✓ Media-pause backend ready — {len(sessions)} active session(s):"
                    )
                    for s in sessions:
                        try:
                            info = s.get_playback_info()
                            pausable = (
                                info.controls is not None
                                and info.controls.is_pause_enabled
                            )
                            lines.append(
                                f"        {s.source_app_user_model_id} — status: {info.playback_status}, "
                                f"pausable: {pausable}"
                            )
                        except Exception as e:
                            lines.append(f"        (session report failed: {e})")
    except Exception as e:
        lines.append(f"    ✗ Media-pause self-test failed: {e}")

    try:
        lines.append("    Recording 2s from mic...")
        sig = mic.record_16k(2)
        rms = float(np.sqrt(np.mean(sig**2)))
        bar = "#" * min(40, int(rms * 400))
        lines.append(f"    ✓ Input RMS {rms:.4f} |{bar}|")
        if rms < 0.001:
            lines.append(
                "    ! Near-silent — mic may be muted or wrong default input device."
            )
    except Exception as e:
        lines.append(f"    ✗ Input test failed: {e}")

    return lines


def _wakeword_selftest() -> list:
    """Synthesize the configured wake phrase and score it against the live
    model, independent of mic capture — isolates model/threshold problems
    from device/lifecycle problems."""
    lines = ["\n  Wake-word self-test:"]
    try:
        from helpers.config import Config

        cfg = Config.get("voice.wake_word", {}) or {}
        if not cfg.get("enabled", False):
            lines.append("    (disabled — voice.wake_word.enabled: false)")
            return lines
    except Exception as e:
        lines.append(f"    ✗ Could not read config: {e}")
        return lines

    try:
        import numpy as np
        import soxr
        from openwakeword.model import Model
    except Exception as e:
        lines.append(f"    (skipped — dependency missing: {e})")
        return lines

    try:
        from helpers.audio import _get_tts_singleton

        engine = _get_tts_singleton()
    except Exception as e:
        lines.append(f"    (skipped — TTS engine unavailable: {e})")
        return lines

    from helpers.wakeword import custom_model_path

    phrase = cfg.get("phrase", "hey jarvis")
    threshold = float(cfg.get("threshold", 0.5))
    model_path = custom_model_path(phrase)
    models = [model_path] if model_path else [phrase]

    try:
        oww = Model(wakeword_models=models, inference_framework="onnx")
    except Exception as e:
        lines.append(f"    ✗ Model load failed: {e}")
        return lines

    try:
        say = phrase.replace("_", " ")
        text = say if say.endswith(("!", ".", "?")) else f"{say}!"
        samples, sr = engine.synthesize(text)
        s16 = soxr.resample(samples, sr, 16000)
        lead = np.zeros(16000, dtype=np.float32)
        sig = np.concatenate([lead, s16, lead])
        pad = (-len(sig)) % 1280
        sig = np.pad(sig, (0, pad))

        target = phrase.lower().replace(" ", "_")
        key = None
        peak = 0.0
        for i in range(0, len(sig), 1280):
            frame = sig[i : i + 1280]
            pcm16 = np.clip(frame * 32768.0, -32768, 32767).astype(np.int16)
            scores = oww.predict(pcm16)
            if key is None and scores:
                key = next(
                    (k for k in scores if target in k.lower().replace(" ", "_")),
                    next(iter(scores)),
                )
            if key is not None:
                peak = max(peak, float(scores.get(key, 0.0)))

        status = "✓" if peak >= threshold else "✗"
        lines.append(
            f"    {status} Synthesized '{text}' → peak score {peak:.3f} (threshold {threshold})"
        )
        if peak < threshold:
            lines.append(
                "      Model/threshold problem — try lowering voice.wake_word.threshold or retraining the model."
            )
    except Exception as e:
        lines.append(f"    ✗ Self-test failed: {e}")

    return lines
