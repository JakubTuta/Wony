"""The Google and Microsoft sign-ins, and the switches asked before them.
`core` is setup.py, as in installer/pc.py and panel.py.
"""

import os

from helpers.core import edition
from installer.questions import ask_setting, gate

# Google

# The Google APIs each module talks to, as named in the Cloud Console library.
_GOOGLE_APIS = {
    "gmail": ["Gmail API"],
    "calendar": ["Google Calendar API"],
    "drive": ["Google Drive API", "Google Docs API", "Google Sheets API"],
    "contacts": ["People API"],
    "tasks": ["Google Tasks API"],
}


GOOGLE_FEATURES = set(_GOOGLE_APIS)


def _google_steps(keys):
    apis = [api for module in sorted(keys & GOOGLE_FEATURES) for api in _GOOGLE_APIS[module]]
    return (
        "1. Open console.cloud.google.com and pick (or create) a project.",
        f"2. APIs & Services -> Library: enable {', '.join(repr(a) for a in apis)}.",
        "3. OAuth consent screen: choose 'External', then press 'Publish app' so it is",
        "   In production. It stays unverified, which is fine for your own account —",
        "   in Testing, Google would sign Wony out every 7 days.",
        "4. Credentials -> Create credentials -> OAuth client ID -> Desktop app -> Download JSON.",
    )


_GOOGLE_SIGN_IN_NOTES = (
    "Google will say it 'hasn't verified this app'. It is your own app: click",
    "Advanced, then continue. Once the app is published (step 3) you sign in once",
    "per account."
    + edition.pick("", " The browser opens on the panel with a keyboard and closes itself."),
)


def step_google(core, keys, pending):
    wants = keys & GOOGLE_FEATURES
    core.section("Google — " + ", ".join(sorted(w.capitalize() for w in wants)))
    if wants & {"gmail", "calendar"}:
        ask_setting(core, "ai.hide_mail_and_calendar")
    if not os.path.exists(core.GOOGLE_CREDENTIALS) and not _install_google_credentials(core, keys):
        pending.append("Google: credentials/google_credentials.json is still missing.")
        return

    # Before signing in: the switches decide what Google is asked for, and
    # switching one on afterwards would mean a second consent screen.
    if "gmail" in wants:
        gate(core,
            "May Wony send and delete email? (off: it saves drafts for you)",
            "modules.gmail.allow_write",
        )
    if "calendar" in wants:
        gate(core,
            "May Wony create, change and delete calendar events, and send invitations?",
            "modules.calendar.allow_write",
        )
    if "drive" in wants:
        gate(core,
            "May Wony create and change files in your Google Drive? (off: read only)",
            "modules.drive.allow_write",
        )
    if "contacts" in wants:
        gate(core,
            "May Wony add and change phone numbers in your Google Contacts? (off: read only)",
            "modules.contacts.allow_write",
        )
    if "tasks" in wants:
        gate(core,
            "May Wony add, tick off and delete tasks in your Google Tasks? (off: read only)",
            "modules.tasks.allow_write",
        )

    for line in _GOOGLE_SIGN_IN_NOTES:
        core.note(line)
    if core.confirm("Sign in to your Google account now? This opens your browser.", default=True):
        _google_sign_in(core, pending)
    else:
        pending.append(f"Google: not signed in — run '{core.SETUP} configure'.")


def _install_google_credentials(core, keys):
    """Put the downloaded OAuth client file where the app looks for it."""
    import shutil

    for line in _google_steps(keys):
        print("  " + line)

    found = _downloaded_google_json(core)
    source = found if found and core.confirm(f"Use {found}?", default=True) else ""
    while not source:
        source = core.ask("Path to the downloaded JSON (Enter to skip)").strip("\"'")
        if not source:
            return False
        if not os.path.isfile(source):
            core.warn(f"There is no file at {source}.")
            source = ""

    problem = _google_json_problem(source)
    if problem:
        core.warn(problem)
        return False

    os.makedirs(core.CREDENTIALS, exist_ok=True)
    shutil.copyfile(source, core.GOOGLE_CREDENTIALS)
    core.ok("saved credentials/google_credentials.json")
    return True


def _downloaded_google_json(core):
    """Newest OAuth client file sitting where a browser would have put it."""
    import glob

    folders = (os.path.join(os.path.expanduser("~"), "Downloads"), os.getcwd(), core.ROOT)
    found = []
    for folder in folders:
        for pattern in ("client_secret*.json", "*credentials*.json"):
            found += glob.glob(os.path.join(folder, pattern))
    found = [p for p in found if os.path.abspath(p) != core.GOOGLE_CREDENTIALS]
    return max(found, key=os.path.getmtime) if found else ""


def _google_json_problem(path):
    """Why this file cannot serve as the OAuth client, or "" when it can."""
    import json

    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except Exception as e:
        return f"That file is not readable JSON: {e}"
    if "installed" in data:
        return ""
    if "web" in data:
        return "That is a Web application client. Create it again as a 'Desktop app'."
    return "That JSON is not a Google OAuth client file."


# Microsoft

MICROSOFT_FEATURES = {"outlook", "outlook_calendar", "todo", "onedrive"}


def step_microsoft(core, keys, pending):
    wants = keys & MICROSOFT_FEATURES
    core.section("Microsoft — " + ", ".join(sorted(w.replace("_", " ").title() for w in wants)))
    if wants & {"outlook", "outlook_calendar"} and not keys & {"gmail", "calendar"}:
        ask_setting(core, "ai.hide_mail_and_calendar")

    # Before signing in: the switches decide what Microsoft is asked for, and
    # switching one on afterwards would mean a second consent screen.
    if "outlook" in wants:
        gate(core,
            "May Wony send and delete Outlook email? (off: it saves drafts for you)",
            "modules.outlook.allow_write",
        )
    if "outlook_calendar" in wants:
        gate(core,
            "May Wony create, change and delete Outlook events, and send invitations?",
            "modules.outlook_calendar.allow_write",
        )
    if "todo" in wants:
        gate(core,
            "May Wony add, tick off and delete tasks in Microsoft To Do? (off: read only)",
            "modules.todo.allow_write",
        )
    if "onedrive" in wants:
        gate(core,
            "May Wony create and change files in your OneDrive? (off: read only)",
            "modules.onedrive.allow_write",
        )

    core.note("Microsoft cannot take a permission back once you give it, so these answers are")
    core.note("what keeps Wony from changing things. Remove Wony later at account.microsoft.com.")
    if core.confirm("Sign in to your Microsoft account now? This opens your browser.", default=True):
        _microsoft_sign_in(core, pending)
    else:
        pending.append(f"Microsoft: not signed in — run '{core.SETUP} configure'.")


def _microsoft_sign_in(core, pending):
    """One consent for every Microsoft feature, through the same call the
    'authorize' job and the Sign in again button make."""
    core.repo_on_path()
    try:
        from helpers.core.config import Config
        from helpers.providers import microsoft_auth
        from helpers.providers.accounts import Accounts

        Config.load()  # the switches just answered decide what is asked for
        problem = microsoft_auth.unavailable()
        if problem:
            raise RuntimeError(problem)
        name = Accounts.primary("microsoft") or Accounts.add_account("microsoft", "microsoft")
        email = microsoft_auth.sign_in(name)
    except Exception as e:
        core.warn(f"Microsoft sign-in did not finish: {e}")
        pending.append(f"Microsoft: sign-in failed — {e}")
        return
    core.ok(f"Signed in as {email}." if email else "Signed in to Microsoft.")


def _google_sign_in(core, pending):
    """One consent for every Google feature, through the same call the
    'authorize' job and the Sign in again button make."""
    core.repo_on_path()
    try:
        from helpers.core.config import Config
        from helpers.providers import google_auth
        from helpers.providers.accounts import Accounts

        Config.load()  # the switches just answered decide what is asked for
        name = Accounts.primary("google") or Accounts.add_account("primary", "google")
        email = google_auth.sign_in(name)
    except Exception as e:
        core.warn(f"Google sign-in did not finish: {e}")
        pending.append(f"Google: sign-in failed — {e}")
        return
    core.ok(f"Signed in as {email}." if email else "Signed in to Google.")
