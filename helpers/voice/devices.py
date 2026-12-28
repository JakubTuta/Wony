"""Which microphone and speaker to use, and what format the speaker takes."""
import threading
import typing

import numpy as np
import sounddevice as sd

from helpers.voice.portaudio import pa_stream_guard

# Probe tuning: short enough to not stall startup/recovery, long enough to
# average out a couple of audio blocks.
_PROBE_SECONDS = 0.35
_PROBE_DEADLINE = 1.5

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


def invalidate_input_device() -> None:
    """Forget the resolved device and mark the shared capture stream stale, so the
    linger cannot hand a dead stream to the next subscriber."""
    global _resolved_input_device
    with _resolved_input_lock:
        _resolved_input_device = None
    from helpers.voice.capture import capture_hub

    capture_hub.mark_stale()


def resolution_is_degraded() -> bool:
    """True when the OS default was a loopback and a substitute mic is in use."""
    return _resolution_degraded


def invalidate_output_device() -> None:
    global _resolved_output_device
    with _resolved_output_lock:
        _resolved_output_device = None
    from helpers.voice.playback import playback_hub

    playback_hub.mark_stale()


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
    Cached until invalidate_input_device().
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
