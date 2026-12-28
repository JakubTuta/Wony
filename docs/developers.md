# Wony for developers

The [README](../README.md) (PC) and [panel.md](panel.md) (Raspberry Pi panel) are
for someone who wants the assistant to work. This file is for someone changing
it.

## Two editions

One codebase builds two programs: `pc`, the Windows app, and `panel`, the
Raspberry Pi touch panel, which has no microphone, speaker or keyboard and
controls no desktop. Each device runs its own, with its own settings and memory.

`helpers/core/edition.py` decides which one this is: `WONY_EDITION`, else the
`edition` that setup wrote to `.wony_setup`, else a `kiosk:` section in
`config.yaml` or a Raspberry Pi board (both mean panel), else `pc`. It is fixed
for the life of the process, because modules and settings register at import.

What differs is said in one of these places, not in copied files:

- `settings.MODULES` and `Field` name the editions they belong to.
  `modules/__init__.py` does not import a module outside this one, so the model
  never hears of its jobs.
- A job that does less on the panel wears `@edition.on_panel(...)` directly above
  its `def`: it hides parameters and choices from the model and rewords the
  docstring.
- Wording and defaults use `edition.pick(pc, panel)`; behaviour uses
  `edition.is_pc()` / `is_panel()`.
- Whole concerns of one edition have their own place: `helpers/panel/`,
  `helpers/web/web_app_panel.py`, `installer/pc.py`, `installer/panel.py`,
  `kiosk/`, `web/`.

Run the tests once for each: `WONY_EDITION=pc` and `WONY_EDITION=panel`. A test of
something only one edition has is marked `pc_only` or `panel_only` (from
`tests`). CI also lints the Python with `ruff check` (`ruff.toml`).

## Layout

| Path                   | What lives there                                                      |
| ---------------------- | --------------------------------------------------------------------- |
| `wony.py`              | Entry point: `tray`, `text`, `voice`, `web`, `doctor`, `autostart`    |
| `wony.sh`              | The panel's launcher: finds Python, then runs `wony.py` (`setup` runs `setup.py`) |
| `tray_app.py`          | Tray icon host; owns restart                                          |
| `setup.py`             | Installer and `configure`. Stdlib only until it has installed packages |
| `installer/`           | Setup's questions and each edition's own steps (below); stdlib only   |
| `kiosk/`               | The touch panel: Qt Quick (QML), run by `qml6`; see "The panel app"   |
| `helpers/`             | Shared machinery, grouped by what it does (below)                     |
| `modules/`             | One file per switchable feature; each registers jobs                  |
| `web/`                 | React + Vite chat UI, built to `web/dist` (not in the repo)           |
| `requirements/`        | One requirements file per feature                                     |
| `tests/`               | `python -m unittest discover -s tests -t .` from the venv             |
| `training/`            | Custom wake-word training (WSL script and Colab notebook)             |

Inside `helpers/`:

| Folder        | What lives there                                               |
| ------------- | -------------------------------------------------------------- |
| `core/`       | Config, paths, logging, settings and the job registry          |
| `ai/`         | The model, the tool loop, MCP and the browser sub-agent        |
| `safety/`     | The confirm gate, errand approvals, private data, untrusted text |
| `memory/`     | The database, conversations, facts and document search         |
| `providers/`  | Google and Microsoft: sign-in, mail, calendar, files, tasks    |
| `voice/`      | Audio devices, speech, the wake word, meeting recording        |
| `automation/` | Notices, watches, automations, errands, Do not disturb         |
| `web/`        | The local web server behind the web page and the panel         |
| `panel/`      | The touch panel's screen, session and autostart                |
| `info/`       | Places, weather, units and sums                                |
| `system/`     | Startup, updates, health and Windows autostart                 |

## Running it

```powershell
python wony.py            # tray + web page (what Wony.bat does)
python wony.py text       # plain text conversation in the terminal
python wony.py voice      # voice only, no tray
python wony.py web        # web page only (no restart button)
python wony.py doctor     # check the setup and exit
python wony.py autostart install    # undo with: autostart uninstall
python setup.py configure           # add a key or sign in again, no install
python setup.py update              # after a pull: packages, web page
```

Updates (`helpers/system/updates.py`): the tray's **Update now** runs `git pull
--ff-only` on a checkout without local edits, or overlays GitHub's archive of
`main` on a ZIP copy (`.wony_files` lists what came with it, so deleted files
go too), then `setup.py update`, then restarts.

`wony.py` and `setup.py configure` relaunch themselves under the interpreter
recorded in `.wony_setup`, so these work from the system Python too.

Only one Wony runs per checkout. `tray`, `web`, `voice` and `text` claim
`helpers/system/instance.py` (an OS file lock on `.wony_lock`, released by the OS if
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

On the panel:

```bash
./wony.sh                      # the assistant and its API (`wony.py kiosk`, as systemd runs it)
./wony.sh panel [--windowed]   # the touch panel, a separate process talking to that API
./wony.sh text                 # plain text conversation in the terminal
./wony.sh setup configure      # add a key or sign in again, no install
```

Working on the panel (there is nothing to build; QML is read as it is):

```bash
pip install -r requirements/dev-screen.txt       # Qt 6.8 through PySide6, the version Trixie ships
python tests/screen_fixture.py 8765               # a fake API with fixed data, no assistant needed
python kiosk/tools/dev_panel.py --api http://127.0.0.1:8765 --windowed
./wony.sh panel --windowed                        # or against the real assistant
pyside6-qmllint -W 0 $(find kiosk -name '*.qml')  # what CI lints with (kiosk/.qmllint.ini)
node --test kiosk/tests/*.test.mjs                # the panel's logic, in plain JS
python -m unittest tests.test_screen              # the whole panel, offscreen, against the fixture
```

`panel` runs `qml6 kiosk/Main.qml -- --api URL`: Qt's own tool passes what follows
`--` to the app as `Qt.application.arguments`. `pyside6-qml` rejects arguments for
the app, hence `kiosk/tools/dev_panel.py` on a PC (`helpers/panel/screen.panel_command`
picks one).

## The API

Both editions serve these routes, with the same bodies, from
`helpers/web/web_app.py`:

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
| `GET /api/errands`, `POST /api/errands/{id}/stop`, `POST /api/approvals/{id}` | Background errands: list, stop, and `{"approve": bool}` to what one asks |
| `GET /api/automations`, `POST /api/automations/{id}`, `POST /api/automations/{id}/run` | Automations: list, `{"enabled": bool}`, run now |
| `GET/POST /api/settings`, `POST /api/data/wipe` | Settings the UI may show and write; wiping the data           |

The rest belong to one edition: the PC has `/api/restart`, `/api/capabilities`,
`/api/pins`, `/api/ack`, `/api/stt` and the map's picture upload (`_on_pc` in
`helpers/web/web_app.py`), and `/api/meetings` (list; `POST start`/`stop`;
`GET`/`DELETE {id}`; `POST {id}/actions`/`redo`); the panel has `/api/kiosk/tiles`, `/api/ambient`,
`/api/sleep`, `/api/wake`, `/api/updates` and the map's sources and import
(`helpers/web/web_app_panel.py`). `helpers/web/home_map.py` checks every upload and
placement and stores the one picture in the `home_map` table of `wony.db`, so
Wipe removes it. Requests are checked by `helpers/web/local_only.py` (Host, Origin
and Sec-Fetch-Site), with the served host names from `_allowed_hosts`. QML's
`XMLHttpRequest` and `WebSocket` send no `Origin`, which the check accepts as a
non-browser client; `tests/screen_fixture.py` enforces the same check.

## Ollama

`ai.provider: ollama` talks to an Ollama server, on this device or another one:
`modules/ai.py` builds `ollama.Client()`, which reads `OLLAMA_HOST` (from `.env`,
written by `setup configure`; empty means this device, `127.0.0.1:11434`) when it
is created. Setup on a panel asks where it runs, checks `/api/tags` at that address and says
how to install it or pull a model; `doctor` does the same check at run
time (`modules/doctor._ollama_line`). The agent loop needs a model that supports
tools, so setup and the README say so. Nothing else in the code treats Ollama
differently: the jobs, the confirm gate and the untrusted fence are the same.

## Settings and config

`config.yaml` is for the end user: only values a normal person could read and
choose. Tuning thresholds are module-level constants next to their code. Anything
a user may change is a `Field` in `helpers/core/settings.py`, which is what the
Settings page renders; secrets (`kind="secret"`) are written to `.env`.

`helpers/core/config_writer.py` edits the file line by line to keep its comments. It
writes text as a double-quoted JSON string without `ensure_ascii`: with it, an
emoji becomes a surrogate pair that YAML reads back as two broken characters,
and the Settings page (or the next AI request) fails to encode it. For files
already written that way, or typed that way by hand, `Config` joins the pairs
when it reads (`_join_surrogates` in `helpers/core/config.py`).

Setup asks about the same settings through `ask_setting(key)`, which takes
the label, help text, limits and validation from the `Field` and writes with
`settings.apply`, so setup and the page cannot describe a setting differently.
A new `Field` therefore also needs an `ask_setting` call in the matching setup
step; `tests/test_setup_questions.py` fails until it has one. Only
Telegram's `owner` is not asked, because pairing fills it in. Keys, sign-ins and
the safety gates have their own prompts (they check the key or open a browser),
and a new option in `config.example.yaml` needs a `Field` too
(`tests/test_settings.py` checks it).

In `installer/`, `questions.py`, `services.py` and `signins.py` hold what both
editions ask, `pc.py` and `panel.py` what one of them does, `catalogue.py` the
feature descriptions, and `console.py` and `checklist.py` the terminal. Their
functions take `setup.py` as `core` and reach it through that (`core.ask`,
`core.write_config`), so what a test replaces on `setup` is replaced for them.

`helpers/core/settings.MODULES` is the one list of features: key, label, description
and an example phrase. `capabilities()` splits it into what works now and what is
switched off. The system prompt, the chat chips and the welcome card all read
it, so they cannot disagree.

### What Wony says about itself

`system_status(scope="about", query=...)` (`helpers/core/guide.py`) answers "what is my
speaking speed", "how do I set up Gmail" and "how do I install this" from live
sources, never from text kept in code: settings from `settings.explain` (current
value, limits, Settings section, restart), a feature's state from the registry,
and the steps from `README.md` (`docs/panel.md`
on a panel), cut into paragraphs and table rows. Both are
ranked by `helpers/core/lookup.py`, where a rare word outweighs a common one and a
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
call a provider-neutral core, all in `helpers/providers/`:

| Kind     | Core (all the logic) | Google backend       | Microsoft backend       | Modules                        |
| -------- | -------------------- | -------------------- | ----------------------- | ------------------------------ |
| Mail     | `mail_core.py`       | `mail_google.py`     | `mail_microsoft.py`     | `gmail`, `outlook`             |
| Calendar | `calendar_core.py`   | `calendar_google.py` | `calendar_microsoft.py` | `calendar`, `outlook_calendar` |
| Tasks    | `tasks_core.py`      | `tasks_google.py`    | `tasks_microsoft.py`    | `tasks`, `todo`                |
| Files    | `files_core.py`      | `files_google.py`    | `files_microsoft.py`    | `drive`, `onedrive`            |

Every core extends `ProviderCore` (`helpers/providers/provider_core.py`), which holds the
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
`helpers/ai/toolset.py` sends the modules of one kind together on its own. **Never
copy logic into the second module.** The Gmail query strings are pinned by `tests/test_gmail_query.py`;
change that file's expectations only on purpose.

**Accounts** (`helpers/providers/accounts.py`) holds both providers in one list: each record
has a `provider`, each provider has its own default, and a name is unique across
both. `Accounts.resolve(name, provider)` refuses a name from the other provider
rather than quietly using the default (a reply would leave from the wrong
mailbox). `helpers/providers/google_auth.py` and `helpers/providers/microsoft_auth.py` are the two
sign-in modules (`sign_in`, `sign_out`, `status`, `unavailable`, `forget`);
`accounts.auth_for(name)` picks the right one, which is how the single
`manage_accounts` job, the Settings page and the tray treat both alike.

**Microsoft Graph** (`helpers/providers/graph.py`) pitfalls, each of which fails silently:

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
ID goes in `helpers/providers/microsoft_auth._WONY_CLIENT_ID`.

## Safety model

Four layers, in order of how much they are trusted:

1. **Untrusted fence.** Text someone else wrote (mail, pages, invites, shared
   files, MCP results, screen and clipboard reads) is wrapped by
   `helpers/safety/untrusted.wrap` and the system prompt tells the model it is data.
   `wrap` also marks the turn as having read untrusted text.
2. **Confirm gate** (`helpers/safety/confirm.py`). A job registered with `confirms=`
   does not run on the first call; the call is armed, the model asks the user,
   and the same call in a *later* turn runs (blank and default arguments are
   ignored when comparing, `confirm.normalize`). `confirms` is `True`, a set of
   `action` values, or a callable of the arguments. Unattended turns (triggers,
   scheduled routines) can neither arm nor spend a confirmation. The chat's
   Confirm button runs the call through `/api/invoke`, which spends the armed
   confirmation and tells the history it ran. `confirm.after_untrusted` is the
   predicate for "ask only once this turn read untrusted text" — fenced text
   replayed from earlier turns counts.
3. **Argument validation.** `helpers/ai/tools.validate_args` rejects any `Literal`
   argument outside its enum before the gate and before the job, so jobs can
   trust their `action` values. This is also what makes a set of gate words
   complete: a job whose `action` is a plain `str` can be called with a synonym
   the gate does not list ("reboot"), so every job with a set-valued `confirms`
   types `action` as a `Literal` (`tests/test_tool_schemas.py` checks it).
   `add_reminder` validates the action it schedules.
4. **Switches.** The `allow_*` settings above.

Confirm what is hard to take back; make the rest undoable. A job whose change is
cheap to reverse (a light, a list item, a playlist track, a timer, a fact)
calls `helpers/safety/undo.push(what, revert)` instead of declaring `confirms`, and
"undo" reverses the latest one within 15 minutes. Only a user's request pushes.

Errands (below) have a gate of their own in place of this one.

A bare "yes", "no" or "undo" never reaches the model (`turn._answer_without_model`):
"yes" runs exactly what the previous turn armed (`confirm.take_previous_turn`),
"no" drops it.

## The agent turn

- **Tools sent** (`helpers/ai/toolset.py`): above 25 jobs, a turn gets the
  always-needed features, the three the request is most about (by embedding once
  the model is loaded, by words before), and whatever the last two turns used.
  When that misses, the model calls `use_feature`, and a job it names that was
  not sent still runs; both, like a routine's steps, widen the set mid-turn
  (`run_agent(more_jobs=...)`). A new feature needs its everyday words in
  `toolset._WORDS` and a few phrases in `tests/tool_choice_cases.json`;
  `scripts/eval_tools.py` asks the real model about those (it costs money).
- **Claude's cache** (`helpers/ai/model.py`): four breakpoints, after the tools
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
- **Phone numbers never go to the model** (`helpers/safety/private_numbers.py`):
  `run_turn` masks numbers in what the user said as `[number N]`; `agent._plan`
  puts the digits back into job arguments, and tool results are re-masked
  (`conceal`) on the way back. History, recall and the summary go out with
  `[a number]` (`hide`). Contacts jobs pass names and kinds of number
  (`contacts.phone_labels`); digits the user asked to see go out through
  `notify(source="contacts", private=True)`. A new path that sends the user's past words to
  the model must `hide` them. Calls only fill the number into Phone Link
  (`tel:`); nothing reads the screen or presses Call.
- **Email and calendar can stay off the model** (`helpers/safety/private_data.py`,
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
- **Attached files** (`helpers/ai/attachments.py`): the web chat (`attachments` on
  the WebSocket `chat` message and `POST /api/chat`) and Telegram hand files to
  `run_turn(attachments=...)`. A picture travels as the neutral message's `images`
  and each provider's converter turns it into its own block; a document is read
  here (`text_extract`) and joins `quoted`, so it is fenced and counts as read.
  The type is decided by the file's own bytes. Nothing is stored.
- **AI use meter** (`helpers/ai/usage.py`): every provider call adds its token
  counts to this month's row in kv (`model._note_usage`); Claude is priced from
  the published rates, Gemini and Ollama are counted only. It must never raise.
- **Memory in the prompt:** the stable block carries up to 40 facts (stated
  before guessed, newest first); facts beyond that join the volatile block when
  the request is about them (`Profile.relevant`). Turns trimmed from the window
  are folded into a running summary (`Conversation._fold`), fenced text left out.
  `recall(scope="person")` gathers one person from contacts, facts, mail,
  calendar and past chats (`helpers/memory/people.py`).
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
`Sec-Fetch-Site` (`helpers/web/local_only.py`), serves no OpenAPI schema, and `/api/invoke` skips the confirm
gate because the UI dialog already confirmed.

## Background work

`BackgroundJobs` holds two kinds: services that run for as long as Wony does
(Telegram, the watchers, learning) and tasks the user asked for (`user_task=True`:
a browsing task, the errand worker). Automations are a service, on the
`automations` job. "Stop background jobs" ends only the tasks
(`stop_tasks`) and stops every errand;
pausing the assistant suspends everything and resumes it.

What the user asked to be told about lives in the `watches` table, and
`helpers/automation/watches.py` turns each row into a trigger marked `asked`: it runs with
"Speak up on its own" off, is said as it is, with no model call, and does not
wait out the gap between unprompted remarks. A new kind of watch is a reader
there, returning whether the condition holds; `poll` handles "becomes true",
"for N minutes" and repeating.

A watch with a `do` is an automation. `helpers/automation/triggers.py` leaves it alone;
`helpers/automation/automations.py` looks at it every 10 s (devices and people; the rest at
the watch's own interval), marks it delivered before acting so a restart cannot
repeat it, and then either runs the saved calls through `agent.run_call` or
queues a one-step errand on the everyday model (`errands.start_for`). The
`automation` job always confirms `add`, and `confirm.check` reads the saved calls
back through the predicate's `read_back`. What set it off is fenced when someone
else wrote it, and left out while mail or calendar is kept from the AI.

`notify` is where quiet hours apply (`helpers/automation/quiet.py`): anything that is not
`kind="reminder"` is saved and shown but makes no sound.

It is also where **Do not disturb** holds things back (`helpers/automation/dnd.py`, PC only):
while on, `notify` only adds to a queue in `kv`, so nothing is saved to the bell,
the history, or sent anywhere until it ends. Pass `asked=True` for something that
is part of the answer the user is waiting for right now. When it ends, each held
notice is delivered with its own time (marked `held`), and the phone and the tray
get one `digest` event instead of one each. Anything new that reaches the user on
its own must go through `notify`.

## Errands

`helpers/automation/errands.py` runs long work on the `BackgroundJobs` worker `errands`,
one errand at a time, never under `agent_lock`. The stronger model writes a plan
of up to 8 steps; each step is its own `run_agent` call (`strong=True`) given the
goal, the plan, the notes so far and the calls already made. Only those are
saved, so a restart repeats at most one step. Limits: 12 tool calls a step, 30
minutes of work in all.

`helpers/safety/approvals.py` sorts every job: `READS` runs at once, `NEVER` is not
offered, and anything else (`ASKS`, and any job on no list, MCP tools included)
is saved in the `approvals` table while the errand waits. **A new job goes on one
of the three lists**; `tests/test_errands.py` fails until it does. The allowed
call is run by the errand's worker, not by the model, and exactly as saved: its
status moves `pending` → `approved` → `running` → `done`, and a call found
`running` after a restart is reported as unsure instead of run again.

An announced question has the source `errand-question:<id>`. A bare "yes" answers
it only when that was the last thing in the history (`errands.reply_to`), which
text inside a message cannot fake. "approve 3" and "no to 3" work any time.

What one turn keeps (whether tools speak, their outcomes, the hidden phone
numbers) is per thread and travels to tool workers with
`turn_context.capture`/`carried`, so an errand beside a chat shares none of it.

`strong=True` (`helpers/ai/model.py`) is Sonnet on Claude and Pro on Gemini; Ollama
keeps its model. The Claude request sets `effort`, and asks for server-side
`fallbacks` so a declined request is passed to another model; `usage.tally()`
prices what one errand used.

## Meeting notes

PC only, `helpers/voice/meetings.py` with the job in `modules/meetings.py`.

- `helpers/voice/recorder.py` writes two headerless 16 kHz 16-bit tracks, `you.pcm`
  (the shared microphone stream, so the wake word keeps working) and
  `others.pcm` (`helpers/voice/loopback.py`, also used by song recognition). Both are
  padded to the clock, so a time in one is the same moment in the other, and a
  crash leaves files that still read.
- `helpers/voice/transcripts.py` loads its own multilingual Whisper after the meeting
  (`small` on the CPU, `large-v3-turbo` on CUDA; `scripts/download_whisper.py
  --meetings`), takes the language from whichever track has more speech, and
  drops lines on your track that repeat the others' (speakers).
- The notes are one `run_agent` call with `strong=True` and no tools, the
  transcript fenced and phone numbers masked. A row in `meetings` goes
  `recording` → `writing` → `done` or `failed`; `meetings.resume()` at startup
  picks up both unfinished kinds.
- `meeting` is in `approvals.NEVER` and `automations._BLOCKED`: neither an
  errand nor an automation can record.

The tests use a fake microphone and a fake speech model; recording and
recognition on real hardware are checked by hand.

## MCP servers

`helpers/ai/mcp_client.py` keeps one session per server on a background loop. `stdio`
starts a program; `http` is Streamable HTTP and `sse` the older remote kind. A
remote server may want OAuth: `helpers/ai/mcp_oauth.py` supplies the SDK's provider
with tokens kept in the server's row (`oauth_tokens`), the user's browser, and a
loopback page that exists for one sign-in. Connecting at start-up or after a
crash is silent (`SignInRequired`, nothing opens); only the user asking to
connect (`modules/mcp._start_sign_in`) opens a browser, in the background. The
`mcp` package is version 2: tool fields are snake_case (`input_schema`).

## Adding a job

A job is the model's API: one job with an `action` argument beats several
near-identical ones; the first docstring paragraph and `Args:` are what the model
sees; return a `str` and use `@capture_response`; declare `confirms=` for anything
that changes something the user cares about and is hard to take back, `undo.push`
for what is easy to;
give the module a `Requirement` whose `setup_hint` tells a non-developer what to
click; add the module to `helpers.core.settings.MODULES` with a description the tool
picker can match requests against.

## Chat channels

`modules/telegram.py` is the pattern for reaching Wony from outside the device (on the
panel it is the only chat); a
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
- **Voice notes** are transcribed on a PC only; the panel answers that it cannot.
- **Photos and documents** go to `run_turn(attachments=...)` (`_files` downloads
  them, size-checked before the download). Replies are Markdown from the model and
  go out as escaped HTML (`_html`); a piece Telegram cannot parse is resent plain.
- **Stale messages:** Telegram queues for 24h. A message older than
  `_STALE_SECONDS` gets "I was off" and is not run.
- **Out:** the module listens on `helpers.core.events` and copies `notification`
  events to the owner. It stays quiet while paused (`BackgroundJobs` not running).
- **Tests:** `tests/test_telegram.py` fakes the Bot API at `net.post`.

## The panel

### The screen

- **Tiles.** A tile id is `kind` or `kind:arg` (`routine:briefing`,
  `device:light.lamp`, `timer:10`, `watch:new_email`, `music`, `volume`,
  `sleep`). Tapping one resolves straight to a job, with no model call, except
  a routine (below). A `watch:` tile reads `/api/health`'s `triggers` and flips
  one with `manage_triggers`.
  `helpers/panel/kiosk.save_tiles`
  validates against an explicit pattern; the endpoint never stores free text.
  Nothing is stored until the first edit: while `load_tiles()` is None, Home
  draws `starterTiles` (`lib/tiles.mjs`) from the live devices and routines, so
  a device that connects later shows up by itself. Every tile it can pick must
  also be in `candidateTiles`, or a removed one could not be added back.
  `availableTile` hides a tile whose feature is off (the `/api/panels` key it
  reads is missing): skipped on screen, never deleted from the saved layout.
  The nav bar and the Now playing card follow `Wony.panels` the same way.
- **Routines and their answer.** A routine tile (or a Macros card) sends "run my
  X routine" through the agent over `/api/ws`, because its steps are prose. The
  panel has no chat, so `Ui.runRoutine` opens `ReplySheet` with what the agent
  said; a turn error, a dropped socket (`Wony._failPending`) and an empty reply
  each show a sentence in it too. Closing the sheet early drops a late answer.
  Anything else that asks the assistant a question should go through the same
  sheet, not a toast.
- **Qt's JavaScript is older than Node's.** `lib/*.mjs` run under Qt's engine,
  which has no `flatMap` (and likely other recent array methods). `node --test`
  cannot catch that; `tests/test_screen.py` runs the real screens and fails on
  any QML warning.
- **Unhandled errors.** `web_app` turns any crash into a 500 with a `detail`
  sentence, so the panel can show what went wrong; the traceback is still in
  the service log (`journalctl --user -u wony`).
- **Panels.** `helpers/web/panels.py` maps a key to a `snapshot()` on a module. Adding
  one is a snapshot function and a line in `_PANELS`.
- **Idle screen.** After `kiosk.idle_minutes` the panel shows a clock and
  `kiosk.ambient()` cards. Touching it anywhere returns to Home.
- **Notifications.** `helpers.automation.notify.notify` writes the database and the
  conversation first and pushes to connected screens second. Nothing wakes a
  sleeping panel.
- **Sleep.** `helpers/panel/lowpower.py` darkens the panel (`helpers/panel/display.py` tries
  each backend until one works), stops the pollers and leaves the rest running.
  A job started with `BackgroundJobs.start(suspendable=False)` is not a poller
  and keeps running; that is Telegram, the way in while the panel is dark.
  A tap or the wake time ends it. A restart always turns the panel back on.

Watches are listed in the bell's sheet. The panel has no sound, so nothing wakes it.

### The panel app

Why a native app: on a 2 GB Pi the desktop (~300 MB), Chromium (300-600 MB) and
Home Assistant do not fit, the board swaps and the web UI ran at about 1 fps.
`kiosk/` is Qt Quick (QML), run by the stock `qml6` tool from apt inside a bare
labwc session: no desktop, no browser, no Python or Node in the process.

```
kiosk/Main.qml       the Window: scales one 1280x800 Frame to any screen, black backdrop
kiosk/Shell.qml      header, one screen at a time (Loaders), nav bar, sheets, idle and sleep
kiosk/state/         singletons: Api (XHR), Wony (config, socket, sleep), Live (polls), Ui, DeviceActions, Clock
kiosk/theme/         Theme.qml: palette, type, motion
kiosk/lib/*.mjs      the logic, no Qt: devices, homemap, tiles, jobs, time, layout, watchers (node --test runs them)
kiosk/components/    Pressable, Txt, Icon, Field, Keyboard, Scrim and the sheets
kiosk/screens/       Home, Smart home (map and list), Music, Macros, System (Settings, Accounts, About me), Ambient,
                     the Inbox and Forecast sheets
kiosk/icons/         Icons.mjs, generated by kiosk/tools/lucide_paths.py
kiosk/fonts/         Figtree and IBM Plex Mono (SIL OFL)
kiosk/session/       labwc's config: no frames, no shortcuts, kanshi for the display layout
```

- **One process, the same API.** Everything the panel does goes through `/api/*`
  and `/api/ws`, so the agent lock, the confirm gate and `local_only.py` still
  apply. A crash on screen cannot stop the timers behind it.
- **Smart home** is `screens/SmartHome.qml`: Map (`HomeMap`, `MapStart`, `MapMarker`)
  and List (`DeviceList`, `DeviceRow`, `DeviceControls`). A tap on a marker is a
  device tile's tap: `describeTile("device:<id>")` decides the action and
  `DeviceActions.tap` carries it out, confirm sheet included, so Home, List and
  Map confirm the same things. The picture and the positions are one row of
  `wony.db` (`home_map`, wiped with the rest). Positions are fractions of the
  picture, so they survive a replacement. The panel cannot pick a file and the
  API has no password, so `GET /api/devices/map/sources` lists the images in a
  few folders (`helpers/web/home_map._places`) and `POST /api/devices/map/import`
  takes an id from that list, never a path. The picture is stored as WebP; Qt
  reads it through `qt6-image-formats-plugins` (in `helpers/panel/screen.APT_PACKAGES`).
- **Inbox and Forecast** are sheets over whatever screen is up, opened from the
  header: the envelope (`Live.inbox`, polled; it only exists while a mail module
  answers) and a tap on the date and weather (`ForecastSheet` reads
  `/api/panel/forecast` once when it opens, since a forecast is only wanted while
  someone looks at it). Both are read-only.
- **Polling** is one `Panel` per live panel in `state/Live.qml` (same intervals as
  before), stopped while asleep or idle and refreshed on wake. A poll whose JSON
  did not change is dropped, so delegates are not rebuilt.
- **Pure logic goes in `lib/*.mjs`** and takes plain data (`describeTile` returns
  what a tile shows and which action a tap means; QML carries it out). That is
  what `kiosk/tests/*.test.mjs` can check without Qt.
- **Repaints only when something changes.** Clock on the minute, countdown labels
  on a 1 s timer that exists only on Home and Music, the track bar is one animation.
- **Icons** are lucide paths drawn by a `Shape` (`CurveRenderer`). To add one,
  put its name in `ICONS` in `kiosk/tools/lucide_paths.py` and run it.
- **Text fields use Wony's own keyboard** (`components/Field.qml`, `Keyboard.qml`):
  a focused `Field` becomes `Ui.keyTarget`; `Scroller` keeps it above the keyboard.
- **QML gotchas this code hit:** a property named `onSomething` is a signal
  handler (`Theme.accentInk`, not `onAccent`); an `id` called `left` resolves to
  nothing inside a delegate; declaring `property var data` on an `Item` swallows
  its children; a derived sheet cannot redeclare `closed`.

### Starting at boot

`./wony.sh autostart install` (`helpers/panel/autostart_panel.py`) writes two units:

- `wony.service`, a systemd *user* unit (`wony.py kiosk`), with lingering enabled
  so it starts without a login.
- `wony-panel.service`, a *system* unit installed with sudo, that runs
  `wony.py session` as the owner on tty1. That builds the session's config
  (`helpers/panel/session.py`) and becomes
  `labwc -C ~/.cache/wony/session -S "<python> wony.py panel"`. `-S` ends labwc
  when the panel exits, so `Restart=always` brings the whole session back in
  about 3 s. It has `Alias=display-manager.service`, so it
  replaces lightdm: install disables the current display manager, enables the
  panel unit and records both in `.wony_autostart.json` (gitignored);
  `autostart uninstall` restores them. Every sudo command is printed first, and a
  failure after the desktop was switched off switches it back on.

**Touch and rotation.** `-C` makes labwc ignore the user's own config, including
what Raspberry Pi's Screen Configuration wrote there. labwc rotates touch events
with a rotated screen only through a libinput `calibrationMatrix` in rc.xml
(labwc-config(5)), so without it a display set to landscape draws landscape and
taps portrait. `session.build` therefore copies `<touch>`, `<libinput>` and
`<tablet>` from the first rc.xml labwc would have read (the user's, else the
system's) into the session's rc.xml; their keybindings, theme and rules stay
out. Output rotation itself comes from kanshi, started by
`kiosk/session/autostart`.

It is never started by `install` itself: it would fight the running desktop for
the display, so it comes up at the next boot. `--no-screen` installs only the
first unit.

### The sign-in browser

Google refuses sign-in inside embedded webviews (`disallowed_useragent`) and its
device-code flow does not allow Gmail or Calendar scopes, so consent needs a real
browser. `helpers/ai/browser.sign_in()` is a context manager around one sign-in. On a PC it
does nothing; on the panel (`helpers/panel/browser_panel.py`) it
registers a `webbrowser` browser that starts Chromium (`--app`, a throwaway
profile, on the panel's Wayland socket) and `wvkbd-mobintl`, and closes both on
the way out, however the sign-in ended. `google_auth._consent` passes its name to
`run_local_server(browser=...)` and `spotify._get_auth_code` to `webbrowser.get`.
MSAL takes no browser name and opens the page with a bare `webbrowser.open()`, so
`microsoft_auth._consent` uses `sign_in(default=True)`, which makes the window the
default for that one sign-in; once closed it declines, so nothing opens it again.
With no Wayland session or no Chromium it opens the default browser instead.
The Google OAuth app is published ("In production", unverified), so a sign-in lasts.

### Starting with no AI key

The device still comes up: timers, music and the smart home need no key. The AI
service fails on its own and is left unregistered; `get_ai_client()` retries it
(re-reading `.env`) on every turn and, until a key exists, a turn answers with
`NO_AI_MESSAGE`. Startup also puts that message on the bell once.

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
