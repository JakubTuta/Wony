import os
import platform
import shutil

from helpers.paths import repo_path
from helpers.requirements import Requirement, evaluate

_NON_MODULE_CHECKS = [
    (
        "Better memory",
        Requirement(
            pip_modules=["fastembed"],
            setup_hint="pip install -r requirements/semantic.txt",
        ),
    ),
]

# Below this, the device is one heavy process away from the OOM killer.
_MIN_FREE_RAM_MB = 250

# Enough headroom for logs, the SQLite database, and a pip upgrade.
_MIN_FREE_DISK_MB = 500


def _module_checks() -> list:
    """(label, Requirement) for every module that declared one, plus the
    non-module features. Modules are read from the registry so this never
    drifts from what the modules themselves require."""
    from helpers.config import Config
    from helpers.registry import ServiceRegistry

    # Only what the user switched on: a failing check for a feature nobody
    # asked for reads as something broken, not as something optional.
    checks = [
        (name, req)
        for name, req in sorted(ServiceRegistry.get_module_requirements().items())
        if Config.is_module_enabled(name)
    ]
    checks += list(_NON_MODULE_CHECKS)
    return checks


def run_doctor() -> str:
    """Run all setup checks and return a formatted report."""
    from helpers.model import describe_readiness

    lines = ["Setup diagnostics:"]

    if os.path.exists(repo_path(".env")):
        lines.append("  ✓ .env file found.")
    else:
        lines.append("  ✗ .env file missing — create it in the project root.")
        lines.append("    Add at least one of: ANTHROPIC_API_KEY, GEMINI_API_KEY")

    if os.path.exists(repo_path("config.yaml")):
        lines.append("  ✓ config.yaml found.")
    else:
        lines.append(
            "  ! config.yaml missing — using config.example.yaml defaults.\n"
            "    Copy it: cp config.example.yaml config.yaml"
        )

    ai_ok, ai_msg = describe_readiness()
    prefix = "✓" if ai_ok else "✗"
    lines.append(f"  {prefix} AI: {ai_msg}")

    ollama_line = _ollama_line()
    if ollama_line:
        lines.append(ollama_line)

    for label, req in _module_checks():
        ok, reason = evaluate(req)
        if ok:
            lines.append(f"  ✓ {label}")
        else:
            lines.append(f"  ✗ {label}: {reason}")
            if req.setup_hint:
                lines.append(f"    Fix: {req.setup_hint}")

    lines.append(_screen_line())

    lines.append(_sleep_line())

    raspotify = _raspotify_line()
    if raspotify:
        lines.append(raspotify)

    lines.extend(_platform_checks())

    return "\n".join(lines)


def _ollama_line() -> str:
    """With Ollama chosen: whether its server answers, has the model asked for,
    and that model can hold what Wony sends it. A server that is down looks like
    the AI failing on every request."""
    from helpers.config import Config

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
    from helpers.model import _OLLAMA_CONTEXT_STEPS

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


def _screen_line() -> str:
    """The touch panel is a native app run by system packages, and a missing
    package is silent: the assistant answers fine and the display has nothing
    to show."""
    from helpers import autostart, screen

    missing = screen.missing_packages()
    if screen.panel_command("") is None or missing:
        if screen.debian_version() is None:
            return (
                "  ! Touch panel: not available on this machine. It runs on Raspberry Pi OS Trixie;\n"
                "    to try it here: pip install -r requirements/dev-screen.txt"
            )
        return (
            "  ✗ Touch panel: its system packages are missing — the assistant works but the display\n"
            "    has nothing to show it on.\n"
            f"    Fix: {screen.install_command(missing or screen.APT_PACKAGES)}"
        )
    if autostart.screen_enabled():
        return "  ✓ Touch panel installed, and it starts at boot."
    return (
        "  ✓ Touch panel installed. Start it with ./wony.sh panel, or make it start at boot\n"
        "    with ./wony.sh autostart install."
    )


def _sleep_line() -> str:
    """Whether the Sleep tile will actually darken this panel.

    Worth its own line because the failure is invisible until someone tries it
    at bedtime: the page goes black, the backlight stays on all night, and
    nothing anywhere says why.
    """
    from helpers import display

    usable = display.probe()
    if usable:
        return f"  ✓ Sleep: can switch the panel off with {usable[0]}."

    return (
        "  ! Sleep: nothing here can switch the panel off, so sleeping will only\n"
        "    black out the page. The panel's Wayland session (labwc) needs wlopm.\n"
        "    Fix: sudo apt install wlopm — and run Wony in the same session as the panel."
    )


def _raspotify_line() -> str:
    """Only meaningful once Spotify is on and this device is meant to play the
    music itself. A dead raspotify looks exactly like 'no active device'."""
    from helpers.config import Config

    if not Config.is_module_enabled("spotify"):
        return ""
    if shutil.which("systemctl") is None:
        return ""

    import subprocess

    try:
        state = subprocess.run(
            ["systemctl", "is-active", "raspotify"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""

    if state == "active":
        return "  ✓ raspotify running — this device is a Spotify Connect target."
    if state == "inactive" or state == "failed":
        return (
            f"  ! raspotify is {state}. Spotify control still works; this device "
            "just will not play the music itself.\n"
            "    Fix: sudo systemctl enable --now raspotify"
        )
    # "unknown" — not installed. Not a fault: playing on another speaker is fine.
    return ""


def _platform_checks() -> list:
    """What actually goes wrong on a small single-board machine: a 32-bit
    userland with no wheels for it, and running out of RAM or disk."""
    lines = ["\n  Device:"]

    machine = platform.machine()
    bits = platform.architecture()[0]
    lines.append(f"    {platform.system()} {platform.release()} on {machine} ({bits})")

    if machine in ("armv6l", "armv7l") or bits == "32bit":
        lines.append(
            "  ✗ 32-bit userland. Semantic memory needs onnxruntime, which "
            "publishes no 32-bit ARM wheels."
        )
        lines.append("    Fix: reinstall with the 64-bit build of Raspberry Pi OS.")

    lines.append(_ram_line())
    lines.append(_disk_line())

    return lines


def _ram_line() -> str:
    """Read available memory from /proc/meminfo — no psutil dependency for one number."""
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    free_mb = int(line.split()[1]) // 1024
                    break
            else:
                return "    ! Could not read MemAvailable from /proc/meminfo."
    except OSError:
        return "    (memory check skipped — no /proc/meminfo on this system)"

    if free_mb < _MIN_FREE_RAM_MB:
        return (
            f"  ✗ Only {free_mb} MB RAM available (want at least "
            f"{_MIN_FREE_RAM_MB} MB). Close something, or disable semantic memory."
        )
    return f"    ✓ {free_mb} MB RAM available."


def _disk_line() -> str:
    try:
        free_mb = shutil.disk_usage(repo_path(".")).free // (1024 * 1024)
    except OSError as e:
        return f"    ! Could not check free disk space: {e}"

    if free_mb < _MIN_FREE_DISK_MB:
        return (
            f"  ✗ Only {free_mb} MB free on the Wony partition (want at least "
            f"{_MIN_FREE_DISK_MB} MB)."
        )
    return f"    ✓ {free_mb} MB free disk."
