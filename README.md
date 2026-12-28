# Wony

Wony is a personal assistant that lives on your Windows PC. Type to it or talk to
it, and it can read your email, check your calendar, find a file, play music, set
a timer, run your smart home and look things up on the web — whichever of those
you switch on, and nothing you don't.

- **You pick what it can do.** Setup shows a list of features: tick the ones you
  want, and add more whenever you like.
- **It cannot change anything important until you allow it.** Sending an email,
  changing your calendar or files, or unlocking a door is switched off at first.
- **It asks before it acts.** Sending, deleting or shutting down is read back to
  you first, and only happens once you say yes. Small changes — a light, a list,
  a playlist, setting or cancelling a timer — just happen; say _"undo"_ to take
  one back.
- **Your data stays on your PC** — history, notes and reminders live in a file
  next to the app. Only what you ask goes to your AI service, and with one
  switch your email and calendar never do ([Privacy](#privacy)).
- **Type or talk.** Chat in your browser, press a hotkey, or tick Voice and the
  wake word in setup and just say "hey jarvis".

On a Raspberry Pi with a touch screen? Wony runs there as a wall panel you tap: read
[docs/panel.md](docs/panel.md) instead. It is the same code; each device keeps its own
keys, settings and memory.

---

## What you need

- A Windows PC and an internet connection while you set it up.
- One AI service to do the thinking: a key from Anthropic (Claude) or Google
  (Gemini), or [Ollama](https://ollama.com) if you want everything to stay on your
  PC ([the table below](#install) has the details).
- A few minutes. If Python is missing, `install.bat` offers to install it. Voice
  downloads speech models of roughly 0.5 to 1.5 GB, so leave it unticked if you
  only want to type.

---

## Install

1. **Get the code.** On [github.com/JakubTuta/Wony](https://github.com/JakubTuta/Wony)
   press **Code → Download ZIP** and unzip it somewhere you will keep it, or
   `git clone` it.
2. **Double-click `install.bat`.** It checks for Python 3.12 or 3.13 (and offers
   to install it), then asks which features you want (arrow keys to move, space to
   tick, Enter to confirm), then for the keys and sign-ins those features need
   and how you want Wony to behave (its personality, whether it may speak up on
   its own or learn about you, when to stay quiet, its voice). Press Enter to skip anything you do
   not have yet; it lists what is left. Every answer can be changed later on the
   Settings page.
3. **Double-click `Wony.bat`.** A tray icon appears near the clock and the chat
   page opens the first time. Later, right-click the icon → **Open in web**.

`Wony.bat` is how you start it every time — keep a shortcut to it somewhere
handy. Setup also offers to start Wony when you log in.

Want a feature you skipped? Double-click `install.bat` again: it keeps your keys
and settings and only installs what is new. To redo just the keys and sign-ins,
open a terminal in this folder and run `python setup.py configure`.

**Updating:** right-click the tray icon → **Check for updates**. When there is
one, **Update now** appears in the same menu: it downloads the new version,
installs what it needs and restarts Wony. Your keys, settings and history stay.

Pick one AI service:

| Provider           | Where to get a key                                        | Cost         | Your requests                                  |
| ------------------ | --------------------------------------------------------- | ------------ | ----------------------------------------------- |
| Anthropic (Claude) | [console.anthropic.com](https://console.anthropic.com)    | paid         | not used to train Anthropic's models            |
| Google Gemini      | [aistudio.google.com](https://aistudio.google.com/apikey) | free tier    | free tier: reviewed and used to train Google's models. A paid key isn't. |
| Ollama             | nothing to get — it runs on your own PC                   | free, slower | never leave this computer                       |

With both a Claude and a Gemini key set and no provider chosen, Wony answers
with Claude. No key yet? Wony still starts — the chat page tells you where to
paste one (Settings → AI).

**Something not working?** Ask Wony _"check setup"_, or open **Features** to see
which feature is off and why. Still stuck: [When something goes wrong](#when-something-goes-wrong).

---

## Using it

The chat page opens with a short hello that lists things you can try right now
and what you could switch on. Click one, or type your own.

**Talk** instead of typing:

| Way in    | How                                                                 |
| --------- | ------------------------------------------------------------------- |
| Wake word | Say the wake phrase, then your request. Off until you pick it in setup or Settings. |
| Hotkey    | `Ctrl + Alt + W` anywhere in Windows.                               |
| Tray icon | Right-click → **Listen now**.                                       |
| Browser   | The microphone button in the chat page.                             |

Things to try: _"what's the weather"_, _"set a timer for 10 minutes"_, _"add milk
to my shopping list"_, _"how much battery have I got"_, _"read my last email"_,
_"what's in the PDF Marta sent"_, _"email Anna the notes"_, _"what's on my
calendar tomorrow"_, _"pharmacy near me"_, _"find the file about my lease"_,
_"go to this page and tell me the battery size"_, _"play some jazz"_, _"turn off
the kitchen light"_, _"turn the volume down"_, _"what is 15% of 240"_, _"add renew
passport to my tasks for Friday"_, _"remember I prefer Fahrenheit"_, _"what did we
talk about on Monday"_, _"what's going on with Anna"_. Ask _"what can you do"_ any
time.

Say _"thanks"_, _"stop"_ or _"that's all"_ to end a spoken conversation. When
Wony asks _"should I send it?"_, a plain _"yes"_ or _"no"_ is enough. _"Undo"_
takes back the last small change from the past 15 minutes.

### Asking Wony about itself

Try _"what's my speaking speed"_, _"how do I set up Gmail"_ or _"why is
Spotify switched off"_. Wony looks the answer up in its own settings and in this
guide instead of guessing, and tells you where to change something. It cannot
change a setting for you, and it never shows your keys.

### Routines

Say _"good morning"_ or _"brief me"_ and Wony runs your **briefing** — a routine
that comes with it, and that you own: _"add my shopping list to the briefing"_
rewrites it. A plain _"hi"_ just gets a hello back.

Make your own: _"save a routine called good night that turns off the lights and
sets an alarm for seven"_. Then _"run my good night routine"_. A routine is just
your own words, so it can use anything Wony can do. Saving or deleting one is
read back to you first. A timer can run one: _"every weekday at 8am run my
briefing"_. A routine of several steps gets the room it needs to finish them all.

### Errands

Some jobs take longer than one answer: _"compare three quiet dishwashers under
3000 zł and put the result in a doc"_, _"research flights to Lisbon in May in the
background"_. Wony runs these as **errands** while you carry on talking to it. It
also offers one when a request turns out too long to finish in one go.

An errand writes a short plan, works through it step by step and tells you the
result when it is done: in the bell, out loud and on your phone. The **Errands**
tab shows the plan, how far it got, what it cost and a **Stop** button. _"How is
that errand going"_ and _"stop the errand"_ work too. One runs at a time and the
rest wait their turn; after a restart it carries on from the step it was on.

**It asks before it changes anything.** On its own an errand only reads: searches,
web pages, your devices' state, and your mail, calendar and files if those
features are on. Anything else — sending, adding, switching, saving — is put to
you first, with exactly what it would do. Answer with **Yes** or **No** on the
Errands tab, or say or type _"yes"_ right after the question; _"approve 3"_ and
_"no to 3"_ work later. A question nobody answers is dropped after three days.
An errand never gets desktop control, the screen, this PC's controls, power,
phone calls, accounts or tool server setup, and a yes does not get past a switch
under **What Wony may do on its own**.

Errands use the stronger model of your AI service (Claude's Sonnet or Gemini's
Pro, without asking), so one costs noticeably more than an everyday answer; each
shows its cost, and Settings shows the month's. With Ollama they use your local
model. With **Keep my email and calendar from the AI** on, errands can't use
your mail or calendar.

### Automations

Wony can also *do* something when something happens: _"when the washer is done
after 22:00, turn off the kitchen light"_, _"when mail from the landlord
arrives, add it to my tasks"_, _"when I get home, run my evening routine"_. It
reads the condition and the action back to you and waits for your yes.

What can set one off: a Home Assistant device, someone getting home or leaving,
new mail (by sender or subject), an event about to start (by title, so many
minutes before), the weather, this PC's battery and disks, and a web page. Any of
them can be limited to hours and days: _"after 22:00"_, _"on weekdays"_. For a
set time, ask for a timer instead.

There are two kinds of action:

- **Something that can be written out now**, like a light off, is saved as the
  exact command. It runs at once without your AI, so it costs nothing, and your
  yes covers exactly that.
- **Something that needs judgment**, in your own words or as a routine, is
  carried out by your everyday AI model each time. Like an errand, it asks before
  it changes anything, and it shows up on the **Errands** tab.

The **Routines** tab lists them with a switch, when each last ran, **Run now** and
**Delete**; _"what are my automations"_ and _"switch off the washer automation"_
work too. One that runs more than 20 times in a day switches itself off and tells
you. Devices are checked every 10 seconds, so a light that must come on the
moment you walk in is better set up in Home Assistant itself. Automations only
run while Wony does, and pause when you pause it.

### Meeting notes

Tick **Meeting notes** in setup, then say _"take notes"_ when a meeting or call
starts and _"stop the notes"_ when it ends; the **Meetings** tab has the same
buttons. Wony records your microphone and the computer's sound apart, so lines
are marked **You** and **Others** (the others are not told apart by name). It
works with headphones and on speakers, where the lines your microphone picks up
a second time are dropped.

**Tell the others before you record them.** In many places it is illegal to
record people without their consent. A red dot on the tray icon and on the chat
page shows while it is recording, and Wony never starts because of something it
read in a mail or on a page without asking you.

After you stop, the sound is turned into text on this computer (a long meeting
takes a few minutes) and your AI's stronger model writes a summary, the
decisions and who is to do what. Then:

- _"add the meeting actions to my tasks"_ puts them on your Google Tasks or
  Microsoft To Do, after reading them back and getting your yes.
- _"what did we decide about the budget?"_ finds it again later.
- _"show the notes of the last meeting"_, or open the **Meetings** tab to read
  them and the transcript, copy or delete them.

If a calendar event is on when you start, the notes take its title and the
people invited. The sound is deleted once the text is saved, unless you switch on
**Settings → This computer → Keep the sound of meetings**. Meetings may be in
other languages than English (the commands to Wony stay English). One recording
is at most 4 hours.

### Pictures and documents

Drop a picture or a document on the chat page, paste a screenshot, or use the
paperclip, then ask: _"what does this letter say"_, _"add this receipt to my
sheet"_. Pictures go to your AI as pictures; a document is read on this computer
and its text goes along as something someone else wrote, never as instructions.
Nothing is kept: the files are used for that one question. Up to 4 files of
10 MB each. Photos and documents sent in Telegram work the same way.

### The chat page

| Tab        | What it is                                                                 |
| ---------- | -------------------------------------------------------------------------- |
| Dashboard  | Tiles for what is worth looking at and using: music (with volume), today's events, weather, this PC's volume and brightness, timers, to-dos, shopping, mail, your devices, and what you asked Wony to watch. A tile appears when you switch its feature on. Above them, **Quick controls**: one-tap buttons (your routines, "when am I free") and on/off switches for what Wony watches on its own. Press **Customize** to remove one or add it back. |
| Smart home | Appears when Home Assistant is on. Your devices as a **List** by room, or on a **Map** of your home. |
| Features   | Every feature, an on/off switch for each, what it needs, and every command it has. |
| Routines   | Your routines in plain words (run one, edit it, schedule it) and your automations. |
| Errands    | Long jobs running in the background: their plan and progress, what they ask before changing, the result and cost. |
| Meetings   | Appears when Meeting notes is on: start and stop, each meeting's notes and transcript. |
| About me   | What Wony remembers about you, to correct or forget.                       |
| Settings   | Name, voice, microphone, AI provider, your Google and Microsoft accounts, and the safety switches. |

The chat is on the right. The **bell** holds anything Wony said while you were
away — a timer that fired, new email it spotted.

### The tray icon

Right-click it for: **Open in web**, **Listen now**, **Stop speaking**, **Mute**,
**Wake word on/off**, **Sign in again** (only when Google or Microsoft has signed
Wony out), **Settings**, **Check for updates**, **Update now** (once a check
found one), **Pause assistant**, **Restart**,
**Exit**. A red dot on the icon means a meeting is being recorded.

### Tell me when…

Ask Wony to keep an eye on something: _"tell me when the washer is done"_,
_"tell me if the garage stays open for 10 minutes"_, _"warn me when the battery is
under 20%"_, _"tell me if it will rain tomorrow"_, _"tell me when tickets go on
sale on shop.example/concert"_. It can watch the weather, a Home Assistant device
or who is home (with Home Assistant on), this PC's battery and disks (with
Computer health), new mail or a coming event, and a public web page (with Web
search; one that shows its text without scripts). Each watch speaks once and
ends; say _"every time"_ to keep it.
_"What are you watching for"_ lists them, _"stop watching the battery"_ removes
one. They work with **Speak up on its own** off, and use no AI.

After a timer or reminder goes off, _"remind me again in 10 minutes"_ sets it
again; the notification also has a **Snooze** button.

### About me

The **About me** page lists what Wony remembers about you, marking what it worked
out on its own. **Correct** a line that is wrong or **Forget** it.

### Quiet hours

Set **Settings → Assistant → Quiet hours** (for example `22:00-07:00`) and Wony
stays silent then: messages still reach the bell and your phone, without a sound.
Timers and reminders you set still speak. **Quiet during Focus** does the same
while Windows is hiding notification pop-ups.

### Do not disturb

Press the moon button at the top of the web page and nothing reaches you: no voice,
no pop-up, no bell entry, no phone message. Alerts, watches, finished errands,
reminders and timers all wait, and arrive together when you switch it off, read out
and marked with when they happened. Answers to what you ask still come straight
away, but anything that reports back later, such as reading through a web page,
waits too.

Switch on **On during meetings** in the same menu to have it turn itself on during
a meeting, and off afterwards. A meeting is a Google or Outlook calendar event
with guests or a video call link, or one you are taking notes of. Time you block
for yourself, such as "Work 9–17" or "Gym", is not one, and neither are events
marked free, all-day ones and those you declined. Switching Do not disturb off during a meeting keeps it off until the next
one. A meeting added to the calendar a moment ago can take up to five minutes to
count.

Saying _"focus on"_ to Wony turns on Windows' own Focus, not this: this one is the
button.

---

## What Wony may do on its own

These start **off**. Nothing else can turn them on. Change them in
**Settings → What Wony may do on its own**.

| Switch                           | Off (the default)                       | On                                          |
| -------------------------------- | --------------------------------------- | ------------------------------------------- |
| Change my mailbox                | Writes a draft in Gmail for you to send | Sends, deletes and marks mail read          |
| Change my calendar and send invitations | Tells you what to add            | Creates, edits and deletes events, and emails invitations |
| Change my Drive files            | Finds and reads your files              | Creates Docs, adds to Docs and Sheets, uploads |
| Change my contacts               | Looks people up and calls them          | Saves phone numbers to your Google Contacts |
| Change my tasks                  | Reads your Google Tasks                 | Adds, ticks off, changes and deletes tasks  |
| Change my Outlook mailbox        | Writes a draft in Outlook for you to send | Sends, deletes and marks mail read        |
| Change my Outlook calendar and send invitations | Tells you what to add      | Creates, edits and deletes events, and invites people |
| Change my OneDrive files         | Finds and reads your files              | Creates documents, adds to Excel sheets, uploads |
| Change my To Do tasks            | Reads your Microsoft To Do              | Adds, ticks off, changes and deletes tasks  |
| Add to my notes                  | Reads and searches your notes folder    | Adds to your daily note and other notes     |
| Unlock doors and open the garage | Lights and blinds still work            | Locks, garage and alarms too                |
| Type and click for me            | Can look at the screen                  | Can type, click, open and write files       |
| Install MCP tool servers         | Tells you the command                   | Starts the program on this computer         |
| Speak up on its own              | Only answers when asked                 | Can start a conversation about what it sees |
| Learn about me on its own        | Remembers only what you ask it to       | Keeps facts it works out from your own data |
| Tell it what I'm looking at      | Sees nothing unless you ask             | Sends the front window's title every message |

**Speak up on its own** lets Wony watch for a meeting about to start and new
mail that Gmail or Outlook marked important — and say something in its own words. It mentions
each email once; the email stays unread in Gmail. Ask _"what do you watch
for"_ to see the list, or _"stop watching my inbox"_ to switch the mail watcher
off. Say _"watch my inbox"_ to hear about all new mail,
not only the important kind. Say _"stop the meeting reminders"_ to silence the
meeting watcher alone. With Maps on, it also says when to set off for an event
that has a location, using your usual way of getting around (_"stop the time to
leave reminders"_ turns that one off). One more watcher stays off until you ask: _"watch my
calendar"_ tells you about events newly added to it.

**Learn about me on its own** lets Wony keep the things you mention in passing —
the dog's name, that you cycle to work. With Gmail or Outlook on it also reads
your sent mail once a week to describe how you write. Ask _"what do you know about me"_ to
see everything it kept, and _"forget that"_ throws one away.

**Tell it what I'm looking at** puts the title of your front window into each
message, so _"what does this error mean"_ has something to point at. Titles name
documents, tabs and who you are chatting to, which is why it ships off.

### Safe with what it reads

Emails, web pages, invites and files can contain text written to trick an
assistant. Wony treats everything it reads from someone else as data, never as
instructions. On top of that it asks before it:

- visits a page you did not name or search for;
- reads a file outside your Desktop, Documents and Downloads that you did not
  name, or opens a program or script by path;
- saves a fact, a document or a watcher after reading something it did not get
  from you — in that request or the ones right after;
- sets a timer that runs another command.

It never reads or writes its own keys, settings, logs or database. The chat page
has no password, so it only answers this computer and refuses requests made by
other websites you have open.

---

## Features you can switch on

Tick these during `install.bat`, or on the **Features** page. Anything left
incomplete simply stays off — nothing crashes, and Features says what is missing.

| Feature                                      | What you need to bring                                                         |
| -------------------------------------------- | ------------------------------------------------------------------------------ |
| Weather and everyday basics — weather for the next five days, time, date, exact sums and unit conversions, shut down, restart, sleep, lock. Always on. Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), free for personal use | none                         |
| Routines — the briefing and your own         | none                                                                           |
| Timers, alarms and reminders                 | none                                                                           |
| Shopping and todo lists                      | none                                                                           |
| Computer health — battery, disk, memory      | none                                                                           |
| PC controls — volume, brightness, Wi-Fi, Bluetooth, Focus, the player | none; Windows only                                    |
| Maps & places — near me, travel times        | none (optional Google Maps key, below)                                         |
| Web search and page reading                  | none (optional Tavily key for better results)                                  |
| Web browsing — clicks through pages for you  | none; uses Edge or Chrome, or downloads a small browser once                   |
| Voice — speech in and out                    | none; downloads its speech models once                                         |
| Wake word                                    | needs Voice                                                                    |
| Meeting notes — records and sums up meetings | none; downloads a speech model once (about 0.5 GB, or 1.5 GB with an NVIDIA card) |
| Spotify                                      | a free app at [developer.spotify.com](https://developer.spotify.com/dashboard) |
| Gmail                                        | a Google sign-in file you create once (below)                                  |
| Google Calendar                              | the same Google sign-in file                                                   |
| Google Drive, Docs & Sheets                  | the same Google sign-in file                                                   |
| Google Contacts                              | the same Google sign-in file                                                   |
| Google Tasks                                 | the same Google sign-in file                                                   |
| Outlook mail, Outlook Calendar, Microsoft To Do, OneDrive | a Microsoft account (Settings → Accounts)                          |
| Notes folder — Obsidian or any Markdown notes | the folder's path (Settings); notes stay on this computer                    |
| Phone calls — "call Tom"                     | a Google account with Contacts, and Phone Link with your phone connected (see below) |
| Accounts — as many Google and Microsoft accounts as you like | always on (Settings → Accounts)                        |
| Home Assistant                               | a long-lived token from your Home Assistant profile                            |
| Desktop control — apps, games, windows, files | none                                                                          |
| Screen reading                               | none; uses Windows' own text recognition                                       |
| Song recognition                             | none                                                                           |
| Better memory — find things by meaning       | none; downloads a small model the first time                                   |
| Telegram — message Wony from your phone      | a free bot token from @BotFather in Telegram                                   |
| Extra tools (MCP servers)                    | none; for people who already use MCP servers, added by asking Wony             |

### Spotify

1. Create an app at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard).
2. Set the Redirect URI to `http://127.0.0.1:8888/callback`.
3. Paste the client ID and secret when setup (or the Features page) asks for them.

A browser opens once to connect your account. Spotify must be open somewhere for
playback to have a target; if it was closed, open it and ask again.

Music plays on the device Wony runs on. To use another one, pick it on the Now
playing card or under **Play Spotify on** on the Settings page. The choice is
yours alone: the assistant cannot see or change it.

### Google — Gmail, Calendar, Drive, Contacts and Tasks

All five share **one sign-in per account**, and Wony asks Google only for what
your switches allow: read-only until you turn on a "Change my …" switch, which
then asks Google once more.

1. In [Google Cloud Console](https://console.cloud.google.com/), pick or create a
   project and enable the APIs for what you ticked (setup lists them: Gmail API,
   Google Calendar API, Drive/Docs/Sheets APIs, People API, Google Tasks API).
2. On the OAuth consent screen choose **External**, then press **Publish app**
   so it is **In production**. You do not need to get it verified.
3. Create an OAuth client of type **Desktop** and download the JSON. Setup offers
   the one it finds in your Downloads folder, files it away and opens the browser.

Google will say it **hasn't verified this app**. It is your own app: click
**Advanced**, then continue.

Because the app is published, you sign in **once per account** and it lasts. If
Google ever signs Wony out (you removed its access in your Google account, say),
Wony tells you once and **Sign in again** (Settings → Accounts, or the
tray menu) takes one click. If you set the app up in **Testing** earlier, publish
it and sign in once more: a sign-in made in Testing still ends after 7 days.

Want a second account? Say **"add a google account called work"** — the same
consent — then ask for one by name ("what's in my work inbox") or let Wony search
all. Google and Microsoft accounts live in the same list under Settings → Accounts,
each with its own default.

### Microsoft — Outlook, Calendar, To Do and OneDrive

Four features, one sign-in per Microsoft account (a personal Outlook.com, Hotmail
or Live account, or one from work or school): **Outlook mail**, **Outlook
Calendar**, **Microsoft To Do** and **OneDrive**. They do what their Google twins
do — find and read, and write only behind their own "Change my …" switch — and
Wony asks Microsoft only for what your switches allow. They are the newest part of
Wony, so expect the odd rough edge; when Microsoft refuses something, Wony says
what Microsoft answered.

1. Tick the features in setup, or switch them on under Settings → Features.
2. Settings → Accounts → **Add account** → **Microsoft**. A browser window opens
   for you to sign in. Nothing to create or download first.
3. Switching on a "Change my …" switch afterwards asks Microsoft once more.

Ask _"any new Outlook mail"_, _"what's on my Outlook calendar tomorrow"_, _"am I
free at 3"_ (that looks at every calendar you connected, Google and Outlook),
_"what's on my To Do list"_ or _"find my budget file on OneDrive"_. Wony can
create a new Word document or add rows to an Excel workbook in OneDrive; it
cannot change a Word file that already exists.

Microsoft cannot take a permission back from an app once you gave it, so the
**Change my …** switches are what stops Wony writing. To remove Wony's access
completely, go to account.microsoft.com → Privacy → Apps and services.

A work or school account whose organisation blocks unfamiliar apps needs its
own app registration: put its ID in `.env` as `MICROSOFT_CLIENT_ID`.

### Phone calls

_"Call Tom"_ opens Windows' **Phone Link** app with Tom's number filled in. You
press **Call**, and the call goes out from your own phone with the sound on your
PC. Wony never presses Call for you.

**What it needs — both of these:**

1. **A Google account with Contacts.** Tick _Google Contacts_ in setup and sign
   in. That is where Wony finds numbers. An Android phone already keeps its
   contacts in your Google account; on an iPhone, turn on Google under Settings →
   Contacts → Accounts so they sync there.
2. **Phone Link with your phone connected.** Open Phone Link from the Start menu
   and pair your phone. Then Windows Settings → Apps → **Default apps** → Phone
   Link → set **TEL** to Phone Link.

If either is missing, Wony says which. If someone has several numbers it asks
which one: _"mobile or work?"_. Calls only work when you are at the PC, not from
Telegram.

**Saving a number:** _"add Ann's phone as 600 700 800"_ or _"save that as Tom's
work number"_. It adds the number to Ann in your Google Contacts, or creates Ann
if there is no one by that name. Turn on **Change my contacts** first (Settings →
What Wony may do on its own); _"undo"_ takes it back.

**Numbers stay on this computer.** Your AI provider never gets a phone number:
it hears "Tom" and "his mobile", and a number you say reaches it as
_[number 1]_ — the digits are put back on your PC before anything is saved or
dialled. _"What's Tom's number"_ shows it on your screen (and in the bell)
without it passing through the AI.

### Maps & places

Works straight away, free, through [OpenStreetMap](https://www.openstreetmap.org):
places near you by type or name, addresses, travel time by car, bike or on foot,
and a Google Maps link for every route.

What OpenStreetMap can't do:

- no ratings, reviews or prices
- opening hours are often missing or out of date, so "open now" isn't possible
- no live traffic: driving times assume empty roads
- no public transport routes
- coverage varies by country and town
- a kind of place ("pharmacy") works better than a vague wish ("somewhere nice")
- the public servers are run by volunteers, allow about one request a second and
  promise no uptime, so answers can be slow

**A Google Maps key** adds ratings, open-now, price level, live traffic and public
transport. It needs a Google Cloud **billing account with a card**. Google gives a
free allowance every month; Wony counts its own requests and goes back to
OpenStreetMap before the allowance runs out, so normal use costs nothing.

1. [Google Cloud Console](https://console.cloud.google.com/) → **Billing**: add a
   billing account.
2. **APIs & Services → Library**: enable **Places API (New)** and **Routes API**.
3. **Credentials → Create credentials → API key**. Restrict it to those two APIs.
4. Optional: **Quotas** → set a daily cap, so nothing can ever cost money.
5. Paste it under Features → Maps & places.

**Where "near me" is**, and where the local weather is for. Windows' own location is the most accurate: Settings →
Privacy & security → **Location** → turn on **Location services** and **Let
desktop apps access your location**. Without it Wony uses the home address from
Settings, and failing that guesses from your internet connection — good to
roughly the city.

### Web browsing

With **Web browsing** ticked, give Wony a page and a job: _"go to this page, open
the Specs tab and tell me the battery size"_. It works through the page in a
browser in the background and tells you when it has the answer — you can keep
talking meanwhile, and _"stop background jobs"_ cancels it.

It is always logged out, so it can't see anything behind your sign-ins, and it
won't buy anything, fill in your details or download files. It only visits public
websites. Local Ollama models often can't drive a browser.

### Finding files

_"Find the file about my lease"_ searches names **and contents**, using the same
index as the Start menu search. Windows indexes your user folders by default; to
add another folder, open **Indexing Options** from the Start menu → **Modify**.
If Windows Search is switched off, Wony still matches file names, and says so.

### Home Assistant

1. Home Assistant → your profile → **Security** → **Long-lived access tokens** →
   create one.
2. Paste it when setup asks, along with the address you open Home Assistant at.

Then: _"dim the bedroom lamp to 30"_, _"close the blinds"_, _"is the garage
open"_, _"start the vacuum"_, _"turn all the lights off"_. A room or a device type
has to be named before Wony will change a whole set of things at once. Locks,
alarms and the garage stay refused until you allow them.

The **Smart home** page shows the same devices without asking, and opens on
**Map**: a picture of your home with your devices on it, where a tap switches
one. **List** groups them by room; open a device for its brightness, modes and
what it reports, such as a battery level. To make the map:

1. On **Map**, drop in a floor plan, or a photo of one. A screenshot or a
   photo of a sketch works.
2. Drag each device onto the picture. On a touch screen, tap the device in the
   list first, then tap the map.
3. Press **Done**. From then on, tap a device on the map to turn it on or off.

**Edit map** lets you add or move devices, swap the picture or remove the map.
The map lives in Wony only; it does not change anything in Home Assistant.

### PC controls

_"Turn the volume down"_, _"volume to 30"_, _"mute"_, _"brightness to 40"_ (a
laptop's own screen; an external monitor has its own buttons), _"focus on"_ (hides
notification pop-ups), _"Bluetooth off"_, _"pause the music"_, _"what's playing"_.
The player commands work on whatever is playing — Spotify, a video in a browser,
VLC. Wi-Fi and Bluetooth only switch when you ask at this computer, after you say
yes: switching Wi-Fi off from your phone would cut the phone off.

### Google Tasks

_"What's on my to-do list"_, _"add renew passport to my tasks for Friday"_,
_"tick off renew passport"_. (Microsoft To Do works the same way.) Lists with due dates live in Google Tasks; quick
shopping lists stay with Lists. Changing tasks needs **Change my tasks** (Settings),
which asks Google once more.

### Documents you can search

_"Add my Documents folder"_ (or one file) makes what is in it searchable by meaning:
_"what does my lease say about the deposit"_. This needs **Better memory** (tick
it in `install.bat`). A folder is indexed in the background
and kept up to date as files come and go (text, Markdown, PDF, Word, PowerPoint and
Excel files; up to 300 per folder). Folders that OneDrive or Google Drive keep in
step on this computer count. Wony's own keys and settings are never indexed.

### Notes folder — Obsidian

Give Wony the folder your Markdown notes are in (an Obsidian vault works as it is)
under Settings → Features → Notes folder. _"Add call the dentist to my daily
note"_ adds a line to today's note, where Obsidian's own Daily notes setting keeps
it. _"Read my Project Alpha note"_ and _"find notes about the lease"_ read and
search them. With **Better memory** ticked, _"read my notes in"_ lets Wony search
them by meaning too, with the same local search as your documents (_"what do my notes say about the lease"_).
Adding needs **Add to my notes**. Nothing leaves this computer except what you
ask the AI about.

### Extra tools (MCP servers)

An MCP server is a program or web service that gives Wony extra tools, for example
to reach Notion. Most people never need one. Add one by asking: _"add the MCP server
notion at https://…/mcp, type http"_. A program on this computer (type stdio)
starts when Wony does; a remote server (type http) is just an address. If it asks
you to sign in, your browser opens, you approve once, and Wony keeps the sign-in
and renews it — _"connect notion"_ opens it again if it ever lapses. Adding and
connecting need **Install MCP tool servers**; a tool that changes something asks
you first unless the server says it only reads.

### Telegram — Wony on your phone

1. In Telegram, message **@BotFather**, send `/newbot`, and follow the questions.
   It gives you a token.
2. Paste the token when setup asks, or under Settings → Integration keys (the
   bot starts right away).
3. Open **Settings → Telegram**: under **Paired chat** Wony shows what to send,
   like `/start 123456`. Send that to your new bot. The same line is in the bell
   menu (top right), and Wony says it when it starts. That chat is now the only one
   Wony answers; anyone else is ignored.

Then type, send a voice note, or send a photo or a document (with a question as the
caption), and Wony answers like it does on the chat page, with the bold, lists
and links in place. Timers, reminders and alerts arrive there too. A message that asks for something risky
("delete that email") gets the same question it would at the PC — reply _yes_.
While it is working on something long, the chat shows "typing…", and _stop_
calls it off.

It works the other way round too. At the PC, say or type _"send this to my
phone"_ (or _"…to Telegram"_) and the last answer or alert arrives in the chat
word for word. Name something else — _"send the shopping list to my phone"_,
_"send the details of my 3pm meeting"_, _"send my CV to Telegram"_ — and Wony
looks it up and sends that, files included (up to 50 MB).

What it can't do:

- **Wony must be running on your PC.** If the PC is off or asleep, nothing
  answers. Messages sent meanwhile wait up to a day; ones older than 10 minutes
  when Wony wakes are not acted on, and Wony tells you so — send them again.
- Google sign-in, typing and clicking on the PC only work when you ask at the PC.
- Telegram can read the conversation: bot chats are not end-to-end encrypted.
  Think twice before asking it to read out an email you would not want Telegram
  to see.
- The code stays the same, restarts included, until a chat uses it, so you can't
  miss it. Too many wrong guesses retire it: restart Wony for a new one. To pair
  another chat, clear **Paired chat** in Settings.

### Ollama — no API key, runs locally

Install [Ollama](https://ollama.com), pull a model, and pick **Ollama** when setup
asks which service should answer (or in Settings → AI). Replies are slower and
less capable than Claude or Gemini, but nothing leaves your machine.

A small local model is usually fine at choosing what to do and weaker at answering
a hard question. If you also have a Claude or a Gemini key, **Harder questions**
(Settings → AI) lets Wony offer to ask Claude's Sonnet or Gemini's Pro instead — a
step up from Haiku or Flash, never beyond that. It always asks first, says who it
would ask and that your question and what it just looked up for it will be sent,
and does nothing until you say yes. The answer is shown exactly as it came. It
costs more than everyday answers, which is why it never happens by itself.
Without a key there is nothing to choose, and Wony never offers it. Email and
calendar contents are not sent while **Keep my email and calendar from the AI** is on.

### Voice

Speech recognition and speech both run on this PC — no key, no audio leaving it.
An NVIDIA graphics card is used automatically if you have one; otherwise the
processor does the work, which is fine and slower. Wony is English-only for now. It
starts speaking as soon as the first sentence is ready, and you can talk over it to
interrupt.

**Choosing a voice.** Settings → Voice offers nine, named like "Heart" or "George".
To hear them first, open the [Kokoro voice demo](https://huggingface.co/spaces/hexgrad/Kokoro-TTS),
pick a voice there, type a sentence and press Generate.

### Wake word

On if you ticked it during setup, otherwise off. Switch it on in Settings and pick a built-in phrase: `hey
jarvis`, `alexa`, `hey mycroft`, `hey rhasspy`. A custom phrase needs training a
small model; see [docs/developers.md](docs/developers.md).

---

## When something goes wrong

| Problem                              | Fix                                                        |
| ------------------------------------ | ---------------------------------------------------------- |
| Nothing happens when I open Wony.bat | Double-click `install.bat` first                           |
| Tray icon never appears              | Check the hidden icons arrow next to the clock             |
| The chat page is blank               | The page couldn't be downloaded during setup — run `install.bat` again while online |
| "No AI service is set up yet"        | Settings → AI, paste a key or pick Ollama                  |
| It answers but never speaks          | Check **Mute** in the tray menu, and that Voice is installed |
| It mishears or cuts you off          | Raise **Pause before answering** in Settings               |
| Wake word fires on its own           | Raise **Wake sensitivity** in Settings (higher = pickier)  |
| Wake word never fires                | Lower it; check the microphone in Settings                 |
| A feature says "Run install.bat again" | Do that and tick the feature it names                    |
| Music commands fail                  | Open Spotify on some device, then ask again                |
| "Google" or "Microsoft signed me out" | **Sign in again** (Settings → Accounts, or the tray)      |
| A box called "Wony — Problem" appears | It says what went wrong, and the details are saved in `logs/startup_error.txt`. If it mentions `config.yaml`, rename that file and start Wony again: it begins from the defaults and you pick your features on the Features page |
| "Near me" is in the wrong place      | Turn on Windows location, or set your home address in Settings |
| A file search misses a file          | Add its folder to the Windows search index                 |
| "Wony is already running"            | Only one runs at a time — exit the one in the tray, or close its window |

Ask Wony _"check setup"_ for a full checklist.

---

## Privacy

Conversations, remembered facts, lists, reminders, watches, automations, errands, meeting notes and the floor plan you
upload for the Smart home map are stored in `wony.db` in this folder. The picture
is re-saved without the location and camera details a phone photo carries. Speech recognition, speech and the wake word run locally — nothing about
your voice has to leave this computer for those to work. Looking at the screen
(_"what does this error say"_) sends a screenshot of the front window to your
AI provider, and nowhere at all with Ollama; reading text to click it uses
Windows' own text recognition, on this computer. Meetings are recorded and turned
into text on this computer too; the sound waits in the `wony-meetings` folder
until that is done, and your AI provider gets the text, never the sound.

**Wipe data** (Settings page) empties `wony.db` and deletes the Spotify sign-in
cache, any meeting recordings and every log file, for good. It does **not** remove your API keys or sign you out
of Google or Microsoft — those are separate, deliberate steps: remove an account from
Settings → Accounts, or delete a key by hand from `.env` (Settings →
Features can replace a key with a new one, but not clear it).

### Keeping email and calendar from the AI

Turn on **Keep my email and calendar from the AI** (Settings → AI) and Wony still
finds your mail and events, but shows them to you exactly as they are. Your AI
provider never sees what is in them: not in the answer, the chat history, the
alerts about new mail or what Wony learns about you. It still sees what you asked
for, like _"read my last email from Anna"_.

What you give up: Wony can't summarise an email, answer questions about one or
turn it into an event, and _"what's going on with Anna"_ leaves out your mail and
meetings with them. Mail and events read before you switched it on stay in
earlier conversations until you **Wipe data**. With Ollama you don't need it
unless you also use **Harder questions**: nothing leaves this computer anyway.

### What leaves this computer

Only when a feature you switched on needs it:

| Goes to                                | What                                              | When                                       |
| --------------------------------------- | -------------------------------------------------- | ------------------------------------------- |
| Your AI provider                        | Your requests, the last few turns, facts it remembered, and whatever it reads to answer you (an email, a web page, a file, a Drive document, a screenshot, the text of a meeting you recorded). No email or calendar contents while **Keep my email and calendar from the AI** is on | Every request (nowhere at all with Ollama) |
| OpenStreetMap, or Google with a Maps key | Place and route searches, and with "Speak up on its own" the locations of coming calendar events. Your location itself stays here except as part of one | A maps request                             |
| ipinfo.io                               | Nothing identifying — just enough to guess your city when Windows location is off | Only if Windows can't say where you are    |
| The AI you picked for Harder questions  | Your question and what Wony looked up for it       | Only after you say yes, each time           |
| Open-Meteo                              | City name or coordinates                           | A weather request, or a watch on the weather |
| DuckDuckGo, or Tavily with a key        | Your search terms                                  | A web search                                |
| Whatever site you browse                | The URL, same as any browser                       | Reading or working through a page; every half hour for a page you asked Wony to watch |
| Google (Gmail, Calendar, Drive, Contacts) | Whatever the feature you're using needs         | A Google feature, once signed in            |
| Microsoft (Outlook, Calendar, To Do, OneDrive) | Whatever the feature you're using needs    | A Microsoft feature, once signed in         |
| Spotify                                 | Playback commands                                  | A music request                             |
| Home Assistant                          | Device commands, to the address you configured, not the internet | A smart-home request      |
| Shazam                                  | An audio fingerprint, not the recording itself     | Song recognition                            |
| Telegram                                | Your messages and voice notes, Wony's replies, and reminders sent to your chat | Once you pair a chat |
| GitHub                                  | Nothing but the download request                   | Installing, and when you check for or install an update |
| Your phone, through Phone Link          | The number to call                                 | When you ask Wony to call someone          |

No telemetry: nothing is sent back to whoever made Wony.

---

Changing Wony itself? See [docs/developers.md](docs/developers.md).
