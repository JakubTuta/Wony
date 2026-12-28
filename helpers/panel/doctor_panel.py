"""The health check's lines about the panel's own hardware: the screen, sleeping,
the speaker service, memory and disk. modules/doctor.py adds them to its report."""

import platform
import shutil

from helpers.core.config import Config
from helpers.core.paths import repo_path

# Below this, the device is one heavy process away from the OOM killer.
_MIN_FREE_RAM_MB = 250

# Enough headroom for logs, the SQLite database, and a pip upgrade.
_MIN_FREE_DISK_MB = 500


def report() -> list:
    lines = [_screen_line(), _sleep_line()]
    raspotify = _raspotify_line()
    if raspotify:
        lines.append(raspotify)
    return lines + _platform_checks()


def _screen_line() -> str:
    """The touch panel is a native app run by system packages, and a missing
    package is silent: the assistant answers fine and the display has nothing
    to show."""
    from helpers.panel import autostart_panel, screen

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
    if autostart_panel.screen_enabled():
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
    from helpers.panel import display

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
