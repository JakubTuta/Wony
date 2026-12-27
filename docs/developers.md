# Wony for developers

The [README](../README.md) is for someone who wants the assistant to work. This
file is for someone changing it. Engineering rules live in
[CLAUDE.md](../CLAUDE.md); read that first.

## Layout

| Path                   | What lives there                                                      |
| ---------------------- | --------------------------------------------------------------------- |
| `wony.py`              | Entry point: `tray`, `text`, `voice`, `web`, `doctor`, `autostart`    |
| `tray_app.py`          | Tray icon host; owns restart                                          |
| `setup.py`             | Installer and `configure`. Stdlib only until it has installed packages |
| `helpers/`             | Shared machinery: agent loop, registry, confirm gate, config, web API |
| `modules/`             | One file per switchable feature; each registers jobs                  |
| `web/`                 | React + Vite chat UI, built to `web/dist` (not in the repo)           |
| `requirements/`        | One requirements file per feature                                     |
| `tests/`               | `python -m pytest -q` from the venv                                   |
| `training/`            | Custom wake-word training (WSL script and Colab notebook)             |

## Running it

```powershell
python wony.py            # tray + web page (what Wony.bat does)
python wony.py text       # plain text conversation in the terminal
python wony.py voice      # voice only, no tray
python wony.py web        # web page only (no restart button)
python wony.py doctor     # check the setup and exit
python wony.py autostart install    # undo with: autostart uninstall
python setup.py configure           # add a key or sign in again, no install
python setup.py update              # after a pull: packages, web page, config
```

Updates (`helpers/updates.py`): the tray's **Update now** runs `git pull
--ff-only` on a checkout without local edits, or overlays GitHub's archive of
`main` on a ZIP copy (`.wony_files` lists what came with it, so deleted files
go too), then `setup.py update`, then restarts.

`wony.py` and `setup.py configure` relaunch themselves under the interpreter
recorded in `.wony_setup`, so these work from the system Python too.

Only one Wony runs per checkout. `tray`, `web`, `voice` and `text` claim
`helpers/instance.py` (an OS file lock on `.wony_lock`, released by the OS if
Wony dies) before they start anything, and a second copy says so and exits. A
new entry point that starts the assistant must claim it too.

What it costs while idle (CPU, memory, threads, network over ten minutes), to
compare before and after a change that runs in the background:

```powershell
python scripts/measure_idle.py --label "wake word on"
```

Build or hot-reload the UI:

```powershell
cd web
npm install
npm run build     # or: npm run dev   (proxies /api to the running backend)
npm run lint
```

The dev server rewrites the `Origin` of proxied requests (`web/vite.config.ts`)
because the API only accepts same-origin requests.

Users never build it: `.github/workflows/web-ui.yml` publishes every change to
`web/` as `wony-web-<tree hash of web/>.zip` (and `wony-web-latest.zip`) on the
`web-ui` release, and setup downloads the one matching the checkout. Setup only
builds with npm when `web/` has local edits or no build is published.

## The API

The same routes, with the same bodies, are served by the PC build and the wall
panel (`raspberry-pi` branch), and `tests/test_api_contract.py` and
`tests/test_local_only.py` are the same files on both. A change to one of these
is a change to both branches.

| Route                                  | What it is                                                             |
| -------------------------------------- | ---------------------------------------------------------------------- |
| `GET /api/config`                      | Name, plus the settings the UI itself needs (platform-specific keys)   |
| `GET /api/health`                      | Module status and diagnostics (platform-specific extras)               |
| `GET /api/jobs`                        | Every job: `confirms` (is it gated) and `confirm_words` (which `action` values ask; null = every call) |
| `POST /api/invoke`                     | Run a job from a button; skips the confirm gate, the UI already asked  |
| `POST /api/chat`, `GET /api/chat/history`, `POST /api/chat/clear`, `WS /api/ws` | A sentence in, a turn out; the socket streams it |
| `GET /api/panels`, `GET /api/panel/{key}` | Structured data for a screen, read-only                             |
| `POST /api/devices/control`            | One Home Assistant device by exact id                                  |
| `POST /api/music/device`               | Pick the Spotify device by name; not a job, so the model never sees it |
| `GET /api/notifications`, `POST /api/notifications/{id}/ack`, `POST /api/notifications/ack-all` | The bell |
| `GET/POST /api/settings`, `POST /api/data/wipe` | Settings the UI may show and write; wiping the data           |

Everything else belongs to one branch: `/api/restart`, `/api/capabilities`, `/api/pins`, `/api/ack`, `/api/stt` and
`/api/devices/map*` (the Smart home map: `helpers/home_map.py` checks every upload and placement, and stores the one
picture in the `home_map` table of `wony.db`, so Wipe removes it). Requests are
checked by `helpers/local_only.py` (Host, Origin and Sec-Fetch-Site), which both
branches call with their own list of served host names (`_allowed_hosts` in
`helpers/web_app.py`).

## Settings and config

`config.yaml` is for the end user: only values a normal person could read and
choose. Tuning thresholds are module-level constants next to their code. Anything
a user may change is a `Field` in `helpers/settings.py`, which is what the
Settings page renders; secrets (`kind="secret"`) are written to `.env`.

`helpers/config_writer.py` edits the file line by line to keep its comments. It
writes text as a double-quoted JSON string without `ensure_ascii`: with it, an
emoji becomes a surrogate pair that YAML reads back as two broken characters,
and the Settings page (or the next AI request) fails to encode it. For files
already written that way, or typed that way by hand, `Config` joins the pairs
when it reads (`_join_surrogates` in `helpers/config.py`).

`setup.py` asks about the same settings through `ask_setting(key)`, which takes
the label, help text, limits and validation from the `Field` and writes with
`settings.apply`, so setup and the page cannot describe a setting differently.
A new `Field` therefore also needs an `ask_setting` call in the matching setup
step; `tests/test_setup_questions.py` fails until it has one. Only
Telegram's `owner` is not asked, because pairing fills it in. Keys, sign-ins and
the safety gates keep their own prompts in `setup.py` (they check the key or open
a browser), and a new option in `config.example.yaml` needs a `Field` too
(`tests/test_settings.py` checks it).

`helpers/settings.MODULES` is the one list of features: key, label, description
and an example phrase. `capabilities()` splits it into what works now and what is
switched off. The system prompt, the chat chips and the welcome card all read
it, so they cannot disagree.

### What Wony says about itself

`system_status(scope="about", query=...)` (`helpers/guide.py`) answers "what is my
speaking speed", "how do I set up Gmail" and "how do I install this" from live
sources, never from text kept in code: settings from `settings.explain` (current
value, limits, Settings section, restart), a feature's state from the registry,
and the steps from `README.md`, cut into paragraphs and table rows. Both are
ranked by `helpers/lookup.py`, where a rare word outweighs a common one and a
word in a label or heading outweighs one in the text. A new `Field` is explained
with no further work, and an instruction belongs in the README — not in the
prompt or a message.

- Secrets (`kind="secret"`) and `private=True` fields are reported only as set or
  not set. `tests/test_self_help.py` fails if any secret value reaches the output.
- A message that sends the user to a setting uses `settings.where(key)`, never a
  key name or "edit config.yaml".
- It is read-only on purpose. The web API has no password and runs any
  registered job, so a job that wrote settings would let a page flip a switch
  that ships off.

### Switches that ship off

| Switch                              | Key                                  |
| ----------------------------------- | ------------------------------------ |
| Change my mailbox                   | `modules.gmail.allow_write`          |
| Change my calendar / send invites   | `modules.calendar.allow_write`       |
| Change my Drive files               | `modules.drive.allow_write`          |
| Change my contacts                  | `modules.contacts.allow_write`       |
| Change my tasks                     | `modules.tasks.allow_write`          |
| Change my Outlook mailbox           | `modules.outlook.allow_write`        |
| Change my Outlook calendar / invite | `modules.outlook_calendar.allow_write` |
| Change my OneDrive files            | `modules.onedrive.allow_write`       |
| Change my To Do tasks               | `modules.todo.allow_write`           |
| Add to my notes                     | `modules.vault.allow_write`          |
| Unlock doors and open the garage    | `modules.home_assistant.allow_locks` |
| Type and click for me               | `modules.desktop.allow_actions`      |
| Install MCP tool servers            | `modules.mcp.allow_install`          |
| Speak up on its own                 | `assistant.proactive.enabled`        |
| Learn about me on its own           | `assistant.memory.learn_from_my_data`|
| Tell it what I'm looking at         | `modules.desktop.share_window_title` |

## Providers: Google and Microsoft

Gmail/Outlook, Google Calendar/Outlook Calendar, Google Tasks/To Do and Drive/OneDrive
are each **one body of logic with two backends**, not two copies. A module's
jobs are thin wrappers (their own names and wording, which the model sees) that
call a provider-neutral core:

| Kind     | Core (all the logic)        | Google backend               | Microsoft backend                 | Modules            |
| -------- | --------------------------- | ---------------------------- | --------------------------------- | ------------------ |
| Mail     | `helpers/mail_core.py`      | `helpers/mail_google.py`     | `helpers/mail_microsoft.py`       | `gmail`, `outlook` |
| Calendar | `helpers/calendar_core.py`  | `helpers/calendar_google.py` | `helpers/calendar_microsoft.py`   | `calendar`, `outlook_calendar` |
| Tasks    | `helpers/tasks_core.py`     | `helpers/tasks_google.py`    | `helpers/tasks_microsoft.py`      | `tasks`, `todo`    |
| Files    | `helpers/files_core.py`     | `helpers/files_google.py`    | `helpers/files_microsoft.py`      | `drive`, `onedrive` |

Every core extends `ProviderCore` (`helpers/provider_core.py`), which holds the
backend, the `allow_write` switch, which accounts a call covers and `running_cores()`.
A core owns searching, rendering and fencing what other people wrote, picking
exactly one item to change, the write gate and its preview, and undo. A backend
takes a neutral query (`MailQuery`, a time window) or a neutral change
(`Outgoing`, `NewEvent`, `EventChange`) and returns neutral objects (`Msg`,
`Event`, `Task`, `FileInfo`); it never decides policy. Each core module lists its
`MODULES`, and `services()` returns the cores of the enabled ones — anything that
means "the user's mail" (the `new_email` trigger, the inbox panel, people
lookups, writing-style learning) loops over `services()` instead of naming Gmail.

**Adding a provider** means a backend with those methods, a module with wrappers,
a `MODULES` entry, and a `modules.<name>.allow_write` switch
(`tests/test_write_gates.py` fails until every provider module has one).
`helpers/toolset.py` sends the modules of one kind together on its own. **Never
copy logic into the second module.** The Gmail query strings are pinned by `tests/test_gmail_query.py`;
change that file's expectations only on purpose.

**Accounts** (`helpers/accounts.py`) holds both providers in one list: each record
has a `provider`, each provider has its own default, and a name is unique across
both. `Accounts.resolve(name, provider)` refuses a name from the other provider
rather than quietly using the default (a reply would leave from the wrong
mailbox). `helpers/google_auth.py` and `helpers/microsoft_auth.py` are the two
sign-in modules (`sign_in`, `sign_out`, `status`, `unavailable`, `forget`);
`accounts.auth_for(name)` picks the right one, which is how the single
`manage_accounts` job, the Settings page and the tray treat both alike.

**Microsoft Graph** (`helpers/graph.py`) pitfalls, each of which fails silently:

- Every call sends `Prefer: IdType="ImmutableId"`, or message ids change when mail
  moves and watermarks and draft ids break.
- `$search` cannot be combined with `$filter` or `$orderby`, and a sorted `$filter`
  must start with `receivedDateTime`; a category (lambda) filter cannot be sorted
  at all. `GraphMail` picks one shape per request and checks the rest in Python.
- Times come back in UTC with no offset. Read as local they are wrong by the UTC
  offset with no error; `calendar_microsoft` marks them UTC and converts.
- `getSchedule` does not work for personal accounts, so free time is computed from
  events for both providers (`calendar_core.free_time`).
- `$batch` takes 20 requests; a throttled call (429/503) is retried once after
  `Retry-After`; an expired token (401) is refreshed once.
- Microsoft has no revoke call for a desktop app: once a write scope is granted,
  the `allow_write` code gate is the only control. Never describe an account as
  read-only from its scopes. `MICROSOFT_CLIENT_ID` in `.env` overrides the shipped
  app registration (for an organisation that blocks unverified apps).

The app registration (Microsoft Entra, "any organization + personal accounts",
public client, redirect `http://localhost`) is made once by whoever ships Wony; its
ID goes in `helpers/microsoft_auth._WONY_CLIENT_ID`.

## Safety model

Four layers, in order of how much they are trusted:

1. **Untrusted fence.** Text someone else wrote (mail, pages, invites, shared
   files, MCP results, screen and clipboard reads) is wrapped by
   `helpers/untrusted.wrap` and the system prompt tells the model it is data.
   `wrap` also marks the turn as having read untrusted text.
2. **Confirm gate** (`helpers/confirm.py`). A job registered with `confirms=`
   does not run on the first call; the call is armed, the model asks the user,
   and the same call in a *later* turn runs (blank and default arguments are
   ignored when comparing, `confirm.normalize`). `confirms` is `True`, a set of
   `action` values, or a callable of the arguments. Unattended turns (triggers,
   scheduled routines) can neither arm nor spend a confirmation. The chat's
   Confirm button runs the call through `/api/invoke`, which spends the armed
   confirmation and tells the history it ran. `confirm.after_untrusted` is the
   predicate for "ask only once this turn read untrusted text" — fenced text
   replayed from earlier turns counts.
3. **Argument validation.** `helpers/tools.validate_args` rejects any `Literal`
   argument outside its enum before the gate and before the job, so jobs can
   trust their `action` values. This is also what makes a set of gate words
   complete: a job whose `action` is a plain `str` can be called with a synonym
   the gate does not list ("reboot"), so every job with a set-valued `confirms`
   types `action` as a `Literal` (`tests/test_tool_schemas.py` checks it).
   `add_reminder` validates the action it schedules.
4. **Switches.** The `allow_*` settings above.

Confirm what is hard to take back; make the rest undoable. A job whose change is
cheap to reverse (a light, a list item, a playlist track, a timer, a fact)
calls `helpers/undo.push(what, revert)` instead of declaring `confirms`, and
"undo" reverses the latest one within 15 minutes. Only a user's request pushes.

A bare "yes", "no" or "undo" never reaches the model (`turn._answer_without_model`):
"yes" runs exactly what the previous turn armed (`confirm.take_previous_turn`),
"no" drops it.

## The agent turn

- **Tools sent** (`helpers/toolset.py`): above 25 jobs, a turn gets the
  always-needed features, the three the request is most about (by embedding once
  the model is loaded, by words before), and whatever the last two turns used.
  When that misses, the model calls `use_feature`, and a job it names that was
  not sent still runs; both, like a routine's steps, widen the set mid-turn
  (`run_agent(more_jobs=...)`). A new feature needs its everyday words in
  `toolset._WORDS` and a few phrases in `tests/tool_choice_cases.json`;
  `scripts/eval_tools.py` asks the real model about those (it costs money).
- **Claude's cache** (`helpers/model.py`): four breakpoints, after the tools
  every turn gets, after the last tool, after the stable system text and on the
  last message. The always-sent tools come first, in a fixed order.
- **Calls in one step run together** (`agent._run_planned`): the checks (argument
  validation, confirm gate) run first, in order, on the turn's thread; then one
  lane per feature, lanes on worker threads. Calls to the same feature keep
  their order; `desktop` and `screen` share a lane; a sub-agent's calls never
  overlap. Workers carry the turn's state (`turn_context.capture/carried`) and
  hand back what they marked (`absorb`), so an email read on a worker still
  gates the rest of the turn. A job that keeps per-call state must keep it per
  thread (see `decorators._answering`).
- **Phone numbers never go to the model** (`helpers/private_numbers.py`):
  `run_turn` masks numbers in what the user said as `[number N]`; `agent._plan`
  puts the digits back into job arguments, and tool results are re-masked
  (`conceal`) on the way back. History, recall and the summary go out with
  `[a number]` (`hide`). Contacts jobs pass names and kinds of number
  (`contacts.phone_labels`); digits the user asked to see go out through
  `notify(source="contacts", private=True)`. A new path that sends the user's past words to
  the model must `hide` them. Calls only fill the number into Phone Link
  (`tel:`); nothing reads the screen or presses Call.
- **Email and calendar can stay off the model** (`helpers/private_data.py`,
  switch `ai.hide_mail_and_calendar`): a Gmail or Calendar job's result goes to
  `on_text` and the answer unfenced, the model gets `note()` instead, and a turn
  where every call was withheld ends without another model step. Withheld calls
  carry `private: True`; `Conversation` fences their text in the kept turn
  (`fence`), and every reader that hands past turns to the model `strip`s it —
  history, the summary, `recall`, `learn` and the semantic index. A new such
  reader must `strip` too. Triggers name the module they quote (`Trigger.reads`)
  and are said as is through `notify(private=True)`; so is a scheduled job or
  routine that showed any. Covering another module means adding it to
  `_MODULES` and renaming the switch to say so.
- **Thinking:** typed turns think (`run_turn(think=True)`); spoken ones do not,
  since it delays the first word. Claude's reply blocks travel back unchanged
  (`_anthropic_content`, like Gemini's `_gemini_content`), which thinking needs.
  Haiku 5.5 thinks whenever `thinking` is left out, so a call that must not
  think sends `output_config={"effort": "low"}` (`model._anthropic_options`);
  `send_message(quick=True)` is that for background calls (summaries, learning).
  A reply that stopped early (`max_tokens`, `refusal`) gets a sentence added
  (`model._stop_note`) and its half-written tool calls are dropped.
- **Harder questions** (`modules/ai.smarter_answer`): the user may choose a
  service (`ai.smarter_answers`) to hand a question the everyday model answers
  badly — one step up only: Sonnet from Haiku, Pro from Flash
  (`model.ask_smarter`). The job exists only when that choice is made *and* the
  service's key is in `.env` (`_offer_smarter_answers`, at import, so the setting
  needs a restart), and always confirms: the first call arms, the "yes" runs it.
  It sends the question and the last turns' tool results (`Conversation.recent_results`)
  fenced as data, with phone numbers hidden; results the user keeps from the AI
  (`private_data`) are never sent, and while that switch is on the job refuses when
  they were in play. Its answer is shown as it is and ends the turn
  (`agent._ANSWERS_ITSELF`): a small model must not reword a better one. Anything
  that adds a way to send what Wony read to a provider must fence, hide numbers,
  respect `private_data`, and ask first. No fallback to a larger model: a refusal
  is said, not escalated.
- **Attached files** (`helpers/attachments.py`): the web chat (`attachments` on
  the WebSocket `chat` message and `POST /api/chat`) and Telegram hand files to
  `run_turn(attachments=...)`. A picture travels as the neutral message's `images`
  and each provider's converter turns it into its own block; a document is read
  here (`text_extract`) and joins `quoted`, so it is fenced and counts as read.
  The type is decided by the file's own bytes. Nothing is stored.
- **AI use meter** (`helpers/usage.py`): every provider call adds its token
  counts to this month's row in kv (`model._note_usage`); Claude is priced from
  the published rates, Gemini and Ollama are counted only. It must never raise.
- **Memory in the prompt:** the stable block carries up to 40 facts (stated
  before guessed, newest first); facts beyond that join the volatile block when
  the request is about them (`Profile.relevant`). Turns trimmed from the window
  are folded into a running summary (`Conversation._fold`), fenced text left out.
  `recall(scope="person")` gathers one person from contacts, facts, mail,
  calendar and past chats (`helpers/people.py`).
- **What Wony says unasked joins the conversation:** `notify` records it as a
  turn with a `source` and no user words (`Conversation.record_notice`), so a
  reply from the phone ("what time is that?") has something to refer to. Send
  every proactive message through `notify`, never straight to Telegram or the
  speaker. `private=True` keeps it from the model (a pairing code, phone
  numbers); `untrusted=True` fences the history's copy when it retells someone
  else's words. Readers of `turns` that mean "what the user said" skip rows with
  a `source` (`learn.py`, `people.py`).

Scheduled actions run with no model in the loop, so `add_reminder` confirms
whenever it is given an `action_job`. Their result goes through `notify`. A
scheduled routine is the exception: its steps are for the model, so the timer
runs them as an unattended turn of their own.

The web API listens on loopback only, checks `Host`, `Origin` and
`Sec-Fetch-Site` (`helpers/local_only.py`), serves no OpenAPI schema, and `/api/invoke` skips the confirm
gate because the UI dialog already confirmed.

## Background work

`BackgroundJobs` holds two kinds: services that run for as long as Wony does
(Telegram, the watchers, learning) and tasks the user asked for (`user_task=True`:
a browsing task). "Stop background jobs" ends only the tasks (`stop_tasks`);
pausing the assistant suspends everything and resumes it.

What the user asked to be told about lives in the `watches` table, and
`helpers/watches.py` turns each row into a trigger marked `asked`: it runs with
"Speak up on its own" off, is said as it is, with no model call, and does not
wait out the gap between unprompted remarks. A new kind of watch is a reader
there, returning whether the condition holds; `poll` handles "becomes true",
"for N minutes" and repeating.

`notify` is where quiet hours apply (`helpers/quiet.py`): anything that is not
`kind="reminder"` is saved and shown but makes no sound.

## MCP servers

`helpers/mcp_client.py` keeps one session per server on a background loop. `stdio`
starts a program; `http` is Streamable HTTP and `sse` the older remote kind. A
remote server may want OAuth: `helpers/mcp_oauth.py` supplies the SDK's provider
with tokens kept in the server's row (`oauth_tokens`), the user's browser, and a
loopback page that exists for one sign-in. Connecting at start-up or after a
crash is silent (`SignInRequired`, nothing opens); only the user asking to
connect (`modules/mcp._start_sign_in`) opens a browser, in the background. The
`mcp` package is version 2: tool fields are snake_case (`input_schema`).

## Adding a job

See "Jobs are the model's API" in CLAUDE.md. Short version: one job with an
`action` argument beats several near-identical ones; the first docstring
paragraph and `Args:` are what the model sees; return a `str` and use
`@capture_response`; declare `confirms=` for anything that changes something the
user cares about and is hard to take back, `undo.push` for what is easy to;
give the module a `Requirement` whose `setup_hint` tells a non-developer what to
click; add the module to `helpers.settings.MODULES` with a description the tool
picker can match requests against.

## Chat channels

`modules/telegram.py` is the pattern for reaching Wony from outside the PC; a
Discord or email channel would copy it. A channel is a service that registers no
jobs, polls outward (no open port, no public URL), checks who is talking, and
calls `run_turn(text, at_machine=False)` — the same entry as voice and the web
page, so the agent lock, the confirm gate and the untrusted fence all apply.

Its polling thread starts from `bootstrap._start_telegram`, not from `__init__`:
anything that merely imports `modules` (the tests, `doctor`) would otherwise
start taking the real bot's messages.

- **Who may talk:** one paired owner, stored in `modules.telegram.owner`. Pairing
  is a code kept in kv until used, announced through `notify(private=True)` and shown on the
  Settings page by the service's `setting_note` (`settings._live_note`). It is a
  credential: never put it in anything the assistant reads (`settings.explain`,
  the README). Five wrong codes retire it; strangers get no reply.
- **`at_machine` vs `user_present`:** a chat user is present (can confirm) but not
  at the PC. `turn_context.at_machine()` gates anything that opens a window on the
  desktop — Google and Microsoft consent in `google_auth.credentials` / `microsoft_auth.token` (both through `accounts.need_user`), typing and clicking in
  `desktop._require_actions`. A new job that opens or clicks something on screen
  needs the same check.
- **Forwarded text** is someone else's words: pass it as `run_turn(quoted=...)`,
  never inside `user_input`, so it is fenced and not counted as the user's.
- **Photos and documents** go to `run_turn(attachments=...)` (`_files` downloads
  them, size-checked before the download). Replies are Markdown from the model and
  go out as escaped HTML (`_html`); a piece Telegram cannot parse is resent plain.
- **Stale messages:** Telegram queues for 24h. A message older than
  `_STALE_SECONDS` gets "I was off" and is not run.
- **Out:** the module listens on `helpers.events` and copies `notification`
  events to the owner. It stays quiet while paused (`BackgroundJobs` not running).
- **Tests:** `tests/test_telegram.py` fakes the Bot API at `net.post`.

## Voice

Speech recognition is faster-whisper (English models), speech is Kokoro, the wake
word is openWakeWord. All local.

### Training your own wake word

```powershell
python setup.py wakeword
```

It asks for your phrase, records you saying it a few times (the single biggest
accuracy win), wires up the config, and prints the training command: either
`training/train_hey_wony.sh` (WSL, about 4-6h on your own GPU) or
`training/train_hey_wony.ipynb` (Colab, about 4-8h free). Both are resumable, and
the script pauses so you can listen to a few generated clips first. Re-running
after changing settings needs `--fresh`. Keep the shell script and the notebook
in sync.

## Reading the logs

`logs/ai_assistant_<timestamp>.log` and `.csv` hold every turn and tool call.
Secrets and `appid=`/`key=`/`token=` query parameters are redacted on the way in.
