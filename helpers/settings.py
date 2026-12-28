"""The settings a user may change without opening a text editor.

Each module and setting says which editions have it (helpers/edition.py); the
lists below hold only this one's.

config.yaml stays the source of truth and stays hand-editable; this is the list
of keys the web UI is allowed to show and write, with the label and help text
that make each one understandable to someone who has never read the code.

Anything absent from _FIELDS is deliberately not user-facing (see the Config
philosophy in CLAUDE.md) — tuning knobs live as constants next to their code.
"""
import os
import typing

from helpers import config_writer, edition, env_writer, lookup
from helpers.config import Config
from helpers.paths import repo_path

CONFIG_FILE = repo_path("config.yaml")
ENV_FILE = repo_path(".env")

# A field kind "secret" is never backed by config.yaml — Field.key is instead
# the name of an environment variable, written to .env. os.environ is the
# live source of truth for these, not Config.
_ACRONYMS = {"id", "api", "url", "ai"}


def _humanize_env_var(var: str) -> str:
    """SPOTIFY_CLIENT_ID -> "Spotify Client ID" — a plain label for a raw
    environment variable name, keeping well-known acronyms upper-case."""
    return " ".join(
        word.upper() if word in _ACRONYMS else word.capitalize()
        for word in var.lower().split("_")
    )

_BOTH = edition.EDITIONS
_PC_ONLY = (edition.PC,)
_PANEL_ONLY = (edition.PANEL,)

# Modules a user picks from, with what each one gives them and which editions
# have it. Order is the order they appear in the UI.
_ALL_MODULES: typing.List[typing.Tuple[str, str, str, str, typing.Tuple[str, ...]]] = [
    ("routines", "Routines", "Named sets of steps you run by name, like the morning briefing.",
     "Run my morning briefing", _BOTH),
    ("scheduler", "Timers & reminders", "Timers and alarms that survive a restart.", "Set a 10 minute timer", _BOTH),
    ("notes", "Lists", edition.pick("Shopping and todo lists you add to by voice.",
                                    "Shopping and todo lists you can add to by asking."),
     "Add milk to my shopping list", _BOTH),
    ("maps", "Maps & places", "Places near you and how long it takes to get somewhere.", "Pharmacy near me", _BOTH),
    ("web", "Web search", edition.pick("Search the web, read pages, and click through them to find things.",
                                       "Search the web and read pages."),
     "What's new with Claude?", _BOTH),
    ("system", "Computer health", "Battery, disk space, memory and network.", "How is my computer doing?",
     _PC_ONLY),
    ("system", "Device health", "Disk space, memory, processor load and network.", "How is the device doing?",
     _PANEL_ONLY),
    ("pc", "PC controls", "Volume, brightness, Wi-Fi, Bluetooth, Focus and the player on this computer.",
     "Turn the volume down", _PC_ONLY),
    ("spotify", "Spotify", "Play, pause, skip, search, volume.", "Play some jazz", _BOTH),
    ("gmail", "Gmail", "Read, search and watch your inbox.", "Any important email?", _BOTH),
    ("calendar", "Google Calendar", "Events, availability and free slots.", "What's on today?", _BOTH),
    ("drive", "Google Drive", "Find and read your Drive files; create and edit Docs and Sheets.",
     "What changed in my Drive lately?", _BOTH),
    ("contacts", "Google Contacts",
     "Look people up, save their phone numbers, and email or invite them by name.", "What's Anna's email?",
     _PC_ONLY),
    ("tasks", "Google Tasks", "Your to-do list with due dates, in your Google account.",
     "Add renew passport to my tasks for Friday", _BOTH),
    ("outlook", "Outlook mail", "Read, search and watch your Outlook or Hotmail inbox.", "Any new Outlook email?",
     _BOTH),
    ("outlook_calendar", "Outlook Calendar", "Events, availability and free slots from your Microsoft calendar.",
     "What's on my Outlook calendar today?", _BOTH),
    ("todo", "Microsoft To Do", "Your to-do list with due dates, in your Microsoft account.",
     "What's on my To Do list?", _BOTH),
    ("onedrive", "OneDrive", "Find and read your OneDrive files; create documents and edit Excel sheets.",
     "Find my budget file on OneDrive", _BOTH),
    ("meetings", "Meeting notes", "Records a meeting or call and writes its summary, decisions and to-dos. "
     "The sound is turned into text on this computer.", "Take notes", _PC_ONLY),
    ("vault", "Notes folder", "Read, search and add to a folder of Markdown notes, such as an Obsidian vault.",
     "Add call the dentist to my daily note", _PC_ONLY),
    ("phone", "Phone calls", "Say who to call: Phone Link opens with their number and you press Call. "
     "Needs Google Contacts and Phone Link with your phone connected.", "Call Tom", _PC_ONLY),
    ("home_assistant", "Home Assistant", "Lights, blinds, thermostats, vacuums, scenes.", "Turn off the lights",
     _BOTH),
    ("desktop", "Desktop control", "Open apps, games and windows, clipboard, read and write files.",
     "Open Notepad", _PC_ONLY),
    ("screen", "Screen reading", "Answer questions about the front window. Its screenshot goes to your AI "
     "provider (nowhere with Ollama).", "What does this error say?", _PC_ONLY),
    ("shazam", "Song recognition", "Name the song that is playing.", "What song is this?", _PC_ONLY),
    ("telegram", "Telegram", "Message Wony from your phone, and get reminders there too.",
     "Remind me to call Anna at 5", _BOTH),
    ("mcp", "MCP tool servers", "Connect external Model Context Protocol servers.",
     "What tool servers are connected?", _PC_ONLY),
]

MODULES: typing.List[typing.Tuple[str, str, str, str]] = [
    (key, label, text, example)
    for key, label, text, example, editions in _ALL_MODULES if edition.NAME in editions
]


def modules_elsewhere() -> typing.Set[str]:
    """Switchable modules this edition does not have; modules/ skips them."""
    return {row[0] for row in _ALL_MODULES} - {row[0] for row in MODULES}


# Always on, whatever config.yaml says (see ALWAYS_ON) — listed separately so
# the UI can show them without switches instead of hardcoding their names.
_ALWAYS_ON_MODULES: typing.List[typing.Tuple[str, str, str]] = [
    ("ai", "AI memory", "Remembers facts about you and searches past conversations."),
    ("status", "System status", "Reports what Wony can do and what is broken."),
    ("employer", "Conversation", "Runs your requests through the AI and the other jobs."),
    ("accounts", "Accounts", "Sign in to Google and Microsoft accounts, add more, pick the default."),
    ("errands", "Errands", "Long jobs that run in the background and ask before changing anything."),
    ("basics", "Weather and everyday basics",
     "Weather here or anywhere, time, date, exact sums and unit conversions"
     + edition.pick(", shut down the PC.", ".")),
]

# The one always-on module with something to try, so "what can you do" names it.
_BASICS_EXAMPLE = "What's the weather?"

class Capability(typing.NamedTuple):
    key: str
    label: str
    description: str
    example: str


def capabilities() -> typing.Dict[str, typing.List[Capability]]:
    """Switchable features split into what already works right now and what
    is switched off but available.

    The one source behind the system prompt (modules/ai.py), the chat
    suggestion chips and the welcome card — so "what can Wony do" can't give
    three different answers depending which of them you ask. A module that is
    switched on but broken (a missing package, a bad key) is neither: it has
    its own fix-it hint in system_status/doctor already.
    """
    from helpers.registry import ServiceRegistry

    enabled = Config.enabled_modules()
    statuses = ServiceRegistry.get_module_status()
    working: typing.List[Capability] = []
    available: typing.List[Capability] = []
    if statuses.get("basics", ("", ""))[0] == "enabled":
        working += [
            Capability(key, label, description, _BASICS_EXAMPLE)
            for key, label, description in _ALWAYS_ON_MODULES if key == "basics"
        ]
    for key, label, description, example in MODULES:
        cap = Capability(key, label, description, example)
        if key in enabled:
            state, _ = statuses.get(key, ("", ""))
            if state == "enabled":
                working.append(cap)
        else:
            available.append(cap)
    return {"working": working, "available": available}


# A field the UI renders. restart=True means the change only takes effect after
# Wony is restarted, and the UI says so rather than letting it look broken.
class Field(typing.NamedTuple):
    key: str
    label: str
    kind: str  # text | longtext | number | toggle | choice
    help: str = ""
    choices: typing.Tuple[str, ...] = ()
    # Display text for a choice whose raw value means nothing to someone who
    # has never read the code — a voice name like "af_heart" tells a new user
    # nothing about who they'd be picking. Choices absent from this dict (most
    # of them: device names, "car"/"walking", …) just show their own value.
    choice_labels: typing.Dict[str, str] = {}
    minimum: typing.Optional[float] = None
    maximum: typing.Optional[float] = None
    step: typing.Optional[float] = None
    restart: bool = False
    # Only shown when this module is switched on; a tuple when any of several
    # modules (Google's and Outlook's calendar share one working day) will do.
    module: typing.Union[str, typing.Tuple[str, ...]] = ""
    # Something the user typed about themselves: the assistant is told whether
    # it is set, never what it says (see explain). The page still shows it.
    private: bool = False
    # (text, url) of a page that helps choose a value, shown beside the help.
    link: typing.Optional[typing.Tuple[str, str]] = None
    editions: typing.Tuple[str, ...] = edition.EDITIONS


_ALL_FIELDS: typing.List[typing.Tuple[str, typing.List[Field]]] = [
    ("Assistant", [
        Field("assistant.name", "Name", "text", "What you call it."),
        Field("assistant.owner_name", "Your name", "text", "How it addresses you."),
        Field("assistant.personality", "Personality", "longtext",
              "How it should talk to you, in your own words. "
              "For example: dry humour, short answers."),
        Field("assistant.home_address", "Home address", "text",
              edition.pick(
                  "Used for 'near me' and local weather when Windows location is off. Optional.",
                  "Where this device is, for local weather. Optional — without it the "
                  "internet connection decides, which is good to roughly the city."),
              private=True),
        Field("assistant.quiet.hours", "Quiet hours", "text",
              "When to stay silent, for example 22:00-07:00. Messages still "
              "reach the bell and your phone, without a sound. Reminders and "
              "timers you set still speak. Empty: never.", editions=_PC_ONLY),
        # The panel makes no sound of its own, so quiet hours only concern the phone.
        Field("assistant.quiet.hours", "Quiet hours", "text",
              "When messages reach your phone without a sound, for example "
              "22:00-07:00. Reminders and timers you set still ring. Empty: never.",
              module="telegram", editions=_PANEL_ONLY),
        Field("assistant.quiet.during_focus", "Quiet during Focus", "toggle",
              "Also stay silent while Windows is hiding notification pop-ups.", editions=_PC_ONLY),
        Field("assistant.dnd.during_meetings", "Do not disturb during meetings", "toggle",
              "During a calendar event with guests or a video call link, or while "
              "meeting notes are being taken, alerts, reminders and timers wait and "
              "reach you afterwards.", editions=_PC_ONLY),
    ]),
    ("Voice", [
        Field("voice.tts_voice", "Voice", "choice",
              "Which voice speaks the replies. The names mean little until you hear them: "
              "open the page below, pick a voice there and press Generate.",
              link=("Hear the voices", "https://huggingface.co/spaces/hexgrad/Kokoro-TTS"),
              choices=("af_heart", "af_sarah", "af_bella", "am_michael", "am_adam",
                       "bf_emma", "bf_isabella", "bm_george", "bm_lewis"),
              choice_labels={
                  "af_heart": "Heart — US, female", "af_sarah": "Sarah — US, female",
                  "af_bella": "Bella — US, female", "am_michael": "Michael — US, male",
                  "am_adam": "Adam — US, male", "bf_emma": "Emma — UK, female",
                  "bf_isabella": "Isabella — UK, female", "bm_george": "George — UK, male",
                  "bm_lewis": "Lewis — UK, male",
              }, editions=_PC_ONLY),
        Field("voice.speed", "Speaking speed", "number", "1.0 is normal.",
              minimum=0.5, maximum=2.0, step=0.1, editions=_PC_ONLY),
        Field("voice.volume", "Speaking volume", "number", "0 is silent, 1 is loudest.",
              minimum=0.0, maximum=1.0, step=0.05, editions=_PC_ONLY),
        Field("voice.stt.silence_ms", "Pause before answering", "number",
              "Milliseconds of silence that end your sentence. Raise it if you get cut off.",
              minimum=200, maximum=3000, step=50, editions=_PC_ONLY),
        Field("voice.conversation.enabled", "Keep listening after a reply", "toggle",
              "Carry on a back-and-forth without repeating the wake word.", editions=_PC_ONLY),
        Field("voice.conversation.follow_up_timeout", "How long to keep listening after a reply",
              "number", "Seconds of silence before Wony stops listening.",
              minimum=1, maximum=15, step=0.5, editions=_PC_ONLY),
        Field("voice.barge_in.enabled", "Let me interrupt", "toggle",
              "Talking over a reply stops it.", editions=_PC_ONLY),
        Field("voice.media_pause.enabled", "Pause my music while talking", "toggle",
              "Pauses Spotify, videos and other players, then resumes them.", editions=_PC_ONLY),
        Field("voice.hotkeys.push_to_talk", "Push-to-talk key", "text",
              'Key combination that starts listening, e.g. "<ctrl>+<alt>+w". '
              "Use three keys: a single key also starts listening every time you "
              "press it in any app. Leave empty to switch it off.", restart=True, editions=_PC_ONLY),
        Field("voice.input_device", "Microphone", "choice",
              "Which microphone Wony listens with.", restart=True, editions=_PC_ONLY),
        Field("voice.output_device", "Speakers", "choice",
              "Where Wony's voice plays.", restart=True, editions=_PC_ONLY),
    ]),
    ("Wake word", [
        Field("voice.wake_word.enabled", "Listen for a wake word", "toggle",
              "Start a conversation hands-free.", restart=True, editions=_PC_ONLY),
        Field("voice.wake_word.phrase", "Wake phrase", "choice",
              "The built-in phrases. Your own phrase needs a trained model: see docs/developers.md.",
              choices=("hey jarvis", "alexa", "hey mycroft", "hey rhasspy"), restart=True, editions=_PC_ONLY),
        Field("voice.wake_word.threshold", "Wake sensitivity", "number",
              "Lower triggers more easily, and also more often by mistake.",
              minimum=0.1, maximum=0.9, step=0.05, restart=True, editions=_PC_ONLY),
    ]),
    ("AI", [
        Field("ai.provider", "AI provider", "choice",
              "Which service answers. Leave on auto to use whichever key is in .env — "
              "Anthropic first, then Gemini. Claude and Gemini always use their fastest "
              "model. Claude isn't used to train Anthropic's models; Gemini's free tier "
              "is reviewed and used to train Google's, a paid key isn't; "
              + edition.pick("Ollama runs on this computer and nothing leaves it.",
                             "Ollama is a server you run yourself, so nothing goes to a cloud."),
              choices=("anthropic", "gemini", "ollama"), restart=True),
        Field("ANTHROPIC_API_KEY", "Anthropic API key", "secret",
              "Used when the AI provider is Anthropic (Claude). Get one at "
              "console.anthropic.com.", restart=True, editions=_PC_ONLY),
        Field("GEMINI_API_KEY", "Gemini API key", "secret",
              "Used when the AI provider is Gemini. Get one at aistudio.google.com.",
              restart=True, editions=_PC_ONLY),
        Field("ai.ollama_model", "Ollama model", "text",
              "The model name you pulled, e.g. llama3.1. Only used with Ollama.",
              restart=True),
        Field("ai.history.max_turns", "Conversation memory", "number",
              "How many past exchanges it keeps in mind during a chat.",
              minimum=1, maximum=50, step=1),
        Field("ai.smarter_answers", "Harder questions", "choice",
              "When a question needs more than Wony can do well (a small model on this computer "
              "especially), it can offer to ask Claude's Sonnet or Gemini's Pro instead. It always "
              "asks you first, and says what will be sent. Costs more than everyday answers."
              + edition.pick("", " Only offered for a service whose key is saved."),
              choice_labels={
                  "myself": "Answer them myself",
                  "anthropic": "Ask Claude (Sonnet) — smarter, costs more",
                  "gemini": "Ask Gemini (Pro) — smarter, costs more",
              },
              restart=True),
        Field("ai.hide_mail_and_calendar", "Keep my email and calendar from the AI", "toggle",
              "On: Wony still finds your mail and events, but shows them to you exactly as "
              "they are, and your AI provider never sees what is in them. It can't "
              "summarise them, answer questions about them, turn an email into an event or "
              "send them to a smarter AI. With Ollama they stay "
              + edition.pick("on this computer anyway.", "on your own server anyway.")),
    ]),
    ("What Wony may do on its own", [
        Field("modules.gmail.allow_write", "Change my mailbox", "toggle",
              "Send, reply, delete, and mark mail as read. "
              "Off: emails are saved as drafts for you to send yourself.",
              module="gmail"),
        Field("modules.calendar.allow_write", "Change my calendar and send invitations", "toggle",
              "Create, change and delete events, and email invitations to the people on "
              "them. Off: it tells you what to add instead of adding it.",
              module="calendar"),
        Field("modules.drive.allow_write", "Change my Drive files", "toggle",
              edition.pick("Create Google Docs, add to Docs and Sheets, and upload files. ",
                           "Create Google Docs and add to Docs and Sheets. ")
              + "Off: it can find and read your files only. Turning it on asks Google once more.",
              module="drive"),
        Field("modules.contacts.allow_write", "Change my contacts", "toggle",
              "Add phone numbers to your Google Contacts when you ask. "
              "Off: it can look people up and call them, but not change anyone. "
              "Turning it on asks Google once more.",
              module="contacts", editions=_PC_ONLY),
        Field("modules.outlook.allow_write", "Change my Outlook mailbox", "toggle",
              "Send, reply, delete, and mark Outlook mail as read. Off: emails are saved as "
              "drafts for you to send yourself. Microsoft cannot take a permission back once "
              "given, so this switch is what keeps Wony from changing your mail.",
              module="outlook"),
        Field("modules.outlook_calendar.allow_write", "Change my Outlook calendar and send invitations", "toggle",
              "Create, change and delete Outlook events, and invite people to them. Off: it tells "
              "you what to add instead of adding it. Turning it on asks Microsoft once more.",
              module="outlook_calendar"),
        Field("modules.onedrive.allow_write", "Change my OneDrive files", "toggle",
              edition.pick("Create documents, add to Excel sheets, and upload files. ",
                           "Create documents and add to Excel sheets. ")
              + "Off: it can find and read your files only. Turning it on asks Microsoft once more.",
              module="onedrive"),
        Field("modules.todo.allow_write", "Change my To Do tasks", "toggle",
              "Add, tick off, change and delete tasks in Microsoft To Do. Off: it can read your "
              "tasks and tells you what to add. Turning it on asks Microsoft once more.",
              module="todo"),
        Field("modules.tasks.allow_write", "Change my tasks", "toggle",
              "Add, tick off, change and delete tasks in Google Tasks. "
              "Off: it can read your tasks and tells you what to add. Turning it on asks Google once more.",
              module="tasks"),
        Field("modules.vault.allow_write", "Add to my notes", "toggle",
              "Add lines to your daily note and start or add to other notes in your notes folder. "
              "Off: it can read and search them only.",
              module="vault", editions=_PC_ONLY),
        Field("modules.home_assistant.allow_locks", "Unlock doors and open the garage", "toggle",
              "Off: lights and blinds still work, locks and alarms do not.",
              module="home_assistant"),
        Field("modules.desktop.allow_actions", "Type and click for me", "toggle",
              "Off: it can look at the screen and read files, but not act on "
              "them — no typing, clicking, or writing files.",
              module="desktop", editions=_PC_ONLY),
        Field("modules.mcp.allow_install", "Install MCP tool servers", "toggle",
              "Off: it tells you the command instead of running it. "
              "An MCP server is a program that runs on this computer.",
              module="mcp", editions=_PC_ONLY),
        Field("modules.basics.allow_power_off", "Power off this device", "toggle",
              "Off: it refuses to shut down or restart the Pi.", editions=_PANEL_ONLY),
        Field("assistant.proactive.enabled", "Speak up on its own", "toggle",
              "Off: Wony only answers. On: it can start a conversation about "
              + edition.pick("a meeting about to start or important mail. ",
                             "a full disk, the device running hot, a meeting about to start or "
                             "important mail. ")
              + "Ask 'what do you watch for' to see the full list.",
              restart=True),
        Field("assistant.memory.learn_from_my_data", "Learn about me on its own", "toggle",
              "Off: Wony remembers only what you tell it to remember. On: it reads "
              "back your own conversations, and your sent mail if Gmail or Outlook is on, to "
              "save facts about you and how you write. Ask 'what do you know about "
              "me' to see and correct them.",
              restart=True),
        Field("modules.desktop.share_window_title", "Tell it what I'm looking at", "toggle",
              "Sends the title of the window in front to your AI provider with every "
              "message, so 'what does this mean' has something to point at. Window "
              "titles name documents, browser tabs and who you are chatting to.",
              module="desktop", editions=_PC_ONLY),
    ]),
    ("Telegram", [
        Field("modules.telegram.owner", "Paired chat", "text",
              "Filled in when you pair. Until then the code to send your bot is shown "
              "here, and in the bell. Only the paired chat can talk to Wony. "
              "Clear it to disconnect or pair another.",
              module="telegram", private=True),
        Field("modules.telegram.forward_notifications", "Send reminders to Telegram", "toggle",
              "Timers, reminders and alerts also arrive in your Telegram chat.",
              module="telegram"),
    ]),
    (edition.pick("This computer", "This device"), [
        Field("modules.home_assistant.base_url", "Home Assistant address", "text",
              "The same address you open in a browser.", module="home_assistant"),
        Field("modules.meetings.keep_audio", "Keep the sound of meetings", "toggle",
              "Off: the recording is deleted once it has been written out as text.",
              module="meetings", editions=_PC_ONLY),
        Field("modules.vault.path", "Notes folder", "text",
              "The folder your Markdown notes are in, for example your Obsidian vault. "
              "They stay on this computer.", module="vault", editions=_PC_ONLY),
        Field("modules.maps.travel_mode", "How you usually get around", "choice",
              "Used when you ask how long it takes to get somewhere.",
              choices=("car", "public transport", "walking", "cycling"), module="maps"),
        Field("modules.spotify.device", "Play Spotify on", "choice",
              "Where music starts. You can also switch it from the player while "
              "something is playing.", module="spotify"),
        Field("modules.calendar.work_start_hour", "Working day starts", "number",
              "Used when finding free time.", minimum=0, maximum=23, step=1,
              module=("calendar", "outlook_calendar")),
        Field("modules.calendar.work_end_hour", "Working day ends", "number",
              minimum=1, maximum=24, step=1, module=("calendar", "outlook_calendar")),
        Field("tray.notify_on_ready", "Say hello at startup", "toggle",
              "Show a notification when Wony finishes starting.", editions=_PC_ONLY),
        Field("tray.open_browser_on_start", "Open the web page at startup", "toggle", editions=_PC_ONLY),
        Field("kiosk.idle_minutes", "Go to the clock after", "number",
              "Minutes of nobody touching the screen before it shows the clock.",
              minimum=1, maximum=240, step=1, editions=_PANEL_ONLY),
        Field("kiosk.home_columns", "Home screen columns", "choice",
              "How many tiles fit across the Home tab.", choices=("3", "4"), editions=_PANEL_ONLY),
        Field("kiosk.confirm_all_devices", "Ask before every device", "toggle",
              "Off: tapping a light, blind, thermostat or vacuum on the panel "
              "runs it right away. On: every device asks first, same as a lock.",
              editions=_PANEL_ONLY),
        Field("server.port", "Connection port", "number",
              "The port the touch panel connects to. Change only if something else already uses it.",
              minimum=1024, maximum=65535, step=1, restart=True, editions=_PANEL_ONLY),
        Field("models.preload", "Load speech models at startup", "toggle",
              "Faster first reply, but holds memory the whole time Wony runs.",
              restart=True, editions=_PC_ONLY),
    ]),
]

_FIELDS: typing.List[typing.Tuple[str, typing.List[Field]]] = [
    (title, [field for field in fields if edition.NAME in field.editions])
    for title, fields in _ALL_FIELDS
    if any(edition.NAME in field.editions for field in fields)
]


def _dynamic_secret_fields() -> typing.List[Field]:
    """One secret Field per environment variable a switchable module declared
    as required, so its page can be fully set up without touching .env.

    Read from the registry rather than hand-listed here: every module already
    declares its own env_vars on its Requirement (see helpers/requirements.py),
    and duplicating that list here is exactly the kind of copy CLAUDE.md's
    "consolidate" rule warns against — it would drift the moment a module's
    requirement changed.
    """
    from helpers.registry import ServiceRegistry

    known_modules = {key for key, _, _, _ in MODULES}
    fields: typing.List[Field] = []
    seen: typing.Set[str] = set()
    for module_name, requires in ServiceRegistry.get_module_requirements().items():
        if module_name not in known_modules:
            continue
        for var in getattr(requires, "env_vars", None) or []:
            if var in seen:
                continue
            seen.add(var)
            fields.append(Field(
                key=var,
                label=_humanize_env_var(var),
                kind="secret",
                help=getattr(requires, "setup_hint", "") or f"Sets {var} in .env.",
                module=module_name,
                # The Telegram bot starts as soon as its token is saved (apply).
                restart=var != "TELEGRAM_BOT_TOKEN",
            ))
    return fields


# Keys a module works without but does better with. Requirements only declare
# what a module cannot run without, so these never reach _dynamic_secret_fields.
_OPTIONAL_SECRETS: typing.List[Field] = [
    Field("TAVILY_API_KEY", "Tavily API key", "secret",
          "Better web search results (free key at tavily.com). Search works without it.",
          module="web"),
    Field("GOOGLE_MAPS_API_KEY", "Google Maps API key", "secret",
          "Optional. Adds ratings, opening hours, live traffic and public transport. "
          "Needs a Google Cloud billing account; Wony stays inside Google's free "
          "monthly allowance and switches back to OpenStreetMap before it runs out.",
          module="maps"),
]


def _all_sections() -> typing.List[typing.Tuple[str, typing.List[Field]]]:
    # The panel has no way to type a key: setup asks for them.
    if edition.is_panel():
        return _FIELDS
    dynamic = _dynamic_secret_fields()
    dynamic += [f for f in _OPTIONAL_SECRETS if f.key not in {d.key for d in dynamic}]
    return _FIELDS + [("Integration keys", dynamic)] if dynamic else _FIELDS


def secret_env_keys() -> typing.List[str]:
    """Every environment-variable key that holds a secret value (API keys,
    OAuth client secrets). Read by helpers/logger.py so a value never lands
    in a log file verbatim."""
    return [field.key for _, fields in _all_sections() for field in fields if field.kind == "secret"]


def _field_by_key(key: str) -> typing.Optional[Field]:
    for _, fields in _all_sections():
        for field in fields:
            if field.key == key:
                return field
    return None


# Choice fields where null in config.yaml means "decide for me", and the word
# the UI shows for it.
_NULL_CHOICE = {
    "ai.provider": "auto",
    "ai.smarter_answers": "myself",
    "voice.input_device": "Windows default",
    "voice.output_device": "Windows default",
    "modules.spotify.device": "This device",
}


def _device_choices(kind: str) -> typing.Callable[[], typing.List[str]]:
    def names() -> typing.List[str]:
        try:
            from helpers.mic import device_names

            return device_names(kind)
        except Exception:
            return []  # no audio stack installed: only "Windows default" is offered
    return names


# Choices that depend on this machine, read when the page asks for them.
def _services_with_a_key() -> typing.List[str]:
    from helpers.model import smarter_services

    return smarter_services()


def _spotify_devices() -> typing.List[str]:
    from helpers.registry import ServiceRegistry

    spotify = ServiceRegistry.get_service_instance("spotify")
    try:
        return spotify.device_names() if spotify else []
    except Exception:
        return []  # Spotify unreachable: only the current choice is offered


_DYNAMIC_CHOICES: typing.Dict[str, typing.Callable[[], typing.List[str]]] = {
    "voice.input_device": _device_choices("input"),
    "voice.output_device": _device_choices("output"),
    "modules.spotify.device": _spotify_devices,
    # Only what can be done: a service without a key is not offered.
    "ai.smarter_answers": _services_with_a_key,
}

# Fields shown only while this is true. A choice that has nothing to choose
# between — no key saved — is not shown, so nobody is asked what cannot be done.
_SHOWN_WHEN: typing.Dict[str, typing.Callable[[], bool]] = {
    "ai.smarter_answers": lambda: bool(_services_with_a_key()),
}


def _modules_of(field: Field) -> typing.Tuple[str, ...]:
    if not field.module:
        return ()
    return (field.module,) if isinstance(field.module, str) else tuple(field.module)


def _shown(field: Field, enabled: typing.Collection[str]) -> bool:
    if field.module and not any(m in enabled for m in _modules_of(field)):
        return False
    condition = _SHOWN_WHEN.get(field.key)
    return condition() if condition else True


def _current(field: Field) -> typing.Any:
    if field.kind == "secret":
        # Never hand the actual secret to the browser — only whether it's set.
        return bool(os.environ.get(field.key))
    value = Config.get(field.key)
    if field.key in _NULL_CHOICE and value is None:
        return _NULL_CHOICE[field.key]
    return value


def _choices_for(field: Field, value: typing.Any) -> typing.List[str]:
    """The offered choices, plus whatever is configured now.

    A hand-edited config (a custom wake word, say) must not vanish from the UI
    just because it is not one of the presets.
    """
    choices = list(field.choices)
    if field.key in _DYNAMIC_CHOICES:
        choices += _DYNAMIC_CHOICES[field.key]()
    if field.key in _NULL_CHOICE and _NULL_CHOICE[field.key] not in choices:
        choices.insert(0, _NULL_CHOICE[field.key])
    current = "" if value is None else str(value)
    if current and current not in choices:
        choices.append(current)
    return choices


def _live_note(field: Field) -> str:
    """What a running module can add to a setting's help that no fixed text can,
    like a pairing code. The page gets it; the assistant never does (explain)."""
    if not field.module:
        return ""
    from helpers.registry import ServiceRegistry

    for module in _modules_of(field):
        note = getattr(ServiceRegistry.get_service_instance(module), "setting_note", None)
        if note:
            return note(field.key)
    return ""


def _describe_field(field: Field) -> typing.Dict[str, typing.Any]:
    value = _current(field)
    return {
        "key": field.key,
        "label": field.label,
        "kind": field.kind,
        "help": " ".join(part for part in (field.help, _live_note(field)) if part),
        "choices": _choices_for(field, value) if field.kind == "choice" else [],
        "choice_labels": field.choice_labels,
        "link": {"text": field.link[0], "url": field.link[1]} if field.link else None,
        "min": field.minimum,
        "max": field.maximum,
        "step": field.step,
        "restart": field.restart,
        "modules": list(_modules_of(field)),
        "value": value,
    }


def describe_field(key: str) -> typing.Dict[str, typing.Any]:
    """One field as the page gets it, so setup.py can ask about a setting in the
    page's own words instead of keeping a second copy of them."""
    field = _field_by_key(key)
    if field is None:
        raise SettingsError(f"'{key}' is not a setting that can be changed here.")
    return _describe_field(field)


def where(key: str) -> str:
    """Where a setting sits on the Settings page, in the page's own words, for a
    message that sends the user there — a renamed label cannot leave it stale."""
    for title, fields in _all_sections():
        for field in fields:
            if field.key == key:
                return f"'{field.label}' under Settings → {title}"
    raise SettingsError(f"'{key}' is not a setting that can be changed here.")


# A broad keyword ("voice") must not put the whole page into the prompt.
_MAX_EXPLAINED = 8
_MAX_VALUE_CHARS = 200


def _say(field: Field, value: typing.Any) -> str:
    if field.kind == "secret" or field.private:
        return "set" if value else "not set"
    if field.kind == "toggle":
        return "on" if value else "off"
    if value is None or value == "":
        return "empty"
    return str(field.choice_labels.get(str(value), value))[:_MAX_VALUE_CHARS]


def _allowed(field: Field, value: typing.Any) -> str:
    if field.kind == "choice":
        return ", ".join(field.choice_labels.get(name, name) for name in _choices_for(field, value))
    if field.kind == "number" and field.minimum is not None and field.maximum is not None:
        return f"{field.minimum:g} to {field.maximum:g}"
    return ""


def _feature_state(key: str, enabled: typing.Set[str]) -> str:
    """Whether a feature works and, if not, what it is waiting for."""
    from helpers.registry import ModuleStatus, ServiceRegistry
    from helpers.requirements import evaluate

    state, reason = ServiceRegistry.get_module_status().get(key, ("", ""))
    if key in enabled:
        if state == ModuleStatus.ENABLED:
            return "on and working."
        if state in ("", ModuleStatus.DISABLED):
            return "switched on, but not running yet: it starts after Wony restarts."
        hint = ServiceRegistry.get_module_hints().get(key, "")
        return f"on but not working: {reason or state}. {hint}".strip()
    requirement = ServiceRegistry.get_module_requirements().get(key)
    if requirement is None:
        return "off."
    ready, missing = evaluate(requirement)
    if ready:
        return "off. Everything it needs is already here."
    return f"off. It still needs: {missing}. {requirement.setup_hint}".strip()


def _setting_line(title: str, field: Field, enabled: typing.Set[str]) -> str:
    value = _current(field)
    parts = [f"- {field.label}: now {_say(field, value)}."]
    allowed = _allowed(field, value)
    if allowed:
        parts.append(f"It can be: {allowed}.")
    if field.help:
        parts.append(field.help if field.help.endswith((".", "!", "?")) else field.help + ".")
    parts.append(f"Under Settings → {title}.")
    parts.append("Needs a restart of Wony to apply." if field.restart else "Applies right away.")
    if field.module and not any(m in enabled for m in _modules_of(field)):
        names = [next((label for key, label, _, _ in MODULES if key == m), m) for m in _modules_of(field)]
        parts.append(f"Only shown once {' or '.join(names)} is switched on.")
    return " ".join(parts)


def explain(words: typing.List[str]) -> str:
    """The features and settings that match the keywords, as the assistant should
    relay them: what each is now, what it can be, where to change it.

    Secrets and private values are only ever reported as set or not set. Empty
    when nothing matches.
    """
    enabled = Config.enabled_modules()
    pairs = [(title, field) for title, section in _all_sections() for field in section]
    features = [
        MODULES[index] for index in lookup.rank(
            words, [(f"{key} {text}".lower(), label.lower()) for key, label, text, _ in MODULES]
        )
    ]
    fields = [
        pairs[index] for index in lookup.rank(
            words, [(f"{title} {field.key} {field.help}".lower(), field.label.lower()) for title, field in pairs]
        )
    ]

    lines: typing.List[str] = []
    if features:
        lines.append("Features:")
        lines += [
            f'- {label}: {text} It is {_feature_state(key, enabled)} Try: "{example}"'
            for key, label, text, example in features[:_MAX_EXPLAINED]
        ]
    if fields:
        lines.append("Settings:")
        lines += [_setting_line(title, field, enabled) for title, field in fields[:_MAX_EXPLAINED]]
        if len(fields) > _MAX_EXPLAINED:
            lines.append(f"({len(fields) - _MAX_EXPLAINED} more match: ask about one by name.)")
    if lines:
        lines.append(
            edition.pick(
                "Features are switched on and off on the Features page and settings on the "
                "Settings page. I cannot change either myself.",
                "Features and settings are both changed on the Settings screen (the cog in "
                "the top bar). I cannot change either myself.")
        )
    return "\n".join(lines)


def overview() -> str:
    """Every setting and feature by name, for a question that names none."""
    enabled = Config.enabled_modules()
    lines = ["Settings, by section of the Settings page:"]
    for title, fields in _all_sections():
        shown = [field.label for field in fields if _shown(field, enabled)]
        if shown:
            lines.append(f"- {title}: {', '.join(shown)}")
    lines.append(
        "Features: "
        + ", ".join(f"{label} ({'on' if key in enabled else 'off'})" for key, label, _, _ in MODULES)
    )
    return "\n".join(lines)


def describe() -> typing.Dict[str, typing.Any]:
    """Everything the settings UI needs: the fields, their values, the modules."""
    enabled = Config.enabled_modules()
    sections = []
    for title, fields in _all_sections():
        shown = [_describe_field(field) for field in fields if _shown(field, enabled)]
        if shown:
            sections.append({"title": title, "fields": shown})

    from helpers import usage

    return {
        "sections": sections,
        "usage": usage.describe(),
        "modules": [
            {"key": key, "label": label, "help": help_text, "example": example, "enabled": key in enabled, "always_on": False}
            for key, label, help_text, example in MODULES
        ] + [
            {"key": key, "label": label, "help": help_text, "example": "", "enabled": True, "always_on": True}
            for key, label, help_text in (_ALWAYS_ON_MODULES if edition.is_pc() else [])
        ],
        "config_file": CONFIG_FILE,
    }


class SettingsError(Exception):
    """A value the UI sent cannot go into config.yaml."""


def _ensure_config_file() -> None:
    """Create config.yaml from the example if it is missing.

    Someone running on the shipped defaults has no config.yaml at all, and
    writing to a file that does not exist would report success and change
    nothing.
    """
    import shutil

    if os.path.exists(CONFIG_FILE):
        return
    example = repo_path(edition.EXAMPLE_CONFIG)
    if not os.path.exists(example):
        raise SettingsError(f"{edition.EXAMPLE_CONFIG} is missing, so config.yaml cannot be created.")
    shutil.copyfile(example, CONFIG_FILE)


def _ensure_env_file() -> None:
    """Create .env if it is missing, same reasoning as _ensure_config_file."""
    if os.path.exists(ENV_FILE):
        return
    with open(ENV_FILE, "w", encoding="utf-8") as handle:
        handle.write("# Wony secrets — never commit this file.\n")


def _coerce(field: Field, value: typing.Any) -> typing.Any:
    if field.kind == "toggle":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("true", "1", "yes", "on")

    if field.kind == "number":
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise SettingsError(f"{field.label} needs to be a number.") from None
        if field.minimum is not None and number < field.minimum:
            raise SettingsError(f"{field.label} cannot be below {field.minimum:g}.")
        if field.maximum is not None and number > field.maximum:
            raise SettingsError(f"{field.label} cannot be above {field.maximum:g}.")
        if field.step is not None and float(field.step).is_integer() and field.step >= 1:
            return int(round(number))
        return round(number, 3)

    text = "" if value is None else str(value).strip()

    if field.kind == "choice":
        choices = _choices_for(field, _current(field))
        if text not in choices:
            raise SettingsError(f"{field.label} must be one of: {', '.join(choices)}.")
        if text == _NULL_CHOICE.get(field.key):
            return None
        # Home screen columns is a choice of numbers and stays one in the file.
        return int(text) if field.key == "kiosk.home_columns" else text

    if field.key == "assistant.quiet.hours":
        from helpers import quiet

        try:
            quiet.parse(text)
        except ValueError:
            raise SettingsError(f"{field.label} needs a range like 22:00-07:00, or nothing.") from None
    if field.key == "voice.hotkeys.push_to_talk" and not text:
        return None
    return text


def apply(
    updates: typing.Dict[str, typing.Any],
    modules: typing.Optional[typing.List[str]] = None,
) -> typing.Dict[str, typing.Any]:
    """Write settings to config.yaml and reload them.

    Returns which keys changed and whether a restart is needed for them to take
    effect. Unknown keys are refused rather than written: this endpoint must not
    become a way to put arbitrary text into the config file.
    """
    to_write: typing.Dict[str, typing.Any] = {}
    env_updates: typing.Dict[str, str] = {}
    restart = False

    for key, value in (updates or {}).items():
        field = _field_by_key(key)
        if field is None:
            raise SettingsError(f"'{key}' is not a setting that can be changed here.")
        coerced = _coerce(field, value)
        if field.kind == "secret":
            if not coerced:
                # Blank means "leave it as it is" — describe() never sends the
                # real value back, so an untouched field always looks blank.
                continue
            env_updates[field.key] = coerced
        else:
            to_write[key] = coerced
        restart = restart or field.restart

    if modules is not None:
        known = {key for key, _, _, _ in MODULES}
        unknown = [name for name in modules if name not in known]
        if unknown:
            raise SettingsError(f"Unknown module(s): {', '.join(unknown)}.")
        # Always-on modules are not written: the registry treats them as on
        # whatever the file says, and listing them reads like a choice.
        to_write["enabled_modules"] = [key for key, _, _, _ in MODULES if key in set(modules)]
        restart = True

    written: typing.List[str] = []
    if to_write:
        _ensure_config_file()
        written += config_writer.update(CONFIG_FILE, to_write)
    if env_updates:
        _ensure_env_file()
        try:
            written += env_writer.update(ENV_FILE, env_updates)
        except ValueError as e:
            raise SettingsError(str(e)) from e
        for var, val in env_updates.items():
            # A module built its client from the old (missing) value once at
            # startup, so this alone isn't enough — restart_required below
            # still applies. Setting it now just means a later retry or
            # restart sees it without the user re-typing anything.
            os.environ[var] = val

    if not written:
        return {"written": [], "restart_required": False}

    Config.load()  # settings read through Config.get() take effect immediately
    if "TELEGRAM_BOT_TOKEN" in env_updates:
        from modules.telegram import token_saved

        token_saved()
    return {"written": written, "restart_required": restart}
