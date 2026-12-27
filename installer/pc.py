"""The PC's side of setup.py: what can be installed there, and the steps only a
PC has. Standard library only, like setup.py, which hands itself in as `core`.
"""

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


WEB = os.path.join(ROOT, "web")


WEB_INDEX = os.path.join(WEB, "dist", "index.html")


# Vite refuses to run below this, and the Node that ships with a distro is
# often older.
NODE_MIN = "Node 20.19+ (or 22.12+)"


NODE_INSTALL = "nodejs.org, or your package manager"


BUILD_BY_HAND = "cd web && npm install && npm run build"


_ORT_GPU_SPEC = "onnxruntime-gpu<1.27"


# key, label, requirement files, config module (None = run-mode/enhancement),
# default, description, external setup still needed.
FEATURES = [
    {
        "key": "voice",
        "label": "Voice — talk to Wony and hear it answer",
        "reqs": ["voice.txt"],
        "module": None,
        "default": False,
        "desc": "Speech in and out, done on this PC: nothing you say is sent anywhere.",
        "needs": "Downloads speech models now (0.5 to 1.5 GB, a few minutes). Uses an NVIDIA graphics card if you have one, otherwise the processor.",
    },
    {
        "key": "wakeword",
        "label": "Wake word — hands-free 'hey jarvis'",
        "reqs": ["wakeword.txt"],
        "module": None,
        "default": False,
        "desc": "Start a conversation by voice with no key press.",
        "needs": "Needs Voice. The built-in phrases work straight away; training your own is for developers (docs/developers.md).",
    },
    {
        "key": "tray",
        "label": "Tray icon and chat page (recommended)",
        "reqs": ["tray.txt", "server.txt"],
        "module": None,
        "default": True,
        "desc": "Wony runs in the background with an icon near the clock, and you chat with it in your browser.",
        "needs": "Nothing — setup downloads the chat page for you. Start Wony by double-clicking Wony.bat.",
    },
    {
        "key": "maps",
        "label": "Maps & places",
        "reqs": ["maps.txt"],
        "module": "maps",
        "default": True,
        "desc": "Places near you and travel times. Free through OpenStreetMap.",
        "needs": "Nothing for the basics. A Google Maps key (needs a billing account) adds "
        "ratings, open-now, live traffic and public transport — setup explains.",
    },
    {
        "key": "web",
        "label": "Web search and page reading",
        "reqs": ["web.txt"],
        "module": "web",
        "default": True,
        "desc": "Search the web and read pages.",
        "needs": "Works out of the box (DuckDuckGo). Setup can add a Tavily key for better results.",
    },
    {
        "key": "browser",
        "label": "Web browsing (opens pages and clicks for you)",
        "reqs": ["browser.txt"],
        "module": None,
        "default": False,
        "desc": "\"Go to this page, open the Specs tab, find the battery size.\" Needs Web search.",
        "needs": "Uses Edge or Chrome if installed, otherwise downloads a small browser "
        "(~100 MB). Logged out only: no sign-ins, purchases or downloads.",
    },
    {
        "key": "scheduler",
        "label": "Timers, alarms & reminders",
        # Its deps ship in core.txt — every install needs a working timer.
        "reqs": ["core.txt"],
        "module": "scheduler",
        "default": True,
        "desc": "Timers and alarms that survive restarts, and can run another job when they fire.",
        "needs": "",
    },
    {
        "key": "system",
        "label": "Computer health (battery, disk, memory)",
        "reqs": ["system.txt"],
        "module": "system",
        "default": False,
        "desc": "Report battery level, free disk space, memory and network status.",
        "needs": "",
    },
    {
        "key": "pc",
        "label": "PC controls (volume, brightness, Wi-Fi, Bluetooth, the player)",
        "reqs": ["pc.txt"],
        "module": "pc",
        "default": True,
        "desc": "Say 'turn it down', 'brightness to 40', 'pause the music' or 'Wi-Fi off'.",
        "needs": "Windows only. Wi-Fi and Bluetooth only switch when you ask at this computer.",
    },
    {
        "key": "tasks",
        "label": "Google Tasks",
        "reqs": ["google.txt"],
        "module": "tasks",
        "default": False,
        "desc": "Your to-do list with due dates, in your Google account.",
        "needs": "The same Google OAuth client file as Gmail — setup asks for it and signs "
        "you in. Changing tasks stays off until you allow it.",
    },
    {
        "key": "outlook",
        "label": "Outlook mail",
        "reqs": ["microsoft.txt"],
        "module": "outlook",
        "default": False,
        "desc": "Read, search and watch your Outlook or Hotmail inbox.",
        "needs": "A Microsoft account — setup signs you in. Sending stays off until you allow it.",
    },
    {
        "key": "outlook_calendar",
        "label": "Outlook Calendar",
        "reqs": ["microsoft.txt"],
        "module": "outlook_calendar",
        "default": False,
        "desc": "Read events, check availability, find free slots on your Microsoft calendar.",
        "needs": "A Microsoft account — setup signs you in. Writing stays off until you allow it.",
    },
    {
        "key": "todo",
        "label": "Microsoft To Do",
        "reqs": ["microsoft.txt"],
        "module": "todo",
        "default": False,
        "desc": "Your to-do list with due dates, in your Microsoft account.",
        "needs": "A Microsoft account. Changing tasks stays off until you allow it.",
    },
    {
        "key": "onedrive",
        "label": "OneDrive",
        "reqs": ["microsoft.txt"],
        "module": "onedrive",
        "default": False,
        "desc": "Find and read your OneDrive files; create documents and edit Excel sheets.",
        "needs": "A Microsoft account. Read only until you allow changes.",
    },
    {
        "key": "vault",
        "label": "Notes folder (Obsidian / Markdown)",
        "reqs": [],
        "module": "vault",
        "default": False,
        "desc": "Read, search and add to a folder of Markdown notes. Stays on this computer.",
        "needs": "The folder's path, which setup asks for. Adding to notes stays off until you allow it.",
    },
    {
        "key": "notes",
        # Stored in wony.db next to everything else — nothing to install.
        "reqs": [],
        "label": "Shopping & todo lists",
        "module": "notes",
        "default": True,
        "desc": "Keep written lists by voice: add an item, read one back, tick it off.",
        "needs": "",
    },
    {
        "key": "routines",
        # Stored in wony.db, and made of other modules' jobs — nothing to install.
        "reqs": [],
        "label": "Routines & morning briefing",
        "module": "routines",
        "default": True,
        "desc": "Named sets of steps you run by name. Ships with a briefing you can rewrite.",
        "needs": "",
    },
    {
        "key": "spotify",
        "label": "Spotify playback control",
        "reqs": [],
        "module": "spotify",
        "default": False,
        "desc": "Play, pause, skip, search, set volume.",
        "needs": "An app at developer.spotify.com/dashboard — setup asks for its ID and "
        "secret, then signs you in.",
    },
    {
        "key": "gmail",
        "label": "Gmail (read / search / monitor)",
        "reqs": ["google.txt"],
        "module": "gmail",
        "default": False,
        "desc": "Read, search and watch your inbox.",
        "needs": "A Google OAuth client file (Google Cloud Console) — setup asks for it and "
        "signs you in. Sending stays off until you allow it.",
    },
    {
        "key": "calendar",
        "label": "Google Calendar",
        "reqs": ["google.txt"],
        "module": "calendar",
        "default": False,
        "desc": "Read events, check availability, find free slots.",
        "needs": "The same Google OAuth client file as Gmail — setup asks for it and signs "
        "you in. Writing stays off until you allow it.",
    },
    {
        "key": "drive",
        "label": "Google Drive, Docs & Sheets",
        "reqs": ["google.txt"],
        "module": "drive",
        "default": False,
        "desc": "Find and read your Drive files; create and edit Docs and Sheets.",
        "needs": "The same Google OAuth client file as Gmail. Read only until you allow changes.",
    },
    {
        "key": "contacts",
        "label": "Google Contacts",
        "reqs": ["google.txt"],
        "module": "contacts",
        "default": False,
        "desc": "Look people up, and email or invite them by name.",
        "needs": "The same Google OAuth client file as Gmail. Read only until you allow changes.",
    },
    {
        "key": "phone",
        "label": "Phone calls",
        "reqs": [],
        "module": "phone",
        "default": False,
        "desc": "Say 'call Tom': Phone Link opens with his number, you press Call.",
        "needs": "A Google account with Contacts (where the numbers come from), and "
        "Windows' Phone Link app with your phone connected. Numbers never go to the AI.",
    },
    {
        "key": "screen",
        "label": "Screen reading",
        "reqs": ["screen.txt"],
        "module": "screen",
        "default": False,
        "desc": "Answer questions about the front window. Its screenshot goes to your AI provider.",
        "needs": "",
    },
    {
        "key": "desktop",
        "label": "Desktop control (apps, windows, clipboard)",
        "reqs": ["desktop.txt"],
        "module": "desktop",
        "default": False,
        "desc": "Open apps and games, manage windows, read/write clipboard, read and write files.",
        "needs": "Typing, clicking and writing files stay off until you allow them in Settings.",
    },
    {
        "key": "home_assistant",
        "label": "Home Assistant (whole-house control)",
        "reqs": [],
        "module": "home_assistant",
        "default": False,
        "desc": "Control lights, blinds, thermostats, locks, scenes and scripts.",
        "needs": "A long-lived access token from your Home Assistant profile → Security — "
        "setup asks for it and for the address. Locks and the garage stay off "
        "until you allow them.",
    },
    {
        "key": "telegram",
        "label": "Telegram (message Wony from your phone)",
        "reqs": [],
        "module": "telegram",
        "default": False,
        "desc": "Chat with Wony from Telegram, and get timers, reminders and alerts there too.",
        "needs": "A bot token from @BotFather in Telegram. Settings → Telegram then "
        "shows a pairing code to send your bot. Works only while Wony is running "
        "on this computer, and Telegram can see the conversation.",
    },
    {
        "key": "mcp",
        "label": "Extra tools from other programs (MCP servers)",
        "reqs": ["mcp.txt"],
        "module": "mcp",
        "default": False,
        "desc": "Plug in tools made by others, such as Notion or GitHub. For people who already know what an MCP server is.",
        "needs": "Add servers by asking Wony, e.g. \"add an MCP server called filesystem\".",
    },
    {
        "key": "semantic",
        "label": "Better memory (find things by meaning)",
        "reqs": ["semantic.txt"],
        "module": None,
        "default": False,
        "desc": "Finds past conversations, your documents and notes by what they mean, not only by exact words. Needed to search documents.",
        "needs": "Downloads a small model the first time it is used.",
    },
    {
        "key": "meetings",
        "label": "Meeting notes",
        "reqs": ["voice.txt", "meetings.txt"],
        "module": "meetings",
        "default": False,
        "desc": "Record a meeting or call and get its summary, decisions and to-dos. Turned into text on this computer.",
        "needs": "Downloads a speech model for any language (about 0.5 GB, 1.5 GB with an NVIDIA card). "
        "Tell the others before you record them.",
    },
    {
        "key": "shazam",
        "label": "Song recognition (Shazam)",
        "reqs": ["shazam.txt"],
        "module": "shazam",
        "default": False,
        "desc": "Identify the song currently playing.",
        "needs": "",
    },
]


# Representative import per feature — used to detect what's already installed.
PROBE = {
    "voice": "kokoro_onnx",
    "wakeword": "openwakeword",
    "tray": "pystray",
    "web": "ddgs",
    "browser": "playwright",
    "scheduler": "apscheduler",
    "gmail": "googleapiclient",
    "calendar": "googleapiclient",
    "drive": "googleapiclient",
    "contacts": "googleapiclient",
    "tasks": "googleapiclient",
    "outlook": "msal",
    "outlook_calendar": "msal",
    "todo": "msal",
    "onedrive": "msal",
    "screen": "winrt.windows.media.ocr",
    "desktop": "pyautogui",
    "mcp": "mcp",
    "semantic": "fastembed",
    "meetings": "pyaudiowpatch",
    "shazam": "shazamio",
    "system": "psutil",
    "pc": "winrt.windows.devices.radios",
}


def _check_windows_location(core):
    """Wi-Fi-level location needs a Windows privacy switch most people never flip."""
    if os.name != "nt":
        return
    core.repo_on_path()
    try:
        from helpers.location import windows_status

        status = windows_status()
    except Exception as e:
        status = f"unavailable ({e})"
    if status.startswith("on"):
        core.ok(f"Windows location is {status}.")
        return
    core.warn(f"Windows location is {status}.")
    core.note("Settings -> Privacy & security -> Location: turn on 'Location services' and")
    core.note("'Let desktop apps access your location'. Without it Wony uses your home")
    core.note("address, or guesses from your internet connection (roughly the city).")
    if core.confirm("Open that Settings page now?", default=True):
        os.startfile("ms-settings:privacy-location")  # type: ignore[attr-defined]


def step_location(core):
    """Weather and "near me" both start from where this computer is."""
    core.section("Where you are")
    core._check_windows_location()
    core.ask_setting("assistant.home_address")


def setup_ollama(core, pending):
    models = core._ollama_models()
    if models is None:
        core.warn("Ollama is not running on this computer.")
        core.note("Install it from ollama.com, then run:  ollama pull llama3.1")
        pending.append("Ollama: not running — install it, then: ollama pull llama3.1")
    elif not models:
        core.warn("Ollama is running but has no models downloaded.")
        pending.append("Ollama: no model downloaded — run: ollama pull llama3.1")

    if models:
        model = core.choose(
            "Which model should Wony use?", [(name, name) for name in models]
        )
    else:
        model = core.ask(
            "Model to use once you have pulled it",
            core.config_value("ai.ollama_model", "llama3.1"),
        )
    core.write_config({"ai.provider": "ollama", "ai.ollama_model": model})
    core.ok(f"Ollama will answer with {model}.")


def step_phone(core):
    core.section("Phone calls")
    core.note("Calls need two things besides this feature:")
    core.note("  1. Google Contacts (ticked above) — that is where the numbers come from.")
    core.note("     An Android phone already keeps its contacts there.")
    core.note("  2. Phone Link — open it from the Start menu and connect your phone, then")
    core.note("     Windows Settings → Apps → Default apps → Phone Link → set TEL to Phone Link.")
    core.note("Wony opens Phone Link with the number filled in; you press Call.")


def step_desktop(core):
    core.section("Desktop control")
    core.gate(
        "May Wony type, click and write to the clipboard? (off: it can only look)",
        "modules.desktop.allow_actions",
    )
    core.ask_setting("modules.desktop.share_window_title")


def step_vault(core):
    core.section("Notes folder")
    core.ask_setting("modules.vault.path")
    core.gate(
        "May Wony add to your notes? (off: it can read and search them)",
        "modules.vault.allow_write",
    )


def step_meetings(core):
    core.section("Meeting notes")
    core.note("Say “take notes” when a meeting starts and “stop the notes” when it ends.")
    core.ask_setting("modules.meetings.keep_audio")


def step_mcp(core):
    core.section("MCP tool servers")
    core.gate(
        "May Wony start MCP servers itself? These are programs that run on this "
        "computer (off: it tells you the command instead)",
        "modules.mcp.allow_install",
    )


def step_voice(core, keys):
    core.section("Voice")
    core.ask_setting("voice.tts_voice")
    core.ask_setting("voice.speed")
    core.ask_setting("voice.volume")
    # Ticking the wake word in the checklist is asking for it, so Enter means yes.
    wake = "wakeword" in keys and core.ask_setting("voice.wake_word.enabled", default=True)
    if wake:
        core.ask_setting("voice.wake_word.phrase")
    # Pausing other apps' media uses System Media Transport Controls, which
    # only Windows has — elsewhere the setting is a no-op, so don't ask.
    if os.name == "nt":
        core.gate(
            "Pause your music and videos while Wony talks or listens?",
            "voice.media_pause.enabled",
        )
    if core.confirm("Fine-tune the microphone, hotkey and timing?", default=False):
        core._fine_tune_voice(wake)


def _fine_tune_voice(core, wake):
    core.ask_setting("voice.input_device")
    core.ask_setting("voice.output_device")
    core._ask_push_to_talk()
    core.ask_setting("voice.stt.silence_ms")
    if core.ask_setting("voice.conversation.enabled"):
        core.ask_setting("voice.conversation.follow_up_timeout")
    core.ask_setting("voice.barge_in.enabled")
    if wake:
        core.ask_setting("voice.wake_word.threshold")
    core.ask_setting("models.preload")


def _ask_push_to_talk(core):
    """Enter keeps the saved key, so switching it off takes a word."""
    core.repo_on_path()
    from helpers import settings

    key = "voice.hotkeys.push_to_talk"
    field = settings.describe_field(key)
    core._show_help(field)
    answer = core.ask(f"{field['label']} (type off to switch it off)", field["value"] or "")
    settings.apply({key: "" if answer.lower() == "off" else answer})


def step_startup(core):
    core.section("When Wony starts")
    core.ask_setting("tray.notify_on_ready")
    core.ask_setting("tray.open_browser_on_start")
    if os.name != "nt":
        return
    if not core.confirm("Start Wony automatically when you log in?", default=False):
        return
    command = [sys.executable, os.path.join(core.ROOT, "wony.py"), "autostart", "install"]
    if subprocess.call(command) != 0:
        core.warn("Autostart was not installed — start Wony from Wony.bat instead.")


def set_wake_word_config(core, phrase, threshold=0.5):
    """Switch the wake word on for `phrase`. Wony finds models/<phrase>.onnx
    from the phrase itself (helpers/wakeword.custom_model_path)."""
    core.write_config({
        "voice.wake_word.enabled": True,
        "voice.wake_word.phrase": phrase,
        "voice.wake_word.threshold": threshold,
    })
    print(core.c(f'  ✓ voice.wake_word.phrase = "{phrase}" in config.yaml', "32"))


def _wsl_path(core, windows_path):
    """D:\\Projekty\\Wony\\x → /mnt/d/Projekty/Wony/x, so the training command
    printed below is this machine's, not the one it was written on."""
    drive, rest = os.path.splitdrive(os.path.abspath(windows_path))
    if not drive:
        return windows_path.replace("\\", "/")
    return f"/mnt/{drive[0].lower()}{rest.replace(os.sep, '/')}"


def cmd_wakeword(core):
    """Guided flow for a custom wake word: pick a phrase, optionally record
    real samples of it, wire config.yaml, print the training command. The
    multi-hour training itself always runs separately (WSL/Colab) — this
    only handles the parts that are quick and local."""
    import importlib.util

    print(core.c("\n  Custom wake word", "1;36"))
    print("  " + "-" * 50)
    if (
        importlib.util.find_spec("sounddevice") is None
        or importlib.util.find_spec("openwakeword") is None
    ):
        print(core.c("  Voice + Wake word aren't installed yet.", "33"))
        print("  Run 'python setup.py', select them, then come back to this command.")
        return

    phrase = input("  Phrase to train [hey wony]: ").strip() or "hey wony"
    stem = re.sub(r"[^a-z0-9]+", "_", phrase.lower()).strip("_") or "wake_word"

    print(
        core.c("\n  Recording yourself saying it (optional, but the single best thing", "1")
    )
    print("  you can do for accuracy — training also works with none at all).")
    count = input("  How many clips to record now? [15, 0 to skip]: ").strip()
    count = int(count) if count.isdigit() else 15
    if count > 0:
        subprocess.call(
            [
                sys.executable,
                os.path.join(core.ROOT, "training", "record_wake_word.py"),
                phrase,
                "--count",
                str(count),
            ]
        )

    core.set_wake_word_config(phrase, threshold=0.5)

    print(
        core.c(
            "\n  Next: train the model (see training/train_hey_wony.sh header comment,",
            "1",
        )
    )
    print(core.c("  or the notebook, for the full walkthrough):", "1"))
    print(
        f'    1. Set WAKE_PHRASE = "{phrase}" at the top of the training script/notebook.'
    )
    print(f"    2. WSL:   bash {core._wsl_path(os.path.join(core.ROOT, 'training', 'train_hey_wony.sh'))}")
    print(
        "       Colab: open training/train_hey_wony.ipynb, Runtime -> GPU, run all cells."
    )
    print(
        f"  Recorded clips and config.yaml are already in place. Model lands at models/{stem}.onnx."
    )
    print("  When it's done: python wony.py doctor")


def _npm(core):
    """Path to npm, or "" when Node is not installed."""
    import shutil

    return shutil.which("npm") or ""


def _node_too_old(core):
    """The version string when node is present but too old to build with,
    otherwise "" (which also covers "cannot tell")."""
    try:
        version = subprocess.check_output(
            ["node", "--version"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return ""
    match = re.match(r"v(\d+)\.(\d+)", version)
    if not match:
        return ""
    major, minor = int(match.group(1)), int(match.group(2))
    # Vite's own range: ^20.19 || >=22.12.
    supported = major > 22 or (major == 22 and minor >= 12) or (major == 20 and minor >= 19)
    return "" if supported else version


def _web_built(core) -> bool:
    """True when web/dist/index.html exists *and* has content.

    Existence alone is not enough: a build killed partway through (running out
    of memory is the usual way) leaves a zero-byte index.html behind. That file
    passes an isfile() check, so setup calls the build done and skips it forever
    after, while the server happily serves `200 OK` with an empty body — a blank
    page, with no error anywhere to explain it.
    """
    try:
        return os.path.getsize(WEB_INDEX) > 0
    except OSError:
        return False


def build_web(core, chosen, refresh=False):
    """Put the web chat UI in place, and return what is still missing.

    This is the one gap the app cannot report itself: without web/dist the API
    still answers every request, so the browser gets a working server that has
    decided the page does not exist ({"detail":"Not found"}). web/dist is not
    in the repo, so a fresh clone never has one.

    The ready-made page from GitHub comes first, so nobody needs Node.js; a
    local build is for changes to the page itself, or when there is none.
    refresh: replace an existing page without asking (setup.py update).
    """
    if not any(f["key"] == "tray" for f in chosen):
        return []

    core.section("The web chat UI")
    built = core._web_built()
    if built and not refresh:
        core.note("Already in place (web/dist).")
        if not (core.interactive() and core.confirm("Fetch it again?", default=False)):
            return []

    core.repo_on_path()
    from helpers.updates import download_web_ui

    problem = download_web_ui(os.path.join(WEB, "dist"))
    if not problem and core._web_built():
        core.ok("downloaded the web chat page.")
        return []
    core.note(f"Building it here instead: {problem}.")

    npm = core._npm()
    if not npm:
        if built:
            core.note("Keeping the page that was already there.")
            return []
        core.warn("No ready-made page could be fetched, and Node.js is not installed to build one.")
        core.note("Check the internet connection and run install.bat again.")
        return ["Web UI: not in place — run install.bat again once you are online."]

    outdated = core._node_too_old()
    if outdated:
        core.warn(f"Node {outdated} is older than the build needs ({NODE_MIN}).")
        core.note(f"Upgrade from {NODE_INSTALL}.")

    core.note("This downloads the UI's packages — it takes a few minutes.")
    for step in (["install"], ["run", "build"]):
        print(core.c("    $ npm " + " ".join(step), "90"))
        if subprocess.call([npm] + step, cwd=WEB) != 0:
            core.warn(f"'npm {' '.join(step)}' failed — the web UI will not load.")
            core.note(
                "A machine with little RAM usually runs out of memory here: add swap, "
                "or build elsewhere and copy web/dist across."
            )
            return [f"Web UI: build failed — {BUILD_BY_HAND}"]

    if core._web_built():
        core.ok("built web/dist — the chat UI has something to show.")
        return []
    if os.path.isfile(WEB_INDEX):
        core.warn("The build left web/dist/index.html empty — the page will be blank.")
        core.note(
            "That is what a build killed partway through looks like: add swap, or "
            "build elsewhere and copy web/dist across."
        )
        return [f"Web UI: web/dist/index.html is empty — {BUILD_BY_HAND}"]
    core.warn("The build finished but web/dist/index.html is not there.")
    return [f"Web UI: build produced no web/dist/index.html — {BUILD_BY_HAND}"]


def _ensure_browser(core):
    """Edge or Chrome serve as-is; without either, fetch Playwright's own
    headless Chromium so browsing works at all."""
    probe = (
        "from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    for o in ({'channel': 'msedge'}, {'channel': 'chrome'}, {}):\n"
        "        try:\n"
        "            p.chromium.launch(headless=True, **o).close(); raise SystemExit(0)\n"
        "        except SystemExit: raise\n"
        "        except Exception: pass\n"
        "raise SystemExit(1)\n"
    )
    if subprocess.call([sys.executable, "-c", probe], stderr=subprocess.DEVNULL) == 0:
        print(core.c("  . a browser for web browsing is already there.", "90"))
        return
    print(core.c("\n  Downloading a small browser for web browsing (~100 MB)...", "1;36"))
    if subprocess.call([sys.executable, "-m", "playwright", "install", "--only-shell", "chromium"]) != 0:
        print(core.c("  ✗ browser download failed — run: python -m playwright install --only-shell chromium", "31"))


def _dist_installed(core, name):
    import importlib.metadata

    try:
        importlib.metadata.version(name)
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


def _has_nvidia_gpu(core):
    import shutil

    return shutil.which("nvidia-smi") is not None


def _ensure_wony_exe(core):
    """Copy pythonw.exe → Wony.exe so Task Manager shows the process as 'Wony'."""
    scripts = os.path.join(core.VENV_DIR, "Scripts")
    src = os.path.join(scripts, "pythonw.exe")
    dst = os.path.join(scripts, "Wony.exe")
    if not os.path.isfile(src):
        return
    if os.path.isfile(dst):
        return  # already done
    try:
        import shutil

        shutil.copy2(src, dst)
        print(core.c("  ✓ created venv/Scripts/Wony.exe (process display name)", "32"))
    except Exception as e:
        print(core.c(f"  ! Could not create Wony.exe: {e}", "33"))


def _ensure_gpu_onnxruntime(core, chosen, new):
    """Keep the GPU onnxruntime build when it makes sense; CPU everywhere else.

    Other feature requirements (wakeword, semantic, screen) pull the plain CPU
    `onnxruntime` package, which clobbers `onnxruntime-gpu`'s provider. When
    voice is selected on a CUDA machine, reinstall the GPU build whenever the
    CPU package has crept in. macOS has no CUDA build at all — never touch it.
    """
    if sys.platform == "darwin":
        return
    voice_selected = any(f["key"] == "voice" for f in chosen)
    if not voice_selected:
        return

    if not core._has_nvidia_gpu():
        if any(f["key"] == "voice" for f in new):
            print(
                core.c(
                    "  . No NVIDIA GPU detected — voice will run on CPU "
                    "(fully supported, just slower).",
                    "90",
                )
            )
        return

    voice_new = any(f["key"] == "voice" for f in new)
    cpu_clobber = core._dist_installed("onnxruntime") and core._dist_installed("onnxruntime-gpu")
    if not voice_new and not cpu_clobber:
        return

    print(core.c("\n  Securing GPU onnxruntime build...", "1;36"))
    subprocess.call(
        [
            sys.executable,
            "-m",
            "pip",
            "uninstall",
            "-y",
            "onnxruntime",
            "onnxruntime-gpu",
        ]
    )
    # onnxruntime-gpu's CUDA provider needs the whole CUDA 12 runtime (cudart,
    # cuDNN, cuBLAS, cuFFT, cuRAND); the wheels supply it without a toolkit.
    # --no-deps: the plain build would otherwise be pulled back in. The <1.27 pin
    # is because 1.27 fails to load the CUDA provider against these wheels.
    if core.run_pip(["--no-deps", _ORT_GPU_SPEC]) != 0 or core.run_pip(
        ["-r", os.path.join(core.REQ, "voice-gpu.txt")]
    ) != 0:
        print(
            core.c("  ✗ the GPU build did not install — falling back to CPU build.", "31")
        )
        subprocess.call([sys.executable, "-m", "pip", "uninstall", "-y", "onnxruntime-gpu"])
        core.run_pip(["onnxruntime"])


def cmd_update(core):
    """Bring an installed Wony up to the code now on disk. Asks nothing: the
    tray's Update now runs it with no one at a terminal."""
    core._relaunch_under_setup_python()
    core.section("Updating Wony")
    _, detected = core.detect()
    chosen = [f for f in FEATURES if f["key"] in detected]
    failed = []
    # Every feature already on, not only new ones: the new code may need a
    # package its feature did not before. pip skips what is already satisfied.
    for rf in ["core.txt"] + list(dict.fromkeys(rf for f in chosen for rf in f["reqs"])):
        if os.path.exists(os.path.join(core.REQ, rf)) and core.run_pip(["-r", os.path.join(core.REQ, rf)]) != 0:
            failed.append(rf)
    core._ensure_gpu_onnxruntime(chosen, [])
    core.prune_config()
    pending = core.build_web(chosen, refresh=True)
    core.show_pending(pending + [f"Packages: {rf} failed to install" for rf in failed])
    if failed:
        sys.exit(1)


def next_steps(core, chosen, use_venv, pending):
    core.section("Done")
    core.show_pending(pending)
    tray = any(f["key"] == "tray" for f in chosen)
    # The web UI is a built artifact, and a missing one is silent: the API
    # answers fine and the browser is told the page does not exist.
    if tray and not core._web_built():
        print(core.c("\n  The web page is missing: ", "1") + "run install.bat again once you are online.")

    py = os.path.relpath(sys.executable, core.ROOT) if use_venv else "python"
    # Matches install.bat's own closing line — one way to start Wony, not two
    # different-looking instructions depending which door the user came in.
    start = "Double-click Wony.bat" if tray else f"{py} wony.py text"
    print(core.c("\n  Start Wony:  ", "1") + start)
    print(core.c("  Check setup: ", "1") + f"{py} wony.py doctor")
    print()


def _finish_pc_packages(core, chosen, new, problems):
    """What pip cannot do by itself: the graphics card's runtime, Wony.exe, the
    browser and the voice models. What did not work is added to `problems`."""
    core._ensure_gpu_onnxruntime(chosen, new)
    core._ensure_wony_exe()
    if any(f["key"] == "browser" for f in chosen):
        core._ensure_browser()

    # Download Kokoro (TTS) + faster-whisper (STT) model files once here, then
    # pre-render cached voice clips. Downloading now (interactive terminal,
    # visible progress) means the runtime path loads with local_files_only=True
    # and never touches the network again — see helpers/recognizer.py.
    keys = {f["key"] for f in new}
    if "meetings" in keys:
        # Voice brings the graphics card's libraries itself.
        if "voice" not in {f["key"] for f in chosen} and core._has_nvidia_gpu():
            core.run_pip(["-r", os.path.join(core.REQ, "voice-gpu.txt")])
        path = os.path.join(core.ROOT, "scripts", "download_whisper.py")
        print(core.c("\n  Downloading the speech model for meetings...", "1;36"))
        if subprocess.call([sys.executable, path, "--meetings"]) != 0:
            problems.append(
                "Meeting notes: the speech model did not download — Wony tries again "
                "after your first meeting."
            )
    if "voice" in keys:
        for script in (
            "download_kokoro.py",
            "download_whisper.py",
            "render_voice_clips.py",
        ):
            path = os.path.join(core.ROOT, "scripts", script)
            if os.path.exists(path):
                print(core.c(f"\n  Running {script}...", "1;36"))
                if subprocess.call([sys.executable, path]) != 0:
                    print(core.c(f"  ✗ {script} failed.", "31"))
                    problems.append(
                        f"Voice: {script} failed, so voice may not start — "
                        "check the internet connection and run install.bat again."
                    )
