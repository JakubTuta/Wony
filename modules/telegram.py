"""Telegram: talk to Wony from a phone, and send things to it from the PC or panel.

Wony polls Telegram over outbound HTTPS, so nothing listens on this machine and
no public address is needed. Messages from the paired chat run through the same
run_turn() as voice and the web page; timers, reminders and alerts are pushed
back to that chat. Its one job, send_to_phone, puts anything else there.

It only works while Wony is running; on the panel it keeps listening while the
screen sleeps. Telegram holds messages for 24 hours, and
one older than _STALE_SECONDS gets "I was off" instead of being acted on —
"turn off the lights" from last night must not run this morning.
"""
import collections
import contextlib
import datetime
import html
import os
import re
import secrets
import threading
import time
import typing

import requests

from helpers import edition, events, net
from helpers.config import Config
from helpers.decorators import capture_response
from helpers.jobs import BackgroundJobs
from helpers.logger import logger
from helpers.memory_db import get_kv, set_kv
from helpers.notify import notify
from helpers.registry import ServiceRegistry, method_job, register_service
from helpers.requirements import Requirement

_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
_JOB = "telegram"
_API = "https://api.telegram.org"
_OFFSET_KEY = "telegram.offset"
# Which bot the offset belongs to.
_BOT_KEY = "telegram.bot"
# Telegram shows "typing..." for about five seconds per request.
_TYPING_SECONDS = 4.0
# The largest file a bot may send.
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_UPLOAD_HTTP_TIMEOUT = (3.0, 120.0)
# Said while something is running, these call it off instead of queueing.
_STOP_WORDS = {"stop", "/stop", "stop it", "stop that", "cancel", "cancel that", "abort"}
_CODE_KEY = "telegram.pairing_code"

# Telegram holds a getUpdates request open this long waiting for a message, so
# the read timeout has to outlast it.
_POLL_SECONDS = 30
_POLL_HTTP_TIMEOUT = (3.0, _POLL_SECONDS + 10.0)
_FILE_HTTP_TIMEOUT = (3.0, 30.0)

# Older than this, a message was sent while Wony was off (or paused).
_STALE_SECONDS = 600
# A backlog of stale messages gets one "I was off" reply, not one each.
_STALE_NOTICE_GAP = 60

# Telegram's limit is 4096, counted in UTF-16 units; emoji count double.
_MAX_MESSAGE_CHARS = 4000

# A long note keeps the one polling loop busy transcribing.
_MAX_VOICE_SECONDS = 120

# Wrong pairing codes tolerated before pairing is off until Wony restarts.
_MAX_PAIR_ATTEMPTS = 5

_MIN_BACKOFF = 2.0
_MAX_BACKOFF = 120.0
_CONFLICT_WAIT = 60.0

_FORWARD_PROMPT = (
    "I forwarded this message to you. Summarize it, and ask me what to do if it "
    "needs a reply or an action."
)

# A pause then resume starts a second loop while the first is still inside its
# long poll; two pollers on one token make Telegram answer 409.
_loop_lock = threading.Lock()

# Set by bootstrap: from then on a bot polls as soon as it exists. Not on by
# itself, so importing the module (tests, `doctor`) never takes real messages.
_listening = False


def listen() -> bool:
    """Start the bot, now or as soon as there is a token for one."""
    global _listening
    _listening = True
    bot = ServiceRegistry.get_service_instance("telegram")
    return bot is not None and bot.start()


def token_saved() -> None:
    """A bot token was just saved in Settings: use it without a restart."""
    if not _listening:
        return
    if ServiceRegistry.get_service_instance("telegram") is None:
        ServiceRegistry.reinitialize_module("telegram", interactive=False)
    listen()


def _send_needs_confirm(args: typing.Dict[str, typing.Any]) -> bool:
    """A file leaves this computer, if only for the user's own phone: ask when
    reading it would have asked."""
    path = str(args.get("file", "") or "").strip()
    if not path:
        return False
    from modules.desktop import _file_needs_confirm

    return _file_needs_confirm({"action": "read", "path": path})


class TelegramError(Exception):
    """A failed Bot API call. code 0 means the network, not Telegram."""

    def __init__(self, code: int, description: str) -> None:
        super().__init__(f"Telegram error {code}: {description}")
        self.code = code


class _Request(typing.NamedTuple):
    text: str
    # Someone else's words the user forwarded; fenced by run_turn.
    quoted: str = ""
    # What a voice note was heard as, echoed back so a misheard word shows.
    heard: str = ""
    # Photos and documents that came with it (helpers/attachments.py).
    files: typing.Tuple[typing.Any, ...] = ()


def _owner() -> str:
    return str(Config.get("modules.telegram.owner", "") or "").strip()


_CODE_BLOCK = re.compile(r"```[^\n]*\n?(.*?)```", re.S)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_ITALIC = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")
_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.M)
_BULLET = re.compile(r"^(\s*)[-*]\s+", re.M)


def _html(text: str) -> str:
    """The model writes Markdown; Telegram shows HTML. Everything is escaped
    first, so what the text says can never become a tag, and only the few
    Markdown forms people actually see are turned into one."""
    held: typing.List[str] = []

    def keep(markup: str) -> str:
        held.append(markup)
        return f"\x00{len(held) - 1}\x00"

    # Code is set aside first: what is inside it is not Markdown.
    text = _CODE_BLOCK.sub(lambda m: keep(f"<pre>{html.escape(m.group(1).strip())}</pre>"), text)
    text = _INLINE_CODE.sub(lambda m: keep(f"<code>{html.escape(m.group(1))}</code>"), text)
    text = _LINK.sub(
        lambda m: keep(f'<a href="{html.escape(m.group(2), quote=True)}">{html.escape(m.group(1))}</a>'), text
    )
    text = html.escape(text, quote=False)
    text = _HEADING.sub(r"<b>\1</b>", text)
    text = _BOLD.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
    text = _ITALIC.sub(r"<i>\1</i>", text)
    text = _BULLET.sub(r"\1• ", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], text)


def _chunks(text: str, limit: int = _MAX_MESSAGE_CHARS) -> typing.List[str]:
    """Split on paragraph, line or word boundaries so no piece passes `limit`."""
    pieces: typing.List[str] = []
    rest = text.strip()
    while len(rest) > limit:
        cut = -1
        for separator in ("\n\n", "\n", " "):
            # Searching from 1: a cut at 0 would make no progress.
            cut = rest.rfind(separator, 1, limit)
            if cut > 0:
                break
        if cut <= 0:
            cut = limit
        pieces.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        pieces.append(rest)
    return pieces


def _forward(payload: typing.Dict[str, typing.Any]) -> None:
    """events listener: copy a notification to the phone.

    Runs on whichever thread raised it, so the send gets its own thread.
    """
    if payload.get("type") not in ("notification", "digest") or payload.get("source") == "telegram":
        return
    if payload.get("held"):
        return  # told after Do not disturb: the summary covers it
    bot = ServiceRegistry.get_service_instance("telegram")
    text = str(payload.get("text") or "")
    if bot is None or not text:
        return
    args = (text, True) if payload.get("silent") else (text,)
    threading.Thread(target=bot.push, args=args, daemon=True, name="telegram-push").start()


@register_service(
    module_name="telegram",
    requires=Requirement(
        env_vars=[_TOKEN_ENV],
        setup_hint=edition.pick(
            "In Telegram, message @BotFather, send /newbot, and paste the token it gives you.",
            "In Telegram, message @BotFather and send /newbot, then add the token "
            "it gives you with './wony.sh setup configure'.",
        ),
    ),
)
class Telegram:
    def __init__(self) -> None:
        self._seen_token = os.environ[_TOKEN_ENV]
        self._username = ""
        # Messages waiting their turn, and the thread working through them: the
        # poll loop stays free to hear "stop".
        self._queue: typing.Deque[typing.Dict[str, typing.Any]] = collections.deque()
        self._queue_lock = threading.Lock()
        self._working = False
        self._halted = threading.Event()
        self._code: typing.Optional[str] = None
        self._wrong_codes = 0
        self._warned: typing.Set[str] = set()
        self._last_stale_notice = 0.0
        # A re-init must not leave the old listener forwarding everything twice.
        events.unsubscribe(_forward)
        events.subscribe(_forward)
        if _listening:
            self.start()

    @property
    def _token(self) -> str:
        return os.environ.get(_TOKEN_ENV, "")

    def start(self) -> bool:
        """Begin polling (see listen). Not while the assistant is paused:
        resuming brings the loop back by itself."""
        if BackgroundJobs.is_suspended(_JOB):
            return False
        return BackgroundJobs.start(
            _JOB, self._run, pass_stop_event=True,
            # On the panel the phone is how you reach Wony while the screen sleeps.
            suspendable=edition.is_pc(),
        )

    # --------------------------------------------------------- sending

    @capture_response
    @method_job(confirms=_send_needs_confirm)
    @edition.on_panel(
        without=("file",),
        reword=(("an address, a link, a file.", "an address, a link."),),
    )
    def send_to_phone(self, text: str = "", file: str = "") -> str:
        """
        [PHONE MESSAGE JOB] Sends something to the user's own phone, in their Telegram
        chat with Wony: "send this to my phone", "send the shopping list to Telegram",
        meeting details, an address, a link, a file. It goes to the user only. If you
        do not have the content yet, look it up first, then pass all of it in `text`
        — the content itself, not a description of it.

        Args:
            text (str): What to send, in full. Leave empty to send your previous
                message exactly as the user saw it ("send this to my phone").
            file (str): A file on this computer to send, by path or file name.

        Returns:
            str: Confirmation, or why it could not be sent.
        """
        owner = _owner()
        if not owner:
            return "Telegram isn't connected to your phone yet. Pair it under Settings → Telegram."
        text, file = (text or "").strip(), (file or "").strip()
        if not text and not file:
            from helpers.conversation import Conversation

            text = Conversation.last_said(skipping="send_to_phone")
            if not text:
                return "There's nothing to send yet. Tell me what to send."
        try:
            if file:
                return self._send_file(owner, file, text)
            self._send(owner, text)
        except TelegramError as exc:
            logger.log_error(str(exc), "telegram.send_to_phone")
            return "Error: I couldn't reach Telegram. Check the connection and try again."
        return "Sent to your phone."

    def _send_file(self, chat_id: str, file: str, caption: str) -> str:
        from modules.desktop import _is_wony_secret, _resolve_file

        path, matches = _resolve_file(file)
        if path is None:
            if matches:
                return "Which one?\n" + "\n".join(f"  {m}" for m in matches[:20])
            return f"Error: No file called '{file}'."
        if _is_wony_secret(path):
            return "Error: I don't send Wony's own config, credentials or logs."
        if not os.path.isfile(path):
            return f"Error: '{file}' is not a file."
        if os.path.getsize(path) > _MAX_UPLOAD_BYTES:
            return f"Error: That file is too big for Telegram ({_MAX_UPLOAD_BYTES // (1024 * 1024)} MB at most)."
        with open(path, "rb") as handle:
            try:
                response = net.post(
                    f"{_API}/bot{self._token}/sendDocument",
                    data={"chat_id": chat_id},
                    files={"document": (os.path.basename(path), handle)},
                    timeout=_UPLOAD_HTTP_TIMEOUT,
                )
                ok = bool(response.json().get("ok"))
            except (requests.RequestException, ValueError):
                raise TelegramError(0, "network error") from None
        if not ok:
            raise TelegramError(response.status_code, "the file was refused")
        if caption:
            self._send(chat_id, caption)
        return f"Sent {os.path.basename(path)} to your phone."

    # ------------------------------------------------------------ Bot API

    def _call(
        self,
        method: str,
        http_timeout: typing.Optional[typing.Tuple[float, float]] = None,
        **params: typing.Any,
    ) -> typing.Any:
        # The token is in the URL, and requests puts the URL in its error
        # messages — so no exception from here is allowed to carry one.
        kwargs = {"timeout": http_timeout} if http_timeout else {}
        try:
            response = net.post(f"{_API}/bot{self._token}/{method}", json=params, **kwargs)
        except requests.RequestException:
            raise TelegramError(0, "network error") from None
        try:
            body = response.json()
        except ValueError:
            raise TelegramError(response.status_code, "unreadable reply") from None
        if not body.get("ok"):
            raise TelegramError(
                int(body.get("error_code") or response.status_code),
                str(body.get("description") or ""),
            )
        return body.get("result")

    def _download(self, file_path: str) -> bytes:
        try:
            response = net.get(f"{_API}/file/bot{self._token}/{file_path}", timeout=_FILE_HTTP_TIMEOUT)
        except requests.RequestException:
            raise TelegramError(0, "network error") from None
        if response.status_code != 200:
            raise TelegramError(response.status_code, "could not download the file")
        return response.content

    def _send(self, chat_id: str, text: str, silent: bool = False) -> None:
        quietly = {"disable_notification": True} if silent else {}
        for piece in _chunks(text):
            try:
                self._call(
                    "sendMessage",
                    chat_id=chat_id,
                    text=_html(piece),
                    parse_mode="HTML",
                    link_preview_options={"is_disabled": True},
                    **quietly,
                )
            except TelegramError as exc:
                # A piece cut mid-formatting is not valid HTML: send it as it is.
                if exc.code != 400:
                    raise
                self._call(
                    "sendMessage",
                    chat_id=chat_id,
                    text=piece,
                    link_preview_options={"is_disabled": True},
                    **quietly,
                )

    def push(self, text: str, silent: bool = False) -> None:
        """Send a proactive message to the paired chat. Never raises."""
        owner = _owner()
        # Not running means paused (or the token was refused): stay quiet.
        if not owner or not BackgroundJobs.is_running(_JOB):
            return
        if not Config.get("modules.telegram.forward_notifications", True):
            return
        try:
            self._send(owner, text, silent)
        except TelegramError as exc:
            logger.log_error(str(exc), "telegram.push")

    # --------------------------------------------------------------- loop

    def _run(self, stop: threading.Event) -> None:
        while not _loop_lock.acquire(timeout=1.0):
            if stop.is_set():
                return
        try:
            delay = _MIN_BACKOFF
            while not stop.is_set():
                try:
                    self._poll_once(stop)
                except TelegramError as exc:
                    if exc.code == 401:
                        self._warn_once(
                            "token",
                            edition.pick(
                                "Telegram refused the bot token. Paste it again in Settings, then restart Wony.",
                                "Telegram refused the bot token. Add it again with "
                                "'./wony.sh setup configure', then restart Wony.",
                            ),
                        )
                        return
                    if exc.code == 409:
                        self._warn_once(
                            "conflict",
                            "Another program is already collecting this bot's messages, "
                            "maybe Wony on another computer. " + edition.pick(
                                "Only one can at a time.", "Give each Wony its own bot."
                            ),
                        )
                        stop.wait(_CONFLICT_WAIT)
                        continue
                    logger.log_error(str(exc), "telegram.poll")
                except Exception as exc:
                    logger.log_error(str(exc), "telegram.poll")
                else:
                    delay = _MIN_BACKOFF
                    continue
                stop.wait(delay)
                delay = min(delay * 2, _MAX_BACKOFF)
        finally:
            _loop_lock.release()

    def _poll_once(self, stop: threading.Event) -> None:
        # A token replaced in Settings is another bot with another name.
        if self._token != self._seen_token:
            self._seen_token, self._username, self._warned = self._token, "", set()
        # Resolved here, not at startup: no network at boot must not end this.
        if not self._username:
            self._username = str(self._call("getMe")["username"])
            # A new bot numbers its updates afresh; the old offset would skip them.
            bot_id = self._token.split(":", 1)[0]
            if get_kv(_BOT_KEY, bot_id) != bot_id:
                set_kv(_OFFSET_KEY, "0")
            set_kv(_BOT_KEY, bot_id)
        self._offer_pairing()

        params: typing.Dict[str, typing.Any] = {
            "timeout": _POLL_SECONDS,
            "allowed_updates": ["message"],
        }
        offset = int(get_kv(_OFFSET_KEY, "0") or 0)
        if offset:
            params["offset"] = offset
        updates = self._call("getUpdates", http_timeout=_POLL_HTTP_TIMEOUT, **params)
        # Paused mid-poll: leave them unconfirmed so the next run sees them.
        if stop.is_set():
            return

        for update in updates:
            self._dispatch(update)
            # Advanced as soon as it is taken on, or one bad message is
            # redelivered forever.
            set_kv(_OFFSET_KEY, str(int(update["update_id"]) + 1))

    # ----------------------------------------------------------- queue

    def _dispatch(self, update: typing.Dict[str, typing.Any]) -> None:
        if self._is_stop(update) and self._stop_work():
            return
        with self._queue_lock:
            self._queue.append(update)
            if self._working:
                return
            self._working = True
        threading.Thread(target=self._work, daemon=True, name="telegram-work").start()

    def _work(self) -> None:
        while True:
            with self._queue_lock:
                if not self._queue:
                    self._working = False
                    return
                update = self._queue.popleft()
                self._halted.clear()
            try:
                self._handle(update)
            except Exception as exc:
                logger.log_error(str(exc), "telegram.handle")

    @staticmethod
    def _is_stop(update: typing.Dict[str, typing.Any]) -> bool:
        message = update.get("message") or {}
        said = str(message.get("text") or "").strip().lower().rstrip(".!")
        return said in _STOP_WORDS and str((message.get("chat") or {}).get("id", "")) == _owner()

    def _stop_work(self) -> bool:
        """Call off what is running and what is queued. False when idle, so a
        "cancel" answering a question reaches the assistant as usual."""
        with self._queue_lock:
            if not self._working:
                return False
            self._queue.clear()
            self._halted.set()
        events.request_cancel()
        return True

    @contextlib.contextmanager
    def _typing(self, chat_id: str) -> typing.Iterator[None]:
        """Show "typing..." on the phone for as long as the block runs."""
        done = threading.Event()

        def keep_showing() -> None:
            while True:
                try:
                    self._call("sendChatAction", chat_id=chat_id, action="typing")
                except TelegramError:
                    pass  # cosmetic
                if done.wait(_TYPING_SECONDS):
                    return

        thread = threading.Thread(target=keep_showing, daemon=True, name="telegram-typing")
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join(timeout=_TYPING_SECONDS)

    def _warn_once(self, key: str, text: str) -> None:
        if key in self._warned:
            return
        self._warned.add(key)
        notify(text, kind="error", source="telegram")

    # ------------------------------------------------------------ pairing

    def _offer_pairing(self) -> None:
        if _owner() or self._code is not None or self._wrong_codes >= _MAX_PAIR_ATTEMPTS:
            return
        # Kept until someone pairs: the announcement is one spoken sentence and
        # one bell entry, and a restart must not turn the one you saw into a lie.
        self._code = get_kv(_CODE_KEY, "")
        if not self._code:
            self._code = f"{secrets.randbelow(10**6):06d}"
            set_kv(_CODE_KEY, self._code)
        notify(
            f"To connect Telegram, send /start {self._code} to @{self._username}.",
            kind="info",
            source="telegram",
            # Whoever has the code controls Wony; the model must never hold it.
            private=True,
        )

    def _retire_code(self) -> None:
        self._code = None
        set_kv(_CODE_KEY, "")

    def setting_note(self, key: str) -> str:
        """Live text for the Settings page under 'Paired chat': the code to send.
        Shown on the page only. It lets whoever has it control Wony, so the
        assistant is never told it (see settings._live_note)."""
        if key != "modules.telegram.owner" or _owner():
            return ""
        if self._code is not None:
            return f"Waiting for you: send /start {self._code} to @{self._username} in Telegram."
        if self._wrong_codes >= _MAX_PAIR_ATTEMPTS:
            return "Pairing is off after too many wrong codes. Restart Wony for a new one."
        return ""

    def _try_pair(self, chat_id: str, text: str) -> None:
        # Strangers get no reply at all, right or wrong.
        parts = text.split()
        if self._code is None or len(parts) != 2 or parts[0] != "/start":
            return
        if not secrets.compare_digest(parts[1].encode(), self._code.encode()):
            self._wrong_codes += 1
            if self._wrong_codes >= _MAX_PAIR_ATTEMPTS:
                # Retired, not just paused: five guesses must not be five
                # steps through a code that stays the same after a restart.
                self._retire_code()
                notify(
                    "Someone sent the wrong Telegram pairing code several times. "
                    "Pairing is off until Wony restarts.",
                    kind="alert",
                    source="telegram",
                )
            return

        from helpers import settings

        try:
            settings.apply({"modules.telegram.owner": chat_id})
        except Exception as exc:
            logger.log_error(str(exc), "telegram.pair")
            self._send(chat_id, edition.pick(
                "I couldn't save that. Check Wony's Settings page and try again.",
                "I couldn't save that. Check Settings on Wony's screen and try again.",
            ))
            return
        self._retire_code()
        name =str(Config.get("assistant.name", "Wony") or "Wony")
        ask = edition.pick("ask me anything you'd ask at the computer", "ask me anything, wherever you are")
        self._send(chat_id, f"Connected. This is {name}: {ask}.")

    # ----------------------------------------------------------- messages

    def _handle(self, update: typing.Dict[str, typing.Any]) -> None:
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            return
        chat_id = str(chat.get("id", ""))
        owner = _owner()
        if not owner:
            self._try_pair(chat_id, message.get("text") or "")
        elif chat_id == owner:
            self._answer(chat_id, message)

    def _answer(self, chat_id: str, message: typing.Dict[str, typing.Any]) -> None:
        from helpers.conversation import Conversation, sanitize_calls
        from helpers.turn import run_turn
        from helpers.untrusted import truncate, wrap

        sent_at = float(message.get("date") or 0)
        if time.time() - sent_at > _STALE_SECONDS:
            self._tell_stale(chat_id, sent_at)
            return

        with self._typing(chat_id):
            request = self._read(chat_id, message)
            if request is None:
                return
            if self._halted.is_set():
                self._send(chat_id, "Stopped.")
                return
            result = run_turn(
                request.text, at_machine=False, quoted=request.quoted, think=True, attachments=request.files
            )
        reply = result.text.strip() or "Done."
        if request.heard:
            reply = f"Heard: \"{request.heard}\"\n\n{reply}"
        self._send(chat_id, reply)
        if result.error:
            return

        # The web page shows the exchange too. A forwarded message stays
        # fenced in the history the next turn reads.
        from helpers import attachments

        recorded = request.text + attachments.tag([f.name for f in request.files])
        if request.quoted:
            recorded += "\n" + wrap(truncate(request.quoted, 500), "forwarded message")
        Conversation.record_turn(recorded, result.text, calls=sanitize_calls(result.calls))

    def _tell_stale(self, chat_id: str, sent_at: float) -> None:
        now = time.time()
        if now - self._last_stale_notice < _STALE_NOTICE_GAP:
            return
        self._last_stale_notice = now
        when = datetime.datetime.fromtimestamp(sent_at).strftime("%a %H:%M")
        self._send(
            chat_id,
            f"You sent this on {when}, while I was off, so I haven't done it. "
            "Send it again if you still want it.",
        )

    def _read(self, chat_id: str, message: typing.Dict[str, typing.Any]) -> typing.Optional[_Request]:
        """The request in a message, or None once it has been answered here."""
        # The panel has no speech recognition.
        voice = message.get("voice") if edition.is_pc() else None
        heard = ""
        if voice:
            heard = self._transcribe(chat_id, voice) or ""
            text = heard
            if not text:
                return None
        else:
            files = self._files(chat_id, message)
            if files is None:
                return None
            text = (message.get("text") or message.get("caption") or "").strip()
            if not text and not files:
                self._send(chat_id, edition.pick(
                    "I can read text, voice notes, photos and documents.",
                    "I can read text, photos and documents.",
                ))
                return None
            if files:
                return _Request(text, files=files)
        if text == "/start":
            self._send(chat_id, edition.pick("I'm here. Ask me anything you'd ask at the computer.", "I'm here. Ask me anything."))
            return None
        if message.get("forward_origin"):
            return _Request(_FORWARD_PROMPT, quoted=text)
        return _Request(text, heard=heard)

    def _files(self, chat_id: str, message: typing.Dict[str, typing.Any]) -> typing.Optional[typing.Tuple[typing.Any, ...]]:
        """The photo or document sent with a message, downloaded: () when there is
        none, None once the sender has been told why it cannot be used."""
        from helpers import attachments

        photo = (message.get("photo") or [None])[-1]  # the largest size is the last
        document = message.get("document")
        if photo is not None:
            wanted = {"file_id": photo["file_id"], "name": "photo.jpg", "mime": "image/jpeg", "size": photo.get("file_size", 0)}
        elif document is not None:
            wanted = {
                "file_id": document["file_id"], "name": document.get("file_name") or "document",
                "mime": document.get("mime_type") or "", "size": document.get("file_size", 0),
            }
        else:
            return ()
        if wanted["size"] > attachments.MAX_BYTES:
            self._send(chat_id, f"That file is too big for me ({attachments.MAX_BYTES // (1024 * 1024)} MB at most).")
            return None
        try:
            info = self._call("getFile", file_id=wanted["file_id"])
            data = self._download(info["file_path"])
        except Exception as exc:
            logger.log_error(str(exc), "telegram.file")
            self._send(chat_id, "I couldn't download that file.")
            return None
        return (attachments.Attached(wanted["name"], wanted["mime"], data),)

    def _transcribe(self, chat_id: str, voice: typing.Dict[str, typing.Any]) -> typing.Optional[str]:
        if (voice.get("duration") or 0) > _MAX_VOICE_SECONDS:
            self._send(chat_id, f"That voice note is too long. Keep it under {_MAX_VOICE_SECONDS // 60} minutes.")
            return None
        try:
            from helpers.recognizer import transcribe_audio_bytes

            info = self._call("getFile", file_id=voice["file_id"])
            text, warning = transcribe_audio_bytes(self._download(info["file_path"]), suffix=".ogg")
        except ImportError:
            self._send(
                chat_id,
                "Voice isn't installed on this computer, so I can only read text. "
                "Run install.bat again and tick Voice.",
            )
            return None
        except Exception as exc:
            logger.log_error(str(exc), "telegram.voice")
            self._send(chat_id, "I couldn't listen to that voice note.")
            return None
        if not text:
            self._send(chat_id, f"{warning} Try again." if warning else "I couldn't make out that voice note.")
            return None
        return text
