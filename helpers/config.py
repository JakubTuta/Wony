import os
import typing

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict
from pydantic_settings.sources import YamlConfigSettingsSource

from helpers import edition

_MISSING = object()

# Modules that are not a user choice: without them there is no conversation, no
# way to see what is broken, and no agent loop at all. They are never listed in
# enabled_modules and never appear on the settings page — before this they only
# stayed on because their jobs passed module_name=None, which left them with a
# blank badge in the UI and in `what can you do`.
ALWAYS_ON = ("ai", "status", "employer", "accounts", "basics", "errands")


class ProactiveSettings(BaseModel):
    # Ships off: an assistant that starts talking on its own has to be asked
    # for. See helpers/triggers.py for what it would watch.
    enabled: bool = False


class MemorySettings(BaseModel):
    # Ships off: storing things the user never asked to have stored, and reading
    # their sent mail to do it, is a decision they make. See helpers/learn.py.
    learn_from_my_data: bool = False


class QuietSettings(BaseModel):
    # "22:00-07:00": no sound then (helpers/quiet.py). Empty: never.
    hours: str = ""
    during_focus: bool = False


class DndSettings(BaseModel):
    # Do not disturb turns itself on during calendar meetings, and while meeting
    # notes are being taken (helpers/dnd.py).
    during_meetings: bool = False


class KioskSettings(BaseModel):
    """The panel's screen itself, as opposed to what is on it."""

    # Minutes of nobody touching the screen before it switches to the clock.
    idle_minutes: int = 15
    # Home tab tile grid: 3 columns (default) or 4.
    home_columns: int = 3
    # Off (default): a direct tap on a non-guarded device (lights, blinds,
    # climate, vacuum) runs immediately — the tap is the confirmation. On:
    # every device control shows the confirm sheet, same as a guarded one.
    confirm_all_devices: bool = False


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8000


class BasicsSettings(BaseModel):
    # Panel only: whether power off and restart are allowed from the screen.
    # There is no console on the device to type a confirmation into.
    allow_power_off: bool = False


class AssistantSettings(BaseModel):
    name: str = "Wony"
    owner_name: str = "User"
    personality: str = "Friendly and concise."
    # Used for "near me" when Windows can't tell where this computer is.
    home_address: str = ""
    proactive: ProactiveSettings = Field(default_factory=ProactiveSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    quiet: QuietSettings = Field(default_factory=QuietSettings)
    dnd: DndSettings = Field(default_factory=DndSettings)


class SttSettings(BaseModel):
    silence_ms: int = 700


class MediaPauseSettings(BaseModel):
    enabled: bool = True


class ConversationSettings(BaseModel):
    enabled: bool = True
    follow_up_timeout: float = 3.0


class BargeInSettings(BaseModel):
    enabled: bool = True


class HotkeySettings(BaseModel):
    # pynput combination; null/empty disables it. Three keys on purpose: pynput ignores
    # extra held keys, so a two-key binding like ctrl+l also fired on ctrl+shift+l.
    push_to_talk: typing.Optional[str] = "<ctrl>+<alt>+w"


class WakeWordSettings(BaseModel):
    enabled: bool = False
    # A built-in phrase, or a custom one trained into models/ (helpers/wakeword.py).
    phrase: str = "hey jarvis"
    threshold: float = 0.5


class VoiceSettings(BaseModel):
    tts_voice: str = "af_heart"
    speed: float = 1.0
    volume: float = 0.6
    model_path: str = "models/kokoro-v1.0.onnx"
    voices_path: str = "models/voices-v1.0.bin"
    input_device: typing.Optional[typing.Union[int, str]] = None
    output_device: typing.Optional[typing.Union[int, str]] = None
    stt: SttSettings = Field(default_factory=SttSettings)
    media_pause: MediaPauseSettings = Field(default_factory=MediaPauseSettings)
    conversation: ConversationSettings = Field(default_factory=ConversationSettings)
    barge_in: BargeInSettings = Field(default_factory=BargeInSettings)
    wake_word: WakeWordSettings = Field(default_factory=WakeWordSettings)
    hotkeys: HotkeySettings = Field(default_factory=HotkeySettings)


class HistorySettings(BaseModel):
    max_turns: int = 5


class AiSettings(BaseModel):
    provider: typing.Optional[str] = None
    # Claude and Gemini always use their fastest model (helpers/model.py).
    ollama_model: str = "llama3.1"
    history: HistorySettings = Field(default_factory=HistorySettings)
    # Gmail and Calendar results go to the user as they are and never to the
    # model (helpers/private_data.py). Off by default: it costs summaries.
    hide_mail_and_calendar: bool = False
    # Which service a hard question may be handed to, after the user says yes each
    # time (modules/ai.py). Null: Wony answers everything itself.
    smarter_answers: typing.Optional[str] = None


class TraySettings(BaseModel):
    notify_on_ready: bool = True
    open_browser_on_start: bool = False


class ModelsSettings(BaseModel):
    # False: load Whisper/Kokoro lazily on first wake instead of at startup,
    # so idle tray holds only the tiny always-on wake-word model.
    preload: bool = False


class HomeAssistantSettings(BaseModel):
    # homeassistant.local is the standard mDNS hostname a stock install answers on.
    base_url: str = "http://homeassistant.local:8123"
    allow_locks: bool = False


class GmailSettings(BaseModel):
    allow_write: bool = False


class CalendarSettings(BaseModel):
    work_start_hour: int = 9
    work_end_hour: int = 18
    allow_write: bool = False


class DriveSettings(BaseModel):
    allow_write: bool = False


class OutlookSettings(BaseModel):
    allow_write: bool = False


class OutlookCalendarSettings(BaseModel):
    allow_write: bool = False


class OnedriveSettings(BaseModel):
    allow_write: bool = False


class TodoSettings(BaseModel):
    allow_write: bool = False


class ContactsSettings(BaseModel):
    allow_write: bool = False


class TasksSettings(BaseModel):
    allow_write: bool = False


class MeetingsSettings(BaseModel):
    # Ships off: the sound is deleted once its transcript is saved.
    keep_audio: bool = False


class VaultSettings(BaseModel):
    path: str = ""
    allow_write: bool = False


class DesktopSettings(BaseModel):
    allow_actions: bool = False
    # Ships off: a window title names documents, browser tabs and who you are
    # chatting to, and this sends it to the AI provider on every request.
    share_window_title: bool = False


class MapsSettings(BaseModel):
    # car | public transport | walking | cycling (modules/maps.py reads aliases).
    travel_mode: str = "car"


class SpotifySettings(BaseModel):
    # Name of the Spotify device music starts on; null is the device Wony runs on.
    device: typing.Optional[str] = None


class McpSettings(BaseModel):
    allow_install: bool = False


class TelegramSettings(BaseModel):
    # The one Telegram chat Wony answers, filled in when pairing succeeds. A
    # hand-typed YAML number would otherwise be rejected as not-a-string.
    owner: str = ""
    forward_notifications: bool = True

    @field_validator("owner", mode="before")
    @classmethod
    def _owner_as_text(cls, value: typing.Any) -> typing.Any:
        return "" if value is None else str(value)


class ModulesSettings(BaseModel):
    basics: BasicsSettings = Field(default_factory=BasicsSettings)
    home_assistant: HomeAssistantSettings = Field(default_factory=HomeAssistantSettings)
    gmail: GmailSettings = Field(default_factory=GmailSettings)
    calendar: CalendarSettings = Field(default_factory=CalendarSettings)
    drive: DriveSettings = Field(default_factory=DriveSettings)
    contacts: ContactsSettings = Field(default_factory=ContactsSettings)
    tasks: TasksSettings = Field(default_factory=TasksSettings)
    outlook: OutlookSettings = Field(default_factory=OutlookSettings)
    outlook_calendar: OutlookCalendarSettings = Field(default_factory=OutlookCalendarSettings)
    onedrive: OnedriveSettings = Field(default_factory=OnedriveSettings)
    todo: TodoSettings = Field(default_factory=TodoSettings)
    meetings: MeetingsSettings = Field(default_factory=MeetingsSettings)
    vault: VaultSettings = Field(default_factory=VaultSettings)
    desktop: DesktopSettings = Field(default_factory=DesktopSettings)
    maps: MapsSettings = Field(default_factory=MapsSettings)
    spotify: SpotifySettings = Field(default_factory=SpotifySettings)
    mcp: McpSettings = Field(default_factory=McpSettings)
    telegram: TelegramSettings = Field(default_factory=TelegramSettings)


def _join_surrogates(value: typing.Any) -> typing.Any:
    """YAML reads an emoji written JSON-style (\\ud83c\\udf80) as two lone
    surrogates, which cannot be encoded to UTF-8, so the first save of the value
    (or request to the AI) crashes. Join the pairs back; a stray half becomes U+FFFD."""
    if isinstance(value, str):
        return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, dict):
        return {key: _join_surrogates(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_join_surrogates(item) for item in value]
    return value


class _YamlSource(YamlConfigSettingsSource):
    def _read_file(self, file_path: typing.Any) -> dict[str, typing.Any]:
        return _join_surrogates(super()._read_file(file_path))


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WONY_",
        env_nested_delimiter="__",
        extra="ignore",
        nested_model_default_partial_update=True,
    )

    # Set before instantiation to control which YAML file is loaded.
    _yaml_file: typing.ClassVar[typing.Optional[str]] = None

    assistant: AssistantSettings = Field(default_factory=AssistantSettings)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    ai: AiSettings = Field(default_factory=AiSettings)
    enabled_modules: list[str] = Field(
        default_factory=lambda: ["routines", "scheduler", "notes"]
    )
    modules: ModulesSettings = Field(default_factory=ModulesSettings)
    tray: TraySettings = Field(default_factory=TraySettings)
    models: ModelsSettings = Field(default_factory=ModelsSettings)
    kiosk: KioskSettings = Field(default_factory=KioskSettings)
    server: ServerSettings = Field(default_factory=ServerSettings)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
        if cls._yaml_file:
            sources.append(
                _YamlSource(settings_cls, yaml_file=cls._yaml_file, yaml_file_encoding="utf-8")
            )
        return tuple(sources)


def dead_keys(node: dict, model: type = None, prefix: str = "") -> typing.List[str]:
    """YAML key paths in `node` that the schema silently drops (extra='ignore').

    Used by setup.py to clean old keys out of config.yaml, and by the tests to
    keep config.example.yaml honest.
    """
    model = model or AppSettings
    dead: typing.List[str] = []
    for key, value in node.items():
        field = model.model_fields.get(key)
        if field is None:
            dead.append(f"{prefix}{key}")
            continue
        annotation = field.annotation
        if (
            isinstance(value, dict)
            and isinstance(annotation, type)
            and issubclass(annotation, BaseModel)
        ):
            dead += dead_keys(value, annotation, f"{prefix}{key}.")
    return dead


def _resolve_yaml_path(path: str) -> typing.Optional[str]:
    """Locate the config file, anchoring relative names to the repo root.

    Resolving against the process CWD instead meant `wony.py text` started from
    another directory — and the tray, which Task Scheduler starts from wherever
    it likes — silently fell through to config.example.yaml and ran on defaults.
    """
    from helpers.paths import resolve as _repo_resolve

    for candidate in [path, edition.EXAMPLE_CONFIG]:
        full = _repo_resolve(candidate)  # absolute paths pass through unchanged
        if os.path.exists(full):
            return full
    return None


class Config:
    _settings: typing.Optional[AppSettings] = None
    _loaded: bool = False

    @classmethod
    def load(cls, path: str = "config.yaml") -> None:
        AppSettings._yaml_file = _resolve_yaml_path(path)
        cls._settings = AppSettings()
        cls._loaded = True

    @classmethod
    def _ensure_loaded(cls) -> None:
        if not cls._loaded:
            cls.load()

    @classmethod
    def get(cls, dotted_key: str, default: typing.Any = None) -> typing.Any:
        cls._ensure_loaded()
        assert cls._settings is not None
        keys = dotted_key.split(".")
        node: typing.Any = cls._settings
        for key in keys:
            val = getattr(node, key, _MISSING)
            if val is _MISSING:
                if isinstance(node, dict):
                    val = node.get(key, _MISSING)
                if val is _MISSING:
                    return default
            node = val
        if isinstance(node, BaseModel):
            return node.model_dump()
        return node

    @classmethod
    def enabled_modules(cls) -> typing.Set[str]:
        cls._ensure_loaded()
        assert cls._settings is not None
        mods = cls._settings.enabled_modules
        return set(mods) if isinstance(mods, list) else set()

    @classmethod
    def is_module_enabled(cls, module_name: str) -> bool:
        if module_name in ALWAYS_ON:
            return True
        return module_name in cls.enabled_modules()

    @classmethod
    def module_settings(cls, module_name: str) -> typing.Dict:
        cls._ensure_loaded()
        assert cls._settings is not None
        mod = getattr(cls._settings.modules, module_name, None)
        if mod is None:
            return {}
        if isinstance(mod, BaseModel):
            return mod.model_dump()
        if isinstance(mod, dict):
            return mod
        return {}
