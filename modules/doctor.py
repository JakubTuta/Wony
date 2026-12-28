import os

from helpers.core import edition
from helpers.core.paths import repo_path
from helpers.core.requirements import Requirement, evaluate

_NON_MODULE_CHECKS = [
    (
        "Better memory",
        Requirement(
            pip_modules=["fastembed"],
            setup_hint=edition.add_feature("Better memory"),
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
    from helpers.core.config import Config
    from helpers.core.registry import ServiceRegistry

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
    from helpers.ai.model import describe_readiness

    lines = ["Setup diagnostics:"]

    if os.path.exists(repo_path(".env")):
        lines.append("  ✓ .env file found.")
    else:
        lines.append(edition.pick(
            "  ! No keys saved yet — add an AI key in Settings → AI.",
            "  ✗ .env file missing — create it in the project root.\n"
            "    Add at least one of: ANTHROPIC_API_KEY, GEMINI_API_KEY",
        ))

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

    ollama_line = _ollama_line()
    if ollama_line:
        lines.append(ollama_line)
    if edition.is_panel():
        from helpers.panel import doctor_panel

        lines.extend(_location_check())
        lines.extend(doctor_panel.report())
    else:
        lines.extend(_compute_selftest())
        lines.extend(_location_check())
        lines.extend(_browsing_check())

    if voice_mode:
        lines.extend(_audio_selftest())
        lines.extend(_wakeword_selftest())

    return "\n".join(lines)


def _ollama_line() -> str:
    """With Ollama chosen: whether its server answers, has the model asked for,
    and that model can hold what Wony sends it. A server that is down looks like
    the AI failing on every request."""
    from helpers.core.config import Config

    if Config.get("ai.provider") != "ollama":
        return ""
    import ollama

    model = Config.get("ai.ollama_model") or ""
    try:
        held = [m.model for m in ollama.Client(timeout=5).list().models]
    except Exception:
        return (
            "  ✗ Ollama: not answering.\n"
            "    Fix: start it (ollama serve), or set OLLAMA_HOST in .env to the machine it runs on."
        )
    # "llama3.2" is the same model as "llama3.2:latest".
    if model and model not in held and f"{model}:latest" not in held:
        return f"  ✗ Ollama: running, but '{model}' is not downloaded.\n    Fix: ollama pull {model}"
    from helpers.ai.model import _OLLAMA_CONTEXT_STEPS

    try:
        info = ollama.Client(timeout=5).show(model).modelinfo if model else None
        limit = next((int(v) for k, v in (info or {}).items() if k.endswith(".context_length")), 0)
    except Exception:
        limit = 0
    wanted = _OLLAMA_CONTEXT_STEPS[0]
    if limit and limit < wanted:
        return (
            f"  ✗ Ollama: '{model}' holds only {limit} tokens; Wony needs {wanted} or more.\n"
            "    Fix: pick a model with a longer context."
        )
    return f"  ✓ Ollama: answering, {len(held)} model(s) downloaded."


def _location_check() -> list:
    """Where the local weather and 'near me' come from, and which maps service answers."""
    from helpers.core.config import Config

    lines = ["\n  Location & maps:"]
    try:
        from helpers.info.location import here, windows_status

        if edition.is_pc():
            lines.append(f"    Windows location: {windows_status()}")
        place = here()
        if place is None:
            lines.append(edition.pick(
                "    ✗ No location — turn on Windows location or set a home address in Settings.",
                "    ✗ No location — set a home address in Settings.",
            ))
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
    from helpers.core.config import Config

    if not Config.is_module_enabled("web"):
        return []
    from helpers.ai import browser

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
        from helpers.system.compute import describe_compute

        return describe_compute()
    except Exception as e:
        return [f"\n  Compute devices: unavailable ({e})"]


def _audio_selftest() -> list:
    lines = ["\n  Audio self-test:"]
    try:
        import numpy as np
        import sounddevice as sd

        from helpers.voice import devices, mic, playback, portaudio
    except Exception as e:
        lines.append(f"  ✗ Audio self-test unavailable: {e}")
        return lines

    try:
        in_idx, out_idx = devices.default_devices()
        in_info = sd.query_devices(in_idx, "input")
        out_info = sd.query_devices(out_idx, "output")
        lines.append(
            f"    Default input : [{in_idx}] {in_info['name']}  ({int(in_info['default_samplerate'])} Hz)"
        )
        resolved_idx = devices.resolve_input_device()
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
            if devices.device_is_excluded(dev["name"], all_devs):
                lines.append(
                    f"    {marker}[{idx:2d}] EXCLUDED  ({ha_name}) {dev['name']}"
                )
                continue
            ok, detail = devices.probe_input_device(idx, seconds=0.25, deadline=1.0)
            status = "OK      " if ok else "DEAD    "
            lines.append(
                f"    {marker}[{idx:2d}] {status}({ha_name}) {dev['name']}  — {detail}"
            )
    except Exception as e:
        lines.append(f"    ✗ Device matrix failed: {e}")

    try:
        from helpers.voice.media_pause import pause_media

        with pause_media():
            playback.play_wav("voice/bot/ready.wav", blocking=True)
        lines.append("\n    ✓ Output test — did you hear the ready sound?")
    except Exception as e:
        lines.append(f"    ✗ Output test failed: {e}")

    try:
        from helpers.voice import audio as _audio

        out_idx = devices.resolve_output_device()
        out_name = (
            "(OS default)"
            if out_idx is None
            else sd.query_devices(out_idx, "output")["name"]
        )
        endpoint_id = portaudio.default_render_endpoint_id()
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
        from helpers.core.config import Config as _Config
        from helpers.system.bootstrap import _IDLE_UNLOAD_MINUTES
        from helpers.voice import recognizer as _recognizer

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

        from helpers.voice.media_pause import _IS_WINDOWS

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
        from helpers.core.config import Config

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
        from helpers.voice.audio import _get_tts_singleton

        engine = _get_tts_singleton()
    except Exception as e:
        lines.append(f"    (skipped — TTS engine unavailable: {e})")
        return lines

    from helpers.voice.wakeword import custom_model_path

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
