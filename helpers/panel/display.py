"""Switching the panel's screen off and on without touching anything behind it.

A Raspberry Pi cannot suspend to RAM, so "off" means the display dark with every
process still running. Which command does that depends on what draws the screen
(`xset`, `xrandr` and often `vcgencmd` silently do nothing on Wayland), so the
backends are tried in order:

  wlopm      Wayland output power: layout and touch mapping survive.
  backlight  /sys/class/backlight/*/bl_power of the DSI panel; needs write access.
  vcgencmd   firmware call, works on some HDMI + KMS setups.
  xset       DPMS on X11.
  wlr-randr  last: --off disables the output, which can re-arrange views and
             take the touchscreen mapping (and the tap that wakes it) with it.

The backend that turned the screen off is asked first to turn it on again. When
none works, off() says so and the UI blacks its own page out.
"""

import glob
import os
import shutil
import subprocess
import typing

from helpers.panel.wayland import session_env

# These commands return immediately or not at all; a hang here would block the
# request that asked for sleep.
_TIMEOUT_SECONDS = 5

# Set by the backend that last succeeded, so on() is the mirror of off().
_last_used: str = ""


def _run(command: typing.List[str], env: typing.Optional[typing.Dict[str, str]] = None) -> bool:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _wlopm_available() -> bool:
    return bool(shutil.which("wlopm")) and session_env() is not None


def _wlopm(on: bool) -> bool:
    env = session_env()
    if env is None:
        return False
    return _run(["wlopm", "--on" if on else "--off", "*"], env=env)


def _backlight_files() -> typing.List[str]:
    return sorted(glob.glob("/sys/class/backlight/*/bl_power"))


def _backlight_available() -> bool:
    return any(os.access(path, os.W_OK) for path in _backlight_files())


def _backlight(on: bool) -> bool:
    # FB_BLANK_UNBLANK is 0 and FB_BLANK_POWERDOWN is 4, but the rpi_backlight
    # driver only distinguishes zero from non-zero, and every published recipe
    # for this panel writes 1. Keep to the recipe.
    value = "0" if on else "1"
    wrote = False
    for path in _backlight_files():
        try:
            with open(path, "w", encoding="ascii") as fh:
                fh.write(value)
            wrote = True
        except OSError:
            continue
    return wrote


def _vcgencmd_available() -> bool:
    return bool(shutil.which("vcgencmd"))


def _vcgencmd(on: bool) -> bool:
    # Exits 0 even where it does nothing (Wayland + full KMS), so this is only
    # tried after the backends that can be trusted to have had an effect.
    return _run(["vcgencmd", "display_power", "1" if on else "0"])


def _xset_available() -> bool:
    return bool(shutil.which("xset")) and bool(os.environ.get("DISPLAY"))


def _xset(on: bool) -> bool:
    return _run(["xset", "dpms", "force", "on" if on else "off"])


def _wlr_output() -> str:
    """The output to act on: the first one wlr-randr lists.

    A kiosk has one screen. If it ever has two, both should go dark together
    anyway — and wlopm, which is tried well before this, does exactly that.
    """
    env = session_env()
    if env is None:
        return ""
    try:
        result = subprocess.run(
            ["wlr-randr"], capture_output=True, text=True,
            timeout=_TIMEOUT_SECONDS, env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in result.stdout.splitlines():
        # Outputs head their own block at column zero; modes are indented.
        if line and not line[0].isspace():
            return line.split()[0]
    return ""


def _wlr_randr_available() -> bool:
    return bool(shutil.which("wlr-randr")) and session_env() is not None


def _wlr_randr(on: bool) -> bool:
    env = session_env()
    output = _wlr_output()
    if env is None or not output:
        return False
    return _run(["wlr-randr", "--output", output, "--on" if on else "--off"], env=env)


class _Backend(typing.NamedTuple):
    name: str
    available: typing.Callable[[], bool]
    apply: typing.Callable[[bool], bool]


_BACKENDS: typing.Tuple[_Backend, ...] = (
    _Backend("wlopm", _wlopm_available, _wlopm),
    _Backend("backlight", _backlight_available, _backlight),
    _Backend("vcgencmd", _vcgencmd_available, _vcgencmd),
    _Backend("xset", _xset_available, _xset),
    _Backend("wlr-randr", _wlr_randr_available, _wlr_randr),
)

_BY_NAME = {backend.name: backend for backend in _BACKENDS}


def probe() -> typing.List[str]:
    """Which backends this device could use, best first. For the doctor."""
    return [backend.name for backend in _BACKENDS if backend.available()]


def set_power(on: bool) -> typing.Tuple[bool, str]:
    """Turn the panel on or off. Returns (worked, backend name or reason).

    Turning it back on is deliberately not limited to the backend that turned
    it off: if that one has since become unavailable — the compositor
    restarted, wlopm was uninstalled — a dark screen with no way back is the
    one failure this module must not have. So the remembered backend goes
    first, then every other one.
    """
    global _last_used

    order = list(_BACKENDS)

    if on and _last_used:
        remembered = _BY_NAME.get(_last_used)
        if remembered is not None:
            order = [remembered] + [b for b in order if b.name != _last_used]

    tried = []
    for backend in order:
        if not backend.available():
            continue
        tried.append(backend.name)
        if backend.apply(on):
            _last_used = backend.name if not on else _last_used
            return True, backend.name

    if tried:
        return False, f"every backend refused ({', '.join(tried)})"
    return False, "no display control on this system"


def off() -> typing.Tuple[bool, str]:
    return set_power(False)


def on() -> typing.Tuple[bool, str]:
    return set_power(True)
