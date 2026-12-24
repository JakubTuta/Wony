"""Controls for this PC: volume, brightness, Focus, Wi-Fi, Bluetooth, and whatever
player happens to be open.

One job, because every one of these is "set a thing on this machine". Windows-only;
what a machine cannot do (a desktop has no screen brightness to set, a PC with no
Wi-Fi card has no Wi-Fi) is said, not skipped.
"""
import asyncio
import subprocess
import sys
import typing

from helpers.decorators import capture_response
from helpers.registry import register_job
from helpers.requirements import Requirement

_PC_REQ = Requirement(
    pip_modules=["pycaw", "winrt"],
    setup_hint="Run install.bat again and tick PC controls.",
)

# One press of "up" or "down".
_VOLUME_STEP = 10
_BRIGHTNESS_STEP = 20
_POWERSHELL_SECONDS = 15
# Where Windows keeps the Do Not Disturb switch: 0 hides notification pop-ups.
_TOASTS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"
_TOASTS_VALUE = "NOC_GLOBAL_SETTING_TOASTS_ENABLED"


def level_from(value: str, now: int, step: int) -> typing.Optional[int]:
    """The 0-100 level a spoken value means, or None when it means none:
    "40", "40%", "up", "down", "+15", "-5", "max", "min"."""
    text = (value or "").strip().lower().rstrip("%").strip()
    words = {"up": now + step, "louder": now + step, "brighter": now + step,
             "down": now - step, "quieter": now - step, "dimmer": now - step,
             "max": 100, "full": 100, "min": 0}
    if text in words:
        target = words[text]
    elif text[:1] in "+-" and text[1:].isdigit():
        target = now + int(text)
    elif text.isdigit():
        target = int(text)
    else:
        return None
    return max(0, min(100, target))


def _on_off(value: str) -> typing.Optional[bool]:
    text = (value or "").strip().lower()
    if text in ("on", "yes", "true", "1", "enable", "enabled"):
        return True
    if text in ("off", "no", "false", "0", "disable", "disabled"):
        return False
    return None


@register_job(
    module_name="pc",
    requires=_PC_REQ,
    summary="Volume, brightness, Wi-Fi, Bluetooth, Focus and the player on this PC",
    confirms={"wifi", "bluetooth"},
)
@capture_response
def pc_control(
    action: typing.Literal[
        "volume", "mute", "brightness", "focus", "wifi", "bluetooth", "media", "now_playing"
    ] = "now_playing",
    value: str = "",
) -> str:
    """
    [PC JOB] Controls this computer: the volume or mute, screen brightness, Focus
    (hides notification pop-ups), Wi-Fi and Bluetooth, and whatever player is open —
    Spotify, a video in the browser, VLC — including what it is playing now.

    Args:
        action (str): "volume", "mute", "brightness", "focus", "wifi", "bluetooth",
            "media" (control the player) or "now_playing" (the default).
        value (str): For volume and brightness: a level from 0 to 100, "up", "down",
            "+10" or "-10"; empty reads the current level. For mute, focus, wifi and
            bluetooth: "on" or "off" (mute and focus: empty switches it over).
            For media: "play", "pause", "next" or "previous"; empty plays or pauses.

    Returns:
        str: What it is now, or what was done.
    """
    if sys.platform != "win32":
        return "PC controls work on Windows only."
    wanted = (action or "now_playing").strip().lower()
    try:
        if wanted == "volume":
            return _volume(value)
        if wanted == "mute":
            return _mute(value)
        if wanted == "brightness":
            return _brightness(value)
        if wanted == "focus":
            return _focus(value)
        if wanted in ("wifi", "bluetooth"):
            return _radio(wanted, value)
        if wanted == "media":
            return _media(value)
        if wanted == "now_playing":
            return _now_playing()
    except Exception as e:
        return f"Couldn't do that on this PC: {e}"
    return f"Unknown action '{action}'."


def snapshot() -> typing.Dict[str, typing.Any]:
    """What the PC panel shows: the same readings pc_control reports, as data."""
    if sys.platform != "win32":
        return {"error": "PC controls work on Windows only."}
    try:
        endpoint = _endpoint()
        return {
            "volume": round(endpoint.GetMasterVolumeLevelScalar() * 100),
            "muted": bool(endpoint.GetMute()),
            "focus": _focus_on(),
            "brightness": _brightness_now(),
            "error": None,
        }
    except Exception as e:
        return {"error": f"Couldn't read this PC: {e}"}


# ------------------------------------------------------------------ volume

def _endpoint() -> typing.Any:
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetSpeakers().EndpointVolume


def _volume(value: str) -> str:
    endpoint = _endpoint()
    now = round(endpoint.GetMasterVolumeLevelScalar() * 100)
    if not value.strip():
        return f"The volume is {now}%" + (" and muted." if endpoint.GetMute() else ".")
    level = level_from(value, now, _VOLUME_STEP)
    if level is None:
        return f"I couldn't read '{value}' as a volume. Say a number from 0 to 100, up or down."
    endpoint.SetMasterVolumeLevelScalar(level / 100, None)
    if level > 0 and endpoint.GetMute():
        endpoint.SetMute(0, None)  # turning it up means hearing it
    return f"Volume set to {level}%."


def _mute(value: str) -> str:
    endpoint = _endpoint()
    wanted = _on_off(value)
    muted = (not endpoint.GetMute()) if wanted is None else wanted
    endpoint.SetMute(1 if muted else 0, None)
    return "Muted." if muted else "Unmuted."


# ------------------------------------------------------------------ brightness

def _powershell(script: str) -> str:
    """Output of a PowerShell snippet, "" when it fails."""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=_POWERSHELL_SECONDS,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def _brightness_now() -> typing.Optional[int]:
    """The laptop screen's level, None where Windows cannot dim the screen.

    Asked of WMI in this process: the dashboard reads it every half minute, and
    starting PowerShell for it takes a second or so each time."""
    try:
        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitialize()
        except OSError:
            pass  # this thread already has COM, set up another way
        wmi = comtypes.client.CoGetObject("winmgmts:root/WMI", dynamic=True)
        for screen in wmi.ExecQuery("SELECT CurrentBrightness FROM WmiMonitorBrightness"):
            return int(screen.Properties_("CurrentBrightness").Value)
    except Exception:
        pass  # a desktop's monitor: WMI answers "not supported"
    return None


def _brightness(value: str) -> str:
    now = _brightness_now()
    if now is None:
        return (
            "I can only change the brightness of a laptop's own screen. "
            "An external monitor has its own buttons."
        )
    if not value.strip():
        return f"The brightness is {now}%."
    level = level_from(value, now, _BRIGHTNESS_STEP)
    if level is None:
        return f"I couldn't read '{value}' as a brightness. Say a number from 0 to 100, up or down."
    _powershell(
        "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods"
        f" | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={level}}}"
    )
    return f"Brightness set to {level}%."


# ------------------------------------------------------------------ focus

def _popups_on(key: typing.Any) -> bool:
    import winreg

    try:
        return bool(winreg.QueryValueEx(key, _TOASTS_VALUE)[0])
    except FileNotFoundError:
        return True


def _focus_on() -> bool:
    """Focus is on while notification pop-ups are hidden."""
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _TOASTS_KEY, 0, winreg.KEY_READ) as key:
        return not _popups_on(key)


def _focus(value: str) -> str:
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _TOASTS_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        popups_on = _popups_on(key)
        wanted = _on_off(value)
        focus = popups_on if wanted is None else wanted  # focus on = pop-ups off
        winreg.SetValueEx(key, _TOASTS_VALUE, 0, winreg.REG_DWORD, 0 if focus else 1)
    return "Focus is on: notification pop-ups are hidden." if focus else "Focus is off: notifications show again."


# ------------------------------------------------------------------ wifi, bluetooth

def _radio(kind: str, value: str) -> str:
    from helpers.turn_context import at_machine, user_present

    wanted = _on_off(value)
    if wanted is None:
        return f"Should {kind} be on or off?"
    if user_present() and not at_machine():
        # Switching the PC's network off from a phone strands the phone.
        return f"I only switch {kind} when you ask at this computer, not from a chat."
    return asyncio.run(_set_radio(kind, wanted))


async def _set_radio(kind: str, on: bool) -> str:
    from winrt.windows.devices.radios import Radio, RadioAccessStatus, RadioKind, RadioState

    name = "Wi-Fi" if kind == "wifi" else "Bluetooth"
    if await Radio.request_access_async() != RadioAccessStatus.ALLOWED:
        return f"Windows won't let apps switch {name}. Check Settings > Privacy > Radios."
    found = [r for r in await Radio.get_radios_async()
             if r.kind == (RadioKind.WI_FI if kind == "wifi" else RadioKind.BLUETOOTH)]
    if not found:
        return f"This PC has no {name}."
    for radio in found:
        await radio.set_state_async(RadioState.ON if on else RadioState.OFF)
    return f"{name} is {'on' if on else 'off'}."


# ------------------------------------------------------------------ the player

async def _session() -> typing.Any:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager

    manager = await GlobalSystemMediaTransportControlsSessionManager.request_async()
    return manager.get_current_session()


def _media(value: str) -> str:
    return asyncio.run(_control_player((value or "").strip().lower()))


async def _control_player(command: str) -> str:
    session = await _session()
    if session is None:
        return "Nothing is playing on this PC."
    actions = {
        "": session.try_toggle_play_pause_async,
        "toggle": session.try_toggle_play_pause_async,
        "play": session.try_play_async,
        "pause": session.try_pause_async,
        "stop": session.try_pause_async,
        "next": session.try_skip_next_async,
        "skip": session.try_skip_next_async,
        "previous": session.try_skip_previous_async,
        "back": session.try_skip_previous_async,
    }
    do = actions.get(command)
    if do is None:
        return f"I can play, pause, skip to the next or go back, not '{command}'."
    if not await do():
        return "The player didn't take that."
    return f"Done: {command or 'play/pause'}."


def _now_playing() -> str:
    return asyncio.run(_describe_player())


async def _describe_player() -> str:
    from helpers.untrusted import wrap

    session = await _session()
    if session is None:
        return "Nothing is playing on this PC."
    properties = await session.try_get_media_properties_async()
    status = session.get_playback_info().playback_status
    # A track and artist are whatever the page or file calls itself.
    what = wrap(f"{properties.title} — {properties.artist}" if properties.artist else properties.title, "player")
    state = "Playing" if int(status) == 4 else "Paused" if int(status) == 5 else "Open"
    return f"{state}: {what}"
