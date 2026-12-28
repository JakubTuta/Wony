"""The features both editions offer, worded once. installer/pc.py and
installer/panel.py each pick theirs, in their own order, and override what reads
differently there. Standard library only, like setup.py.
"""

# Requirement files, config module (None = run-mode/enhancement), default,
# description, external setup still needed.
_SHARED = {
    "scheduler": {
        "label": "Timers, alarms & reminders",
        # Its deps ship in core.txt — every install needs a working timer.
        "reqs": ["core.txt"],
        "module": "scheduler",
        "default": True,
        "desc": "Timers and alarms that survive restarts, and can run another job when they fire.",
        "needs": "",
    },
    "system": {
        "label": "Computer health (battery, disk, memory)",
        "reqs": ["system.txt"],
        "module": "system",
        "default": False,
        "desc": "Report battery level, free disk space, memory and network status.",
        "needs": "",
    },
    "notes": {
        # Stored in wony.db next to everything else — nothing to install.
        "reqs": [],
        "label": "Shopping & todo lists",
        "module": "notes",
        "default": True,
        "desc": "Keep written lists by asking: add an item, read one back, tick it off.",
        "needs": "",
    },
    "routines": {
        # Stored in wony.db, and made of other modules' jobs — nothing to install.
        "reqs": [],
        "label": "Routines & morning briefing",
        "module": "routines",
        "default": True,
        "desc": "Named sets of steps you run by name. Ships with a briefing you can rewrite.",
        "needs": "",
    },
    "spotify": {
        "label": "Spotify playback control",
        "reqs": [],
        "module": "spotify",
        "default": False,
        "desc": "Play, pause, skip, search, set volume.",
        "needs": "An app at developer.spotify.com/dashboard — setup asks for its ID and "
        "secret, then signs you in.",
    },
    "gmail": {
        "label": "Gmail (read / search / monitor)",
        "reqs": ["google.txt"],
        "module": "gmail",
        "default": False,
        "desc": "Read, search and watch your inbox.",
        "needs": "A Google OAuth client file (Google Cloud Console) — setup asks for it and "
        "signs you in. Sending stays off until you allow it.",
    },
    "calendar": {
        "label": "Google Calendar",
        "reqs": ["google.txt"],
        "module": "calendar",
        "default": False,
        "desc": "Read events, check availability, find free slots.",
        "needs": "The same Google OAuth client file as Gmail — setup asks for it and signs "
        "you in. Writing stays off until you allow it.",
    },
    "outlook": {
        "label": "Outlook mail",
        "reqs": ["microsoft.txt"],
        "module": "outlook",
        "default": False,
        "desc": "Read, search and watch your Outlook or Hotmail inbox.",
        "needs": "A Microsoft account — setup signs you in. Sending stays off until you allow it.",
    },
    "outlook_calendar": {
        "label": "Outlook Calendar",
        "reqs": ["microsoft.txt"],
        "module": "outlook_calendar",
        "default": False,
        "desc": "Read events, check availability, find free slots on your Microsoft calendar.",
        "needs": "A Microsoft account — setup signs you in. Writing stays off until you allow it.",
    },
    "drive": {
        "label": "Google Drive, Docs & Sheets",
        "reqs": ["google.txt"],
        "module": "drive",
        "default": False,
        "desc": "Find and read your Drive files; create and edit Docs and Sheets.",
        "needs": "The same Google OAuth client file as Gmail. Read only until you allow changes.",
    },
    "tasks": {
        "label": "Google Tasks",
        "reqs": ["google.txt"],
        "module": "tasks",
        "default": False,
        "desc": "Your to-do list with due dates, in your Google account.",
        "needs": "The same Google OAuth client file as Gmail. Changing tasks stays off until you allow it.",
    },
    "todo": {
        "label": "Microsoft To Do",
        "reqs": ["microsoft.txt"],
        "module": "todo",
        "default": False,
        "desc": "Your to-do list with due dates, in your Microsoft account.",
        "needs": "A Microsoft account. Changing tasks stays off until you allow it.",
    },
    "onedrive": {
        "label": "OneDrive",
        "reqs": ["microsoft.txt"],
        "module": "onedrive",
        "default": False,
        "desc": "Find and read your OneDrive files; create documents and edit Excel sheets.",
        "needs": "A Microsoft account. Read only until you allow changes.",
    },
    "maps": {
        "label": "Maps & places",
        "reqs": [],
        "module": "maps",
        "default": True,
        "desc": "Places near you and travel times. Free through OpenStreetMap.",
        "needs": "Nothing for the basics. A Google Maps key (needs a billing account) adds "
        "ratings, open-now, live traffic and public transport — setup explains.",
    },
    "web": {
        "label": "Web search and page reading",
        "reqs": ["web.txt"],
        "module": "web",
        "default": True,
        "desc": "Search the web and read pages.",
        "needs": "Works out of the box (DuckDuckGo). Setup can add a Tavily key for better results.",
    },
    "home_assistant": {
        "label": "Home Assistant (whole-house control)",
        "reqs": [],
        "module": "home_assistant",
        "default": False,
        "desc": "Control lights, blinds, thermostats, locks, scenes and scripts.",
        "needs": "A long-lived access token from your Home Assistant profile → Security — "
        "setup asks for it and for the address. Locks and the garage stay off "
        "until you allow them.",
    },
    "telegram": {
        "label": "Telegram (message Wony from your phone)",
        "reqs": [],
        "module": "telegram",
        "default": False,
        "desc": "Chat with Wony from Telegram, and get timers, reminders and alerts there too.",
        "needs": "A bot token from @BotFather in Telegram. Settings → Telegram then "
        "shows a pairing code to send your bot. Works only while Wony is running "
        "on this computer, and Telegram can see the conversation.",
    },
    "semantic": {
        "label": "Better memory (find things by meaning)",
        "reqs": ["semantic.txt"],
        "module": None,
        "default": False,
        "desc": "Finds past conversations by what they mean, not only by exact words.",
        "needs": "Downloads a small model the first time it is used.",
    },
}

# Representative import per feature, used to detect what is already installed.
PROBE = {
    "web": "ddgs",
    "scheduler": "apscheduler",
    "gmail": "googleapiclient",
    "calendar": "googleapiclient",
    "drive": "googleapiclient",
    "tasks": "googleapiclient",
    "outlook": "msal",
    "outlook_calendar": "msal",
    "todo": "msal",
    "onedrive": "msal",
    "semantic": "fastembed",
    "system": "psutil",
}


def feature(key: str, **differs) -> dict:
    """The entry for `key`, with this edition's differences."""
    return {"key": key, **_SHARED[key], **differs}
