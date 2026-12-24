# VYRON

VYRON is a personal desktop-automation agent for Windows. You type or
speak a request in English, Hindi, or Hinglish; VYRON
understands it, builds a plan, checks permissions, executes through
approved tools, verifies the outcome, and reports honestly.

The core loop is: **understand → plan → permission check → execute →
verify → report**. VYRON is an agent that does work, not a chatbot that
only describes work.

## Current status: Alpha 0.10 (calm premium UI polish)

Implemented and tested:

- Calm premium UI polish (Alpha 0.10): a single-column dashboard with
  a clear header (state orb, title, version, and state pill), a tidy
  command row and voice-controls row, the Response panel as the
  primary surface, a prominent confirmation panel when an action
  needs approval, a compact secondary Execution Monitor, and a
  collapsed activity log. One teal accent on calm dark slate,
  consistent spacing and type scale from shared theme tokens, a clean
  glowing orb whose colour shows standby / listening / thinking /
  executing / done / error / stopped, and a clear
  primary / secondary / danger button hierarchy with visible hover,
  pressed, disabled, and keyboard-focus states. The floating
  assistant uses the same styling and state. Layout and styling only;
  no behaviour changes.

- Framework-agnostic Python core: task/plan model, typed events and event
  bus, session and task state machines, permission tiers, and separate
  Stop/Abort cancellation semantics.
- Allowlisted tool registry with typed argument validation. A capability
  exists only if a tool is registered; unregistered tools are denied.
- Deterministic command router (no API call, works offline):
  `help`, `status`, app/folder opening and system information,
  including natural Hinglish phrasing such as
  `vyron, calculator open karo bhai`, `chrome kholo`,
  `downloads kholo` and `battery kitni hai`. Known commands are
  always handled locally and never call the cloud.
- Free-first LLM brain for free-form requests (Alpha 0.3): anything the
  router does not recognise goes to Gemini's free tier (primary, via
  Google's native `generateContent` endpoint, so both legacy AIza
  and newer AQ. auth keys work) or Groq's free plan (fallback),
  which plans using only the registered
  tools. Every planned step is validated against the tool registry
  before execution; invalid or unsupported plans are refused honestly
  and execute nothing. Only the command text and tool schemas are sent
  to the provider - never file contents or personal data. With no API
  key configured, VYRON runs on built-in commands and says so.
- Safe application launcher (Alpha 0.5): only allowlisted application
  IDs can be opened - Calculator, Notepad, Chrome, Edge, VS Code,
  File Explorer, Settings, Paint and Task Manager (`browser kholo`
  opens Chrome). Launch targets are fixed in code (known executable
  names and install paths); user or model text never supplies a raw
  path or shell command, and a missing app fails honestly.
- Folder tool (Alpha 0.5): opens allowlisted user folders -
  Downloads, Documents, Desktop, Pictures, Music, Videos and Home -
  in File Explorer, resolved from the user profile in code.
- Website tool (Alpha 0.5.1): opens allowlisted websites - YouTube,
  Google, Gmail, GitHub, ChatGPT, WhatsApp Web, Instagram and
  LinkedIn - in Chrome if installed, otherwise the default browser.
  `chrome mein youtube kholo` opens YouTube itself, not just Chrome.
  Site URLs are fixed in code; arbitrary URLs are refused, and VYRON
  honestly reports that it cannot confirm the page finished loading.
- Web search tool (Alpha 0.5.1): `google par python search karo`,
  `youtube par lofi music search karo`, or `<query> search karo`
  (Google). The query is length-capped and URL-encoded into a fixed
  search template, so it can never change the destination host.
- Browser operation tools (Alpha 0.6): VYRON drives your installed
  Chrome (Edge as fallback) through Playwright in a visible window,
  with a persistent profile under your user data folder
  (`%LOCALAPPDATA%\VYRON\browser-profile` on Windows) so your own
  logins persist between runs. `arijit singh song play karo` searches
  YouTube and plays the first real video result (skipping ads and
  Shorts) and reports the video title; `python tutorial ka pehla
  result kholo` opens the first Google result; `page par kya hai`
  reads the title and visible text of the page open in VYRON's
  browser into the Response panel. Page text stays on this computer:
  it is never sent to the brain and is not written to task history.
  VYRON never fills in credentials - if a site asks for a login, you
  log in yourself once in the visible window. Plain `search karo`
  still only lists results, exactly as before.
- Confirmation-gated inside actions (Alpha 0.7): consequential
  actions pause in a waiting-for-confirmation state and show the
  exact action in a confirmation panel with Confirm/Cancel buttons.
  Cancel, Stop/Abort, or no answer within 120 seconds cancels safely
  and nothing is executed. The first such action is GitHub
  repository creation: `github par my-project naam ki private
  repository banao` (or `create a public repo named my-project`)
  fills GitHub's new-repository form in the controlled browser -
  name, visibility, optional description - checks name availability,
  and only submits after you press Confirm in VYRON; the created
  repository URL is verified and reported. If GitHub asks for a
  login, you log in yourself in the VYRON browser window once (the
  profile remembers it) and ask again; VYRON never enters
  credentials. `page mein likho hello` types a draft into the
  focused text box in VYRON's browser without pressing Enter or
  sending anything, and refuses password fields. Deleting,
  changing settings, payments and login/password entry are still
  unavailable.
- Message sending with confirmation (Alpha 0.9): `message bhejo
  hello bhai`, `bhej do hello`, or `send message hello` sends a
  message from the chat already open in VYRON's controlled browser.
  You open the chat and click into the empty message box yourself -
  VYRON cannot choose a person or open a chat. VYRON types the exact
  text as a draft, then shows the exact message and page (title and
  site) in the confirmation panel; nothing is sent until you press
  Confirm. Cancel, Stop/Abort, or no answer within 120 seconds
  leaves the draft unsent in the box. Sending uses a visible
  Send/Bhejo button near the message box when one exists (this also
  covers text areas where Enter means newline), otherwise a single
  Enter press - exactly one send attempt, never retried, so VYRON
  cannot send twice. If the message box clears afterwards the send
  is verified; otherwise VYRON honestly reports that it could not
  confirm and asks you to check the chat before trying again.
  Password fields, a missing focus, an already-filled message box,
  multi-line text, and messages over 500 characters are refused
  before anything is typed. The message text is shown only in the
  confirmation panel: it is never written to events, the activity
  log, or SQLite history (including the original request).
- Push-to-talk voice (Alpha 0.8): press the **Speak** button (or
  **F9** — chosen because Ctrl+Space clashes with input-method and
  editor shortcuts), say the command, and press again to stop.
  Recording auto-stops after 30 seconds. Speech is transcribed by
  Groq Whisper (`whisper-large-v3`, free plan, the same `GROQ_API_KEY`
  as the Groq brain) with automatic English/Hindi/Hinglish detection,
  shown in the command box and Execution Monitor, and submitted
  through exactly the same engine path as typed text — deterministic
  router first, brain fallback, allowlist and confirmation gates
  unchanged. A short reply summary is spoken with the built-in
  Windows voices (fully offline); long help/status text stays on
  screen. **Voice replies: On/Off** mutes speech, **Stop speaking**
  and the Execution Monitor Stop/Abort buttons interrupt it. If the
  microphone, the Groq key, or transcription is unavailable, VYRON
  says so plainly in the Response panel and typed commands keep
  working. Privacy: the microphone is open only while you record —
  there is no standby listening and no wake word yet. The recording
  is held in memory, sent to Groq only for transcription, and
  discarded immediately afterwards; nothing is written to disk.
- System information tool (Alpha 0.5, read-only): current time and
  date, battery level/charging state, OS, CPU, RAM and disk summary,
  using only the Python standard library. Anything that cannot be
  read is reported as such, never guessed.
- Task runner with a visible queue (one active task at a time), per-step
  events, timeouts, post-action verification, and partial-effect
  reporting when a task is stopped or aborted.
- SQLite task history (WAL mode, migrations) with clear-history support.
  No secrets are stored.
- PySide6 desktop UI: dashboard, floating assistant, and state orb. The
  UI renders from the core event stream and never blocks on tool
  execution. Design is calm dark slate with one accent colour; all
  styling lives in `vyron/app/theme.py` tokens.
- Response panel (Alpha 0.4): VYRON's latest reply is the primary
  surface - a plain-language headline ("Done — checked",
  "Done — could not confirm", "Failed", "Stopped", "Aborted") plus the
  full reply (help text, status including the brain line, refusal
  reasons, multi-step summaries) in readable, selectable text. Raw core
  wording such as "verification: verified" is never shown.
- Execution Monitor (Alpha 0.4): current request, live plan steps
  (waiting / running / done / failed / skipped), active tool, elapsed
  time, step progress ("Step 2 of 3"), and prominent Stop/Abort buttons
  enabled only while a task runs. Collapsing the monitor never stops a
  task. The Activity log is secondary and collapsed by default. The orb
  and state label keep showing the last outcome (Done / Error / Stopped)
  until the next task starts.

Not implemented yet (planned, in order):

- Next: the local "VYRON!" wake word and authorised-speaker checks,
  and Piper local voices for better Hindi pronunciation.
  File/clipboard/window tools behind permission tiers follow in a
  later phase.
- V1.0: hardening, packaging, and full acceptance testing on Windows.

VYRON is **free-first**: no paid API is required. Known commands are
handled locally; later phases use free tiers and local open models, with
strict data minimisation for anything sent to a cloud provider.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full plan and
architecture design, including locked decisions and phase exit criteria.

## Quick start (Windows, VS Code)

Requirements: Windows 10/11, Python 3.11 or newer, VS Code with the Python
extension.

```powershell
git clone https://github.com/jaiwpant-dev/vyron.git
cd vyron
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

Open the folder in VS Code (`code .`). The repository ships `.vscode/`
settings, launch configurations, and recommended extensions, so:

- Press **F5** with the **Run VYRON** configuration to start the app.
- Use the **Run Tests** launch configuration, or run `python -m pytest -q`
  in the VS Code terminal.

If PowerShell blocks venv activation, run once:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or call the venv
Python directly: `.venv\Scripts\python.exe -m vyron.main`.

## Alpha 0.3: enable the brain (free API key)

VYRON works without any key for built-in commands. To enable free-form
English/Hindi/Hinglish requests, add a free Gemini API key with the
setup helper - no manual file editing needed:

1. Open [Google AI Studio](https://aistudio.google.com/apikey), sign in
   with your Google account, and create an API key. It is free and
   needs no credit card. Copy the key.
2. In the VS Code terminal, in the project folder, run:

   ```powershell
   .venv\Scripts\python.exe -m vyron.setup_brain
   ```

3. Paste the key when prompted and press Enter. The input is hidden
   and the key is saved to the project `.env` file on your computer
   only. Never share your key in chat or anywhere else.
4. Close VYRON if it is running, start it again (Fn+F5), and type
   `status`: it should report "Brain: Gemini (gemini-3.5-flash-lite)".
5. Try a free-form request: `bhai calculator khol de aur status bhi
   bata`, or `mujhe kuch likhna hai`.

If anything looks wrong, run the safe diagnostics (they never show
key values, so the output can be pasted anywhere):

```powershell
.venv\Scripts\python.exe -m vyron.setup_brain --check
```

If free-form requests still fail, run the brain self-test. It makes
one real planning call (nothing is executed) and prints the provider,
model, and any provider error in a form that is safe to share:

```powershell
.venv\Scripts\python.exe -m vyron.setup_brain --test
```

### Groq key (fallback, or if Gemini rejects your key)

Groq's free plan works as an automatic fallback: if Gemini fails or
its free quota is exhausted, VYRON tries Groq next. Groq alone also
works as the only brain. This matters right now because of a known
Google issue: some newly created Gemini `AQ.` auth keys are rejected
with HTTP 401 "API key not valid" even though the key was copied
correctly. If `--test` shows that error, set up a free Groq key
instead - no credit card needed:

1. Open [GroqCloud](https://console.groq.com/keys), sign in, and
   create an API key. Copy it (Groq keys start with `gsk_`).
2. In the VS Code terminal, in the project folder, run:

   ```powershell
   .venv\Scripts\python.exe -m vyron.setup_brain --groq
   ```

3. Paste the key when prompted and press Enter. The input is hidden
   and the key is saved as `GROQ_API_KEY` in the project `.env` file,
   preserving any Gemini key already there. Never share your key in
   chat or anywhere else.
4. Verify with
   `.venv\Scripts\python.exe -m vyron.setup_brain --test`, then close
   VYRON if it is running, start it again (Fn+F5), and type `status`.

Model IDs and provider order can be changed in `.env` (see
`.env.example`); defaults are free-tier models.

Manual alternative: copy `.env.example` to `.env` in the project root
and replace `your-gemini-api-key-here` with your key. The loader is
forgiving about formatting (BOM, spaces, quotes, lowercase names,
`GOOGLE_API_KEY` alias, a bare pasted key, even a `.env.txt` file),
but the setup helper above is the recommended path. The `.env` file
is gitignored - never commit it.

## Try it

Type any of these into the command box:

- `help`
- `status`
- `chrome kholo` (or `browser kholo`)
- `vscode kholo`
- `downloads kholo`
- `battery kitni hai`
- `time kya hai`
- `arijit singh song play karo`
- `page par kya hai`
- `github par my-project naam ki private repository banao`
- `page mein likho hello bhai`
- `message bhejo hello bhai` (chat open and message box focused in VYRON's browser first)
- With the brain enabled: `bhai calculator khol de aur status bhi bata`,
  or `downloads khol ke battery bhi bata`
- By voice (needs a Groq key): press **Speak (F9)**, say
  `calculator kholo`, press **Stop listening**

The reply appears in the Response panel at the top, in plain language.
Below it, the Execution Monitor shows the plan steps live, the active
tool, elapsed time, and progress. Stop interrupts the current
cancellable step; Abort cancels all remaining steps. Collapsing the
monitor never stops a task, and the Activity log stays collapsed unless
you open it.

### Alpha 0.5 exit test

1. `git pull`, then start VYRON with Fn+F5. The window title shows
   `VYRON 0.5.0-alpha`.
2. Type `chrome kholo`: Chrome opens; the Response panel says
   "Done" with the started-app line.
3. Type `vscode kholo` and `settings kholo`: each app opens (or VYRON
   honestly reports it is not installed).
4. Type `downloads kholo` and `mera documents folder`: the folders
   open in File Explorer.
5. Type `battery kitni hai` and `time kya hai`: the Response panel
   shows the battery level/charging state and the current time.
6. Type `system info`: time, battery, OS, CPU, RAM and disk summary
   appear in the Response panel.
7. Type `spotify kholo`: VYRON declines honestly - it is not on the
   allowlist yet.

### Alpha 0.5.1 exit test

1. `git pull`, then start VYRON with Fn+F5. The window title shows
   `VYRON 0.5.1-alpha`.
2. Type `chrome mein youtube kholo`: YouTube opens in Chrome (not
   just an empty Chrome window). The Response panel says "Done —
   could not confirm", because page loading cannot be verified.
3. Type `gmail kholo` and `github kholo`: each site opens.
4. Type `youtube par lofi music search karo`: YouTube search results
   for "lofi music" open.
5. Type `google par python search karo`: Google results open.
6. Type `spotify kholo`: VYRON still declines honestly.

### Alpha 0.6 exit test

One-time setup after `git pull` (browser control needs the Playwright
package; it drives your installed Chrome or Edge, so there is no
browser download and no `playwright install` step):

```powershell
pip install -r requirements.txt
```

1. Start VYRON with Fn+F5. The window title shows `VYRON 0.6.0-alpha`.
2. Type `arijit singh song play karo`: a visible Chrome window opens,
   YouTube search runs, and the first video starts playing. The
   Response panel says "Done — checked" and names the video.
3. Type `page par kya hai`: the Response panel shows the current
   page title and its visible text.
4. Type `python tutorial ka pehla result kholo`: the first Google
   result opens in the same browser window.
5. Type `youtube par lofi music search karo`: results are listed but
   nothing plays (plain search behaviour is unchanged).
6. Type `github par ek repository banao`: VYRON asks for the
   repository name (creation itself arrives in Alpha 0.7).

If Playwright is not installed yet, step 2 fails honestly with the
exact `pip install -r requirements.txt` instruction instead of
pretending to play.

### Alpha 0.7 exit test

No new install step (Playwright from Alpha 0.6 is still the only
extra). `git pull`, then start VYRON with Fn+F5; the window title
shows `VYRON 0.7.1-alpha`.

1. Type `github par my-first-repo naam ki private repository banao`
   (use any name you like).
2. First time only: GitHub will probably ask for a login in the
   VYRON browser window. VYRON will say so honestly and create
   nothing. Log in yourself in that window, then type the same
   command again. The login is remembered afterwards.
3. VYRON fills the form (name + Private) and a **Confirmation
   required** panel appears in the VYRON window: "Create private
   GitHub repository 'my-first-repo'?" with Confirm/Cancel buttons.
   Nothing is created yet.
4. Press **Cancel** once to prove the gate: VYRON reports the
   repository was NOT created, and the filled form stays open.
5. Ask again and press **Confirm**: the repository is created and
   the Response panel shows its GitHub URL.
6. Click into any text box in VYRON's browser (for example the
   GitHub search box), then type `page mein likho hello bhai` in
   VYRON: the text appears as a draft; nothing is sent.
7. Type `github par ek repository banao` (no name): VYRON asks for
   the name instead of inventing one.

### Alpha 0.8 exit test

One-time setup after `git pull` (voice recording needs the
`sounddevice` package; its Windows wheel bundles PortAudio, so there
is no separate audio install):

```powershell
pip install -r requirements.txt
```

Voice transcription uses your existing Groq key — the same
`GROQ_API_KEY` as the Groq brain. If you only set up Gemini, add a
free Groq key with `.venv\Scripts\python.exe -m vyron.setup_brain --groq`
(see "Groq key" above). Then start VYRON with Fn+F5; the window title
shows `VYRON 0.8.0-alpha`.

1. Click **🎙 Speak (F9)**. The orb shows LISTENING and the Response
   panel says "Listening…". Say `calculator kholo`, then click
   **■ Stop listening**. The transcript appears as the current
   request, Calculator opens, and VYRON speaks a short summary such
   as "Done — checked. Started Calculator."
2. Press **F9**, say `battery kitni hai`, press **F9** again. The
   battery reply appears and is spoken briefly.
3. Say a long-reply command by voice, for example `help`: the full
   help text appears on screen, but only "Done — checked. Details
   are on screen." is spoken.
4. Click **🔊 Voice replies: On** to mute, run any command, and
   confirm nothing is spoken; click again to unmute. While VYRON is
   speaking, **Stop speaking** (and the monitor **Stop** button)
   interrupts it immediately.
5. Start recording and say nothing for 30 seconds: recording stops
   by itself and VYRON honestly reports that it heard nothing.
6. Optional degradation check: rename `.env` temporarily, restart,
   and press **Speak** — VYRON explains that voice needs a Groq key
   and typed commands still work. Restore `.env` afterwards.

Privacy: audio is sent to Groq only when you use the microphone
button, is held in memory only, and is discarded after
transcription. There is no standby listening; the "VYRON!" wake
word arrives in a later version and will run locally.

### Alpha 0.9 exit test

No new install step. `git pull`, then start VYRON with Fn+F5; the
window title shows `VYRON 0.9.0-alpha`.

1. Start VYRON's controlled browser, for example with
   `arijit singh song play karo`. In that browser window, open
   WhatsApp Web (`web.whatsapp.com`) yourself and log in if asked
   (VYRON never enters credentials; the profile remembers it).
   Note: `whatsapp kholo` opens your regular Chrome, which VYRON
   cannot type into - the chat must be in VYRON's browser window.
2. Open a chat (your own number or a test contact is safest), click
   into the empty message box, then type in VYRON:
   `message bhejo hello bhai`. The text appears as a draft in the
   chat, and a **Confirmation required** panel appears in VYRON
   showing the exact message and page. Nothing is sent yet.
3. Press **Cancel** once to prove the gate: VYRON reports the
   message was NOT sent, and the draft stays in the message box.
   Clear the draft yourself.
4. Click into the empty message box again, ask again, and press
   **Confirm**: the message is sent once, the box clears, and the
   Response panel reports "Message sent" as checked.
5. Type `message bhejo` with no text: VYRON asks for the message
   text instead of inventing one. Click outside the message box
   and try `bhej do hello`: VYRON honestly says no message box is
   focused and sends nothing.
6. Optional: repeat step 4 by voice (**Speak (F9)**, say
   `message bhejo hello bhai`) - the same confirmation panel must
   appear before anything is sent.

## Project layout

```text
vyron/
  main.py            Entry point: build core, build UI, wire together
  app/               PySide6 UI (dashboard, floating widget, orb, monitor)
  core/              Framework-agnostic core (no Qt imports)
  brain/             Free-first LLM planner (Gemini/Groq adapters)
  tools/             Allowlisted tools and the tool registry
  voice/             Push-to-talk recording, Groq Whisper STT, Windows TTS
  storage/           SQLite history and preferences
  config/            Typed settings and secret loading
tests/
  unit/              Models, router, registry, permissions, cancellation
  integration/       Task runner with fake tools, storage round-trips
  acceptance/        Alpha 0.2 end-to-end command scenarios
docs/
  ARCHITECTURE.md    Plan and architecture design
```

Dependency direction is one-way: UI → Core → Tools. The core never imports
Qt, so it is fully testable without a GUI.

## Safety model

- Allowlist, not blocklist: only registered tools with validated, typed
  arguments can run. Arbitrary shell execution is never permitted.
- Permission tiers: read-only and low-risk actions run with visible
  feedback; consequential actions require confirmation; sensitive actions
  require strong confirmation.
- Verification before claims: a tool returning without an error is not
  automatically "done". Unchecked results are reported as not verified.
- Confirmation before consequential actions: creating a GitHub
  repository and sending a chat message both pause for explicit
  Confirm in VYRON, showing the exact action (for a message, the
  exact text and page). Cancel, Stop/Abort, or timeout means the
  action does not happen. Message and draft text is never written
  to events, the activity log, or SQLite history.
- Voice is push-to-talk only: the microphone opens solely while
  recording a command, audio is sent to Groq Whisper only for
  transcription and discarded immediately, and spoken replies use
  offline Windows voices. There is no standby listening.
- Secrets come from environment variables or the local, gitignored
  `.env` file only (see `.env.example`). Keys are never logged, stored
  in the database, shown in the UI, or committed.

## Development

```powershell
python -m pytest -q          # full test suite
python -m unittest discover -s tests -t .   # stdlib-only alternative
```

Every phase has an exit test in the architecture document. A phase is
done only when its exit test passes on the target Windows laptop, not
when the code merely exists.
