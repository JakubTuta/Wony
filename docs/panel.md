# Wony — Personal AI Assistant

Wony runs on a small Linux box with a touch screen — a Raspberry Pi 4B is the
target. Tap a tile and the answer appears on the display. It can read your
calendar and mail (Google or Outlook), find your files in Drive or OneDrive, keep your
to-do lists, control your lights, run your music, set timers and look things up on the
web. (The full assistant, with voice, a browser it works through for you and control of
the PC itself, is the PC version: see [the README](../README.md).)

You only get the parts you set up. Anything you skip is quietly left out.

## What you need

- A Raspberry Pi 4 or 5 running **64-bit Raspberry Pi OS Trixie** (Debian 13) — the
  touch panel needs the Qt 6.8 that Trixie ships. Older releases (Bookworm) will not
  do: flash Trixie first. Anywhere else Wony runs without the panel, and you talk to
  it on Telegram or in `./wony.sh text`.
- Python 3.10 or newer (`./wony.sh` finds `python` or `python3` itself, and tells you
  what to install if there is neither)
- An API key from Anthropic or Gemini — or Ollama, on the Pi itself or on another machine of yours
- A touch screen, if you want to use it by hand

| AI service         | What happens to your requests                                                |
| ------------------ | ---------------------------------------------------------------------------- |
| Anthropic (Claude) | Not used to train Anthropic's models. Paid.                                  |
| Google Gemini      | Free tier: reviewed and used to train Google's models. A paid key isn't.     |
| Ollama             | Stays on your own device or server.                                          |

With both a Claude and a Gemini key set and no provider chosen, Wony answers
with Claude.

## Install

Run the setup script first. It creates everything, asks which features you want,
and installs only those.

```bash
./wony.sh setup
```

It will:

1. Offer to create a project virtual environment (recommended — say yes)
2. Create `.env` and `config.yaml`
3. Show a checklist of features — arrow keys to move, space to tick, enter to confirm
4. Install what you ticked — and, for the touch panel, a handful of system
   packages with `apt` (it asks for your sudo password first)
5. Ask for the keys, credentials and permissions those features need — checking
   each key against the service, and opening a browser for the Spotify and
   Google and Microsoft sign-ins — and how you want Wony to behave: its personality, whether
   it may speak up on its own or learn about you, and when the screen goes to
   the clock. Every answer can be changed later on the Settings screen.

Press Enter to skip anything you do not have yet; it lists what is left. To come
back to that part on its own:

```bash
./wony.sh setup configure
```

You can re-run `./wony.sh setup` any time to add or remove features. It keeps
your settings and skips anything already installed.

## Start it

```bash
./wony.sh doctor   # check everything is set up
./wony.sh          # start the assistant
./wony.sh panel    # in a second terminal: show the touch panel
```

If a copy of Wony lost its executable bit on the way here, `chmod +x wony.sh`
once. The panel fills the screen, so try it from the desktop with
`./wony.sh panel --windowed`. To have the Pi start both by itself,
see [Start at boot](#start-at-boot). Other ways to start:

| Command                      | What it does                                         |
| ---------------------------- | ---------------------------------------------------- |
| `./wony.sh`                  | Start the assistant and everything behind the screen |
| `./wony.sh panel`            | Show the touch panel (the assistant must be running) |
| `./wony.sh panel --windowed` | The panel in a window, to try it on a desktop        |
| `./wony.sh text`             | Type to Wony in a terminal instead (see below)       |
| `./wony.sh doctor`           | Check the setup and exit                             |

## Using the screen

The panel has no chat and no microphone: you tap. (A text field in Settings
opens Wony's own on-screen keyboard.) With [Telegram](#telegram--wony-on-your-phone)
set up, your phone is the chat. Four tabs across the bottom: **Home**,
**Smart home**, **Music**, **Macros**. A tab, tile or card for a feature that is
switched off (Music without Spotify, say) is left out.

**Home** is a grid of tiles you arrange yourself: tap **Edit**, then **+ Add
tile** for anything not already placed, or the × on a tile to remove it. A
tile is a routine, a device, a timer (5, 10, 15 or 30 minutes), volume, music
play/pause, Sleep, or a switch for what Wony watches on its own (meeting
reminders, time to leave, new mail, new calendar events: tap to turn it on or off) — whole-button
actions that run the moment you tap them, no confirmation needed except for a
locked door or an alarm. Until you change anything, Home fills itself: a light,
blinds, a lock and your first routines if the house has them, then a timer, the
meeting reminders, volume and Sleep. The first edit saves the layout on the
device itself.
Next to the grid, a Now playing card and a Coming up list (your next timers,
events and reminders) stay visible without a tap. In the header, tap the date and
weather for the next few days, and the **envelope** for your unread mail (it shows
how many, and only appears while Gmail or Outlook is on). Both are read-only: to
read or answer a mail, ask Wony on Telegram.

**Smart home** shows your Home Assistant devices two ways, and opens on **Map**:
a picture of your home with your devices on it, where a tap switches one.
**List** has every device by room; tap one to open its brightness, modes,
Open/Stop/Close, thermostat buttons, lock or vacuum buttons, and what it reports,
such as a battery level. Both are built from whatever Home Assistant reports.

To make the map, tap **Choose a picture**. The panel has no file picker, so it
lists the PNG, JPG and WebP files (up to 15 MB) it finds in the **Pictures**,
**Downloads** and **Desktop** folders and on a USB stick the system has mounted.
Put a floor plan, or a photo of one, in the Pictures folder first (create it with
`mkdir ~/Pictures` if it is not there), for example from your computer with
`scp plan.png <user>@<address of the Pi>:Pictures/`. Then tap a device in the
list, tap where it is on the map, and press **Done** when you are finished.
**Edit map** brings the list back to add or move devices, change the picture or
remove the map. The map lives on this device only; it changes nothing in Home
Assistant.

**Music** is cover art, transport controls, volume and your playlists, wired
to Spotify.

**Macros** holds every routine you have as a tile (tap to run it), plus a row
of quick timers (1/5/10/15/30/60 minutes). Once you have automations, a button
above the tiles opens them.

The **gear** icon in the header opens **Settings**, **Accounts**, **About me** and **Sleep**
as a System view — see below.

### Routines

Wony comes with a **briefing** routine that you own. Say _"good morning"_ or
_"brief me"_ on Telegram or in `./wony.sh text` to run it, and _"add my shopping
list to the briefing"_ rewrites it. A plain _"hi"_ just gets a hello back.

Make your own: say _"save a routine called good night that turns off the lights
and sets an alarm for seven"_ to Wony on Telegram, or in `./wony.sh text` (over
SSH, or from a keyboard plugged in), then run it from the panel's Macros tab, or a
Home tile you've added for it. A routine is just your own words, so it can use
anything Wony can do. Saving or deleting one is read back to you first. The
panel has no chat, so routines are made and edited on Telegram or in the
terminal and simply appear here to run.
Routines live in this device's own `wony.db`; a Wony on another computer has
its own and shares nothing with it.

Only one Wony runs at a time, so `./wony.sh text` refuses to start while the
screen is up. Stop the screen for as long as you type: `systemctl --user stop wony`,
then `systemctl --user start wony` afterwards.

**Notifications** appear when something happens on its own — a timer going off,
new mail arriving. The bell in the header shows how many are waiting; tap it to
read and dismiss them.

**The clock screen** takes over when nobody has touched anything for a while. It
shows the time, the date, and what is next in your calendar. Touch anywhere to
go back.

**Sleep** is for the end of the day, in the System view: pick a wake time or
"until I touch the screen", and the display goes dark — but nothing shuts
down, so your timers still go off overnight, Telegram still answers, and
waking is instant. Touch
anywhere to come back. Whatever you picked is what it offers you tomorrow
night.

### Asking Wony about itself

The panel itself has no chat, but on Telegram or in `./wony.sh text` you can
ask _"how long before the clock screen shows"_, _"how do I set up Gmail"_ or
_"why is Spotify switched off"_. Wony looks the answer up in its own
settings and in this guide instead of guessing, and tells you where to change
something. It cannot change a setting for you, and it never shows your keys. Ask
_"check setup"_ there for the same checklist as `./wony.sh doctor`.

### Tell me when…

Ask Wony to keep an eye on something, on Telegram or in `./wony.sh text`: _"tell
me when the washer is done"_, _"tell me if the garage stays open for 10
minutes"_, _"warn me when there is less than 5 GB free"_, _"tell me if it will
rain tomorrow"_, _"tell me when tickets go on sale on shop.example/concert"_. It
can watch a Home Assistant device or who is home, this device's disks, the
weather, new mail, a coming event, and a public
web page (one that shows its text without scripts). Each watch speaks once and
ends; say _"every time"_ to keep it. _"What are you watching for"_ lists them and
_"stop watching the garage"_ removes one; the bell lists them too, each with a
**Stop** button. They work with **Speak up on its own** off, and use no AI.

After a reminder goes off, **Snooze** on it under the bell, or _"remind me again
in 10 minutes"_, sets it again.

### Errands

Some jobs take longer than one answer: _"compare three quiet dishwashers under
3000 zł"_. Ask on Telegram or in `./wony.sh text` and Wony runs it as an
**errand** while you carry on. It also offers one when a request turns out too
long to finish in one go. It writes a short plan, works through it and tells you
the result under the bell and on your phone.

Once there is an errand, a button with a robot appears at the top of the screen.
It opens the plan, how far it got, the result, what it cost and **Stop**.

**It asks before it changes anything.** On its own an errand only reads. Anything
else is put to you first, with exactly what it would do: the button lights up,
and you answer **Yes** or **No** there, or reply _"yes"_ to the question on
Telegram (_"approve 3"_ and _"no to 3"_ work later). A question nobody answers is
dropped after three days, and a yes does not get past a switch that is off.

Errands use the stronger model of your AI service (Claude's Sonnet or Gemini's
Pro, without asking), so one costs noticeably more than an everyday answer; each
shows its cost. With Ollama they use your local model. With **Keep my email and
calendar from the AI** on, they can't use your mail or calendar.

### Automations

Wony can also *do* something when something happens: _"when the washer is done
after 22:00, turn off the kitchen light"_, _"when mail from the landlord
arrives, add it to my tasks"_, _"when I get home, run my evening routine"_. Ask
on Telegram or in `./wony.sh text`; it reads the condition and the action back
and waits for your yes.

A device, someone getting home or leaving, new mail, an event about to start, the
weather, this device's disks or a web page can set one off, within the hours and
days you name. Something that can be written out now, like a light off, is saved
as the exact command and runs without your AI. Something that needs judgment is
carried out by your everyday AI model each time, and asks before it changes
anything, as an errand does.

The **Automations** button on **Macros** lists them with a switch, when each last
ran and **Run now**. To remove one, ask: _"remove the washer automation"_. One
that runs more than 20 times in a day switches itself off and tells you. Devices
are checked every 10 seconds, so a light that must come on the moment you walk in
is better set up in Home Assistant itself. They keep running while the screen
sleeps.

### About me

Under the gear, **About me** lists what Wony remembers about you, marking what it
worked out on its own. **Correct** a line that is wrong, with the on-screen
keyboard, or **Forget** it (it asks first).

### Quiet hours

With Telegram on, set **Settings → Assistant → Quiet hours** (for example
`22:00-07:00`) and what Wony says on its own reaches your phone without a sound.
Timers and reminders you set still ring. The panel itself is always silent and a
message never wakes it.

## Start at boot

Setup offers this at the end. To do it later:

```bash
./wony.sh autostart install
```

This turns the Pi into a dedicated Wony panel. It asks for your sudo password —
every command is shown before it runs — and switches the desktop off, so the Pi
boots straight into the panel. **Reboot once** and Wony and the screen come up on
their own whenever the device is switched on, without anyone logging in. If the
panel ever closes or crashes, it is back within a few seconds.

```bash
./wony.sh autostart status      # is it running?
./wony.sh autostart uninstall   # bring the desktop back (then reboot)
```

On a device with no display, add `--no-screen`. If your display needs rotating
or placing, set that in Raspberry Pi **Screen Configuration** first; the panel
keeps it.

## Settings

Tap the **cog** in the top bar, then **Settings**. You never need a text editor:
everything you might want to change is here, except passwords and keys.

- **Assistant** — its name, what it calls you, its personality, your home
  address for local weather, and with Telegram on the quiet hours
- **AI** — which service answers, the Ollama model, how many past exchanges
  it keeps in mind, whether it may offer **Harder questions** to a smarter AI,
  and whether your email and calendar are kept from it
- **What Wony may do on its own** — the switches below
- **Telegram** — the paired chat, and whether reminders also go there
- **This device** — where Home Assistant lives, your working day, how long the
  screen waits before showing the clock, how many tiles fit across the Home
  tab, whether every device tap asks first, and the port the panel connects to
- **Features** — an on/off switch for each feature
- **Updates** — whether a newer Wony is waiting. It never installs one; that is
  `git pull` and `./wony.sh setup`, run by you.

Passwords and keys are not on the screen. They live in `.env`, are added with
`./wony.sh setup configure`, and never go anywhere else.

These switches start **off**, so nothing surprising can happen by accident. Turn them
on under **Settings → What Wony may do on its own**:

| Switch                           | Allows                                                                   |
| -------------------------------- | ------------------------------------------------------------------------ |
| Power off this device            | Switching the device off or restarting it from the screen                |
| Change my mailbox                | Sending, replying to and deleting email. Off, Wony saves a draft instead |
| Change my calendar and send invitations | Creating, changing and deleting events, and inviting people       |
| Change my Outlook mailbox        | The same for Outlook or Hotmail mail                                     |
| Change my Outlook calendar and send invitations | The same for your Microsoft calendar                      |
| Change my Drive files            | Creating Google Docs, adding to Docs and Sheets                          |
| Change my OneDrive files         | Creating Word documents, adding to Excel sheets                          |
| Change my tasks, Change my To Do tasks | Adding, ticking off, changing and deleting tasks                   |
| Unlock doors and open the garage | Unlocking doors, opening the garage, disarming alarms                    |
| Speak up on its own              | Speaking up about a drive nearly full, the device running hot, a meeting about to start, when to leave for it, or important mail |
| Learn about me on its own        | Keeping facts it works out from your own conversations, and how you write from your sent mail |

**Speaking up on its own** says it in Wony's own words rather than a canned
alert. It mentions each email once; the email stays unread in Gmail. Ask _"what
do you watch for"_ to see the list, or _"stop watching my inbox"_ to switch the
mail watcher off. A meeting about to start comes with who is coming, what you
last wrote to them and anything on your lists with its name on it; say _"stop
the meeting reminders"_ to silence that watcher alone. With Maps on, it also says
when to set off for an event that has a location, using your usual way of getting
around (_"stop the time to leave reminders"_ turns that one off). _"Watch my inbox"_ widens
the mail watcher from important mail to all new mail, and _"watch my calendar"_
adds events newly put on it to the list, whatever that switch says. What you
turn on or off is remembered.

Temperatures follow the device's region; say _"remember I prefer Fahrenheit"_ to
change that. Claude and Gemini always use their fastest model.

**Learning about you** keeps the things you mention in passing — the dog's name,
that you cycle to work — instead of only what you say "remember that" about.
With Gmail or Outlook on it also reads your sent mail once a week to describe how you
write, so a drafted reply sounds like you. Ask _"what do you know about me"_ to
see everything it kept; the ones it worked out for itself say so, and _"forget
that"_ throws one away. _"What's going on with Anna"_ gathers what you told it
about her, your recent mail and meetings with her, and past chats that name her.

Separately from those switches, anything that changes something you care about —
sending or deleting mail, changing your calendar, powering the device down — is
read back to you first and only happens once you say yes. Tapping it on a screen
gives you a confirm dialog; asking for it in words means Wony tells you what it
is about to do and waits for an answer — a plain _"yes"_ or _"no"_ is enough.
Small changes — a light, a list, a playlist, setting or cancelling a timer — just
happen; _"undo"_ takes back the last one from the past 15 minutes. (The timer
tile on the panel still asks before it cancels: a tap has no _"undo"_ beside it.)

## Connecting your services

### Weather and everyday basics

Always on, with nothing to set up: the weather for the next five days with the
chance of rain, the time and date, sums and unit conversions, and power off or
restart (off until you allow it). The weather needs no account and no key: the
data is by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), free for
personal use.

### Looking things up

Tick **Web search and page reading** in setup and Wony can search the web and read
the page at an address you give it, from Telegram or `./wony.sh text`. Nothing else
is needed; with a [Tavily](https://tavily.com) key in `.env` (`TAVILY_API_KEY`) the
results are better. Clicking through pages for you is in the PC version only.

### Gmail, Calendar, Drive and Tasks

They share **one sign-in per account**, and Wony asks Google only for what your
switches allow: read-only until "Change my mailbox", "Change my calendar",
"Change my Drive files" or "Change my tasks" is on, which then asks Google once
more.

1. In [Google Cloud Console](https://console.cloud.google.com/), enable the APIs
   for the features you use (Gmail, Calendar, Drive, Docs, Sheets, Tasks), set the OAuth consent screen to **External**, press
   **Publish app** so it is **In production**, and create an OAuth client of
   type **Desktop**. You do not need to get it verified.
2. Download the JSON. Setup offers the one it finds in your Downloads folder, or
   takes the path — it files it away and opens a browser for consent

Google will say it **hasn't verified this app** — it is your own app: tap
**Advanced**, then continue.

Want a second mailbox? Tap the **gear**, then **Accounts**, and add one. Give it
a short name — "work", "personal" — and a browser opens for you to sign in with
Google. Add as many as you like; the one marked with a star is the one Wony uses
when you don't say which.

Signing in happens on the panel itself: a browser window opens over it, with an
on-screen keyboard, and closes by itself when you are done. (Wony does not keep a
browser running; Google does not allow sign-in inside an app, so it is opened
only for this.) Or sign in on another computer and copy the `credentials/` folder
across afterwards.

Because the app is published, you sign in **once per account** and it lasts. If
Google ever signs Wony out (you removed its access in your Google account, say),
Wony tells you once and the Accounts screen shows **Sign in again**. If you set
the app up in **Testing** earlier, publish it and sign in once more: a sign-in
made in Testing still ends after 7 days.

### Outlook, To Do and OneDrive

**Outlook mail**, **Outlook Calendar**, **Microsoft To Do** and **OneDrive** are
the Microsoft twins of Gmail, Calendar, Tasks and Drive, with one sign-in per
Microsoft account (a personal Outlook.com, Hotmail
or Live account, or one from work or school). They find and read, and write only
behind their own "Change my …" switch. Wony asks Microsoft only for what your
switches allow. They are new, so expect the odd rough edge; when Microsoft
refuses something, Wony says what Microsoft answered.

1. Tick them in setup, or switch them on under **Settings → Features**.
2. Tap the **gear**, then **Accounts**, then **Add account** → **Microsoft**. A
   browser window opens over the panel, with an on-screen keyboard, for you to
   sign in. Nothing to create or download first.
3. Switching on a "Change my …" switch afterwards asks Microsoft once more.

Ask _"any new Outlook mail"_, _"what's on my Outlook calendar tomorrow"_, _"am
I free at 3"_ (that looks at every calendar you connected, Google and Outlook),
_"what's on my To Do list"_ or _"find my budget file on OneDrive"_. Wony can
create a new Word document or add rows to an Excel workbook in OneDrive; it
cannot change a Word file that already exists. Files are found and read, not
sent from or saved to the device.

Microsoft cannot take a permission back from an app once you gave it, so the
**Change my …** switches are what stops Wony writing. To remove Wony's access
completely, go to account.microsoft.com → Privacy → Apps and services.

A work or school account whose organisation blocks unfamiliar apps needs its
own app registration: put its ID in `.env` as `MICROSOFT_CLIENT_ID`.

### Maps and places

Works with no setup, free, through OpenStreetMap: places near you, addresses,
travel times by car, bike or on foot, and map links. "Near me" uses the home
address in Settings, or a guess from the internet connection. A Google Maps key
adds ratings, opening hours, live traffic and public transport; it needs a Google
Cloud billing account, and Wony counts its requests and goes back to
OpenStreetMap before the free monthly allowance runs out. Setup explains the
steps and checks the key. **How you usually get around** is under Settings →
This device.

### Spotify

1. Create an app at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard)
2. Set the Redirect URI to `http://127.0.0.1:8888/callback`
3. Paste the client ID and secret when setup asks — it opens a browser once to
   connect your account (on the panel, with a keyboard, like the Google sign-in)

You get a music screen with cover art, play controls and volume. Music starts
on the Pi itself when raspotify (below) is installed, otherwise on whichever
Spotify device is playing. To use another, tap it on the music screen or choose
**Play Spotify on** under Settings → This device. The choice is yours alone: the
assistant cannot see or change it.

To play the music on the Pi itself, install
[raspotify](https://dtcooper.github.io/raspotify/); it shows up in Spotify
under the Pi's name:

```bash
sudo apt-get -y install curl && curl -sL https://dtcooper.github.io/raspotify/install.sh | sh
```

Needs Spotify Premium. Raspotify is made by someone else and is intended for
personal use only.

### Home Assistant

Controls whatever Home Assistant controls — lights, switches, blinds,
thermostats, media players, vacuums, locks, scenes — by name or by room,
including devices added through HACS. Try "dim the bedroom lamp to 30", "close
the blinds", "is the garage open", "start the vacuum", "set the suction to
turbo", "turn all the lights off".

A room or a device type has to be named before Wony will change a whole set of
things at once, and anything you have hidden in Home Assistant stays hidden
here.

1. In Home Assistant: your profile → **Security** → **Long-lived access tokens**
   → _Create token_
2. Paste it when setup asks, along with the address you open Home Assistant at.
   Setup checks both before saving them.

The **Smart home** tab then shows your devices as a map and a list. Doors,
garages and alarms are shown but stay locked until you turn on **Unlock doors
and open the garage** in Settings.

### Telegram — Wony on your phone

Message Wony from anywhere, and get timers and reminders on your phone. The Pi
is always on, so this works when your PC is off.

1. In Telegram, message **@BotFather**, send `/newbot`, and follow the questions.
   It gives you a token.
2. Switch **Telegram** on under **Settings → Features**, run
   `./wony.sh setup configure` and paste the token when it asks, then restart
   Wony: `systemctl --user restart wony`.
3. Open **Settings → Telegram** on the screen: under **Paired chat** Wony shows
   what to send, like `/start 123456`. Send that to your new bot. The same line
   is in the bell. That chat is now the only one Wony answers; anyone else is
   ignored.

Then write to it the way you would type in `./wony.sh text`: lists, timers, the
weather, routines, _"is the garage open"_. It keeps answering while the screen
sleeps. A message that asks for something risky ("delete that email") gets the
same question it would anywhere else — reply _yes_.

While it is working on something long, the chat shows "typing…", and _stop_
calls it off.

It works the other way round too. Tell Wony _"send this to my phone"_ and its
last answer or alert arrives in the chat word for word. Name something else —
_"send the shopping list to my phone"_, _"send the details of my 3pm
meeting"_ — and Wony looks it up and sends that.

What it can't do:

- **Text, photos and documents.** Send a photo or a PDF and Wony reads it (with
  a caption as the question). Voice notes get a reply saying they can't be heard.
- **One bot per Wony.** Already use Telegram with Wony on a PC? Make a second
  bot for the Pi; one bot can only be read by one Wony at a time.
- Messages sent while Wony is off (a power cut, an update) wait up to a day;
  ones older than 10 minutes when it comes back are not acted on, and Wony
  tells you so — send them again.
- Google and Microsoft sign-in only work at the screen.
- Telegram can read the conversation: bot chats are not end-to-end encrypted.
  Think twice before asking it to read out an email you would not want Telegram
  to see.
- The code stays the same, restarts included, until a chat uses it, so you can't
  miss it. Too many wrong guesses retire it: restart Wony for a new one. To pair
  another chat, clear **Paired chat** in Settings.

### Harder questions

If you have both a Claude and a Gemini key, or just one of them, **Harder
questions** (Settings → AI) lets Wony offer to ask Claude's Sonnet or Gemini's
Pro instead of its everyday model — one step up, never beyond that. It always
asks first, says who it would ask and that your question and what it just looked
up for it will be sent, and does nothing until you say yes. The answer is shown
exactly as it came, and it costs more than everyday answers, which is why it
never happens by itself. Without a key there is nothing to choose and Wony never
offers it. Email and calendar contents are not sent while **Keep my email and
calendar from the AI** is on.

### Ollama, for a local AI

No key, and nothing leaves your own network. Ollama can run **on this Pi** or on
another machine of yours.

On this Pi:

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull llama3.2:3b
```

A Pi can only run small models, so replies are slower and less capable than
Claude or Gemini. The model has to fit in the Pi's memory beside Wony and the
panel: a Pi with 2 GB cannot run a useful one, and a 3 billion parameter model is
the realistic size. Pick one that supports **tools** (the label on
[ollama.com/library](https://ollama.com/library)); Wony needs them to run its jobs.

On another machine, start it there with `OLLAMA_HOST=0.0.0.0 ollama serve` and
give its address (like `192.168.1.20`) to `./wony.sh setup configure`, which
keeps it as `OLLAMA_HOST` in `.env`.

Choose **Ollama** in setup, or under **Settings → AI** and type the model's name.
`./wony.sh doctor` says whether the server answers and has the model. A small
model is usually fine at choosing what to do and weaker at a hard question: if you
also have a Claude or a Gemini key, [Harder questions](#harder-questions) can hand
those over, only after you say yes.

### Long-term memory

Lets Wony search everything it has been told by meaning rather than by keyword.
No key needed — tick it during setup. Uses about 120 MB of memory, so leave it
out if the device is short on it.

## Privacy

Conversations, remembered facts, lists, reminders, watches, automations, errands and the Smart home map (the
picture, shrunk and stripped of its camera data and location, and where your
devices sit on it) live in `wony.db` in this folder. The panel has no button to clear it. To start clean, stop Wony and delete
`wony.db`, `cache.json` (the Spotify sign-in) and the files in `logs/`; they are
made again on the next start. Your API keys and Google and Microsoft sign-ins are separate:
delete those by hand (`.env`, `credentials/`).

What leaves the device, and only when a feature you set up needs it:

| Goes to                       | What                                                        |
| ----------------------------- | ----------------------------------------------------------- |
| Your AI service               | Your requests, recent turns, remembered facts and whatever it reads to answer (mail, calendar entries). Not mail or calendar contents while **Keep my email and calendar from the AI** is on |
| Open-Meteo                    | A city name or coordinates, for the weather                 |
| DuckDuckGo, or Tavily with a key | Your search terms                                        |
| A web page you ask Wony to read or watch | Its address, each time Wony reads it              |
| OpenStreetMap                 | Place and route searches, and with **Speak up on its own** the locations of coming calendar events |
| Google Maps (only with a key) | Place and route searches, instead of OpenStreetMap          |
| ipinfo.io                     | Only to guess your city when no home address is set in Settings |
| Google (Gmail, Calendar, Drive, Tasks) | What the feature needs, once signed in             |
| Microsoft (Outlook, To Do, OneDrive) | What the feature needs, once signed in               |
| The AI you picked for Harder questions | Your question and what Wony looked up for it, only after you say yes, each time |
| Spotify, Home Assistant       | Playback and device commands                                |
| Telegram                      | Your messages, Wony's replies, and reminders sent to your chat, once you pair one |

No telemetry. Keys and `appid=`/`key=`/`token=` values are removed from the logs.

### Keeping email and calendar from the AI

Turn on **Keep my email and calendar from the AI** (Settings → AI) and Wony still
finds your mail and events, but shows them to you exactly as they are. Your AI
service never sees what is in them: not in the answer, the chat history, the
alerts about new mail or what Wony learns about you. It still sees what you asked
for, like _"read my last email from Anna"_.

What you give up: Wony can't summarise an email, answer questions about one or
turn it into an event, and _"what's going on with Anna"_ leaves out your mail and
meetings with them. Mail and events read before you switched it on stay in earlier
conversations until you delete `wony.db`. With Ollama you don't need it unless you also use
**Harder questions**: nothing leaves your own network anyway.

## If something goes wrong

Start here — it checks everything and tells you exactly what to fix:

```bash
./wony.sh doctor
```

The same checklist is there when you type "check setup" in `./wony.sh text`.

| Problem                                    | Fix                                                                    |
| ------------------------------------------ | ---------------------------------------------------------------------- |
| `./wony.sh panel` says Qt is not installed | `./wony.sh doctor` names the missing packages; run its `sudo apt-get install` line |
| The panel says "Starting Wony…" and stays  | The assistant is not running: `systemctl --user status wony`           |
| "No AI service is set up yet"              | Add a key with `./wony.sh setup configure`, then try again             |
| The screen stays lit after Sleep           | `sudo apt install wlopm`, then check with `./wony.sh doctor`           |
| The map says it could not show the picture | `./wony.sh doctor` names the missing package (`qt6-image-formats-plugins`) |
| Nothing happens after a reboot             | Run `./wony.sh autostart install` again                                |
| The panel never appears at boot            | `sudo systemctl status wony-panel` and `journalctl -u wony-panel -b`   |
| The display is the wrong way up            | Set it in Raspberry Pi Screen Configuration, then reboot               |
| Taps land in the wrong place after rotating the display | See [Taps land in the wrong place](#taps-land-in-the-wrong-place) |
| I want my desktop back                     | `./wony.sh autostart uninstall`, then reboot                           |
| "Wony is already running"                  | Only one runs at a time: `systemctl --user stop wony`                  |
| Telegram: "Another program is already collecting this bot's messages" | Each Wony needs its own bot: make another with @BotFather |
| Something else                             | `journalctl --user -u wony -f` shows what it is doing                  |

### Taps land in the wrong place

You rotated the display (landscape on a screen that is portrait by nature, say)
and the picture follows, but a tap acts where the button would be in the old
orientation. The picture and the touch layer are rotated separately. Rotating in
Raspberry Pi **Screen Configuration** does both, and Wony reuses the touch settings
that leaves in `~/.config/labwc/rc.xml`, so rotate there, then:

```bash
sudo systemctl restart wony-panel
```

If taps are still off, tell the touch layer about the rotation yourself. Add this
to `~/.config/labwc/rc.xml` (create the file with a `<labwc_config>` wrapper if it is
not there), using the matrix for the rotation you chose, and restart as above:

```xml
<labwc_config>
  <libinput>
    <device category="touch">
      <calibrationMatrix>0 -1 1 1 0 0</calibrationMatrix>
    </device>
  </libinput>
</labwc_config>
```

| Screen turned | Matrix            |
| ------------- | ----------------- |
| 90°           | `0 -1 1 1 0 0`    |
| 180°          | `-1 0 1 0 -1 1`   |
| 270°          | `0 1 0 -1 0 1`    |

If the taps are mirrored rather than correct, try the other of the 90° and 270°
rows. `libinput list-devices` names your touch device.

Logs are also kept in the `logs/` folder, and tidied up automatically.

Changing Wony itself? See [developers.md](developers.md).
