# VYRON

VYRON is a personal desktop-automation agent for Windows. You type or
speak a request in English, Hindi, or Hinglish; VYRON understands it,
builds a plan, checks permissions, executes through approved tools,
verifies the outcome, and reports honestly.

The core loop is: **understand → plan → permission check → execute →
verify → report**. VYRON is an agent that does work, not a chatbot that
only describes work.

## Current status: Alpha 0.15.0 (UI design specification)

Alpha 0.15.0 implements the VYRON UI design specification: a light
lavender theme (dark theme available from the top bar / Settings), a
fixed left sidebar with the orb logo, Chat / Tasks / History /
Settings navigation, Ready-to-assist status, a clearly labelled
VYRON-1.0 model placeholder, and profile. Chat opens on a welcome
screen with the prominent glass orb, a time-of-day greeting, and
four quick actions that prefill real prompts; the top bar shows
Think / Plan / Execute only while that stage is actually running.
Tasks and History are dedicated pages (filters, search, rename,
archive, delete with confirmation), the Execution Monitor is its
own view opened explicitly with a real step timeline, distinct
Stop/Abort, and verification reported separately, and Settings is a
page whose implemented choices persist across restarts. Voice, wake
word, file attach, confirmation, chat history, and taskbar-safe
window sizing are unchanged.

## Alpha 0.14.1 (proper chat-first layout)

Alpha 0.14.1 fixes the window layout from real laptop use: the
window now fits the available screen area, so the Windows taskbar
can no longer cover the chat composer. Chat history is stored
locally in SQLite (conversations survive restart; titles come from
the first message; type/send command text and attached-file
excerpts are never stored) behind a sliding sidebar toggled by the
hamburger button - new chat, switch, delete and clear history. The
main area is a clean chat: messages flow from the top, the composer
(+ attach, Speak, Send) stays fixed at the bottom, and the animated
orb is a compact header indicator next to the state label. The
Process panel (execution steps, latest reply, activity log) is
hidden by default and only appears when you press **Process**;
confirmation prompts still surface in the chat whenever needed.

## Alpha 0.14.0 (UI overhaul)

Alpha 0.14.0 rebuilds the window around how VYRON is actually used:
a left navigation rail (Chat, Process, Settings, Floating), a
futuristic animated 3D-style orb whose rings, particles and ripples
show listening / thinking / speaking / executing, a separate Chat
section with message bubbles and scrolling history, a composer with
a **+** file-attach button next to Speak and Send, a separate
Process panel on the right (execution steps, latest reply, activity
log), and a Settings dialog for voice language (Auto / Hindi /
English), wake word, spoken replies, speech engine and brain
status. Text files you attach are read on this laptop and included
only in the message you then send; images and documents are
attached by name only until VYRON can read them, and nothing is
uploaded silently. All voice, confirmation and automation behaviour
is unchanged.

## Alpha 0.13.1 (spoken-reply fix)

Alpha 0.13.1 fixes weird spoken replies and pronunciation (neural hi-IN/en-IN voices with offline fallback; run the `.venv` pip install command after pulling so `edge-tts` is installed): greetings such as "kya haal hai" are answered as conversation (never the status tool), speech contains only the reply text with no version/alpha/status metadata, the heard transcript is shown in the Response panel, and garbled transcripts ask for a repeat instead of a confident wrong answer.

## Alpha 0.13.0 (conversation)

Alpha 0.13.0 teaches VYRON to talk. No new LLM is needed: the
existing free-tier brain (Groq working today, Gemini in the same
fallback order) now classifies every free-form request as a tool
plan, a chat reply, or an unsupported action. Greetings and small
talk ("kaise ho", "how are you") answer locally and instantly with
varied natural replies; open conversation and questions ("bhai aaj
DSA mein maza aaya", "recursion kya hota hai samjha") get a warm
Hinglish/English reply in your language, 1-3 voice-friendly
sentences. VYRON remembers the last 8 turns of the session for
follow-ups ("yaad hai mera favourite game?"); say
"conversation clear karo" to forget them. Chat never executes
tools, and unsupported actions are still declined honestly with
what VYRON can do instead. Known commands still run locally with
zero cloud calls.

Alpha 0.12.1 makes the wake word active

More sensitive local
detection with smaller audio chunks, an instant acknowledgement
sound and orb change, short rotating spoken acknowledgements in
your language ("Yes, I'm listening." / "Haan, sun raha hoon."),
the best installed Windows voice (Hindi / Indian-English and
natural voices preferred, pre-warmed when wake listening turns
on), short completion acknowledgements ("Done." / "Ho gaya."),
a five-second follow-up listening window after each reply (no
wake word needed), and barge-in: saying "hey VYRON" or "stop" /
"ruko" cuts speech off.

Alpha 0.11.2 fixes a laptop report where every voice package was
present and the microphone opened, yet it heard almost nothing
(peak RMS 0.0001): the Windows default endpoint was a 4-channel
microphone array delivering silence on the channel VYRON read.
`python -m vyron.voice_check` now probes every real input device
(loopbacks such as Stereo Mix excluded) for about one second each
while you keep speaking, measures every channel, and saves the
loudest device + channel; push-to-talk and wake-word listening use
that saved choice, multi-channel arrays use their loudest channel,
and quiet recordings get capped gain normalization.

Alpha 0.11.1 is a voice deep-fix after a laptop report that the
new UI arrived but voice did not listen and the orb only spun.
The microphone now opens with a sample-rate fallback (many
Windows devices reject the fixed 16 kHz rate VYRON used before;
the device's native 44.1/48 kHz rate is resampled to 16 kHz), a
live microphone level bar shows whether VYRON hears anything,
silence detection adapts to the room noise floor, the wake-word
model download shows progress with a stall timeout and one retry,
repeated wake-word audio failures stop with an honest error
instead of a deaf spinning orb, transcription errors include the
provider's reason, and a self-test diagnostic
(`python -m vyron.voice_check`, see Voice troubleshooting) reports
the whole voice chain in paste-safe output.

Alpha 0.11.0 adds hands-free voice: turn on the **Wake word**
toggle and say **"hey VYRON"** — detection runs entirely on the
laptop (sherpa-onnx keyword spotting), VYRON answers "Yes?", records
your command, and stops by itself when you finish speaking. It also
fixes the reported stuck behaviour: recording ends on silence,
transcription has a hard watchdog that returns VYRON to Ready with
an honest message, and spoken replies are capped at two short
sentences. Brief greetings ("hey vyron", "kaise ho", "thank you")
now get a short spoken reply. Wake listening is **off by default**;
standby audio never leaves the machine (see Privacy and safety).
It keeps the Alpha 0.10.2 hero-orb dashboard and the Alpha 0.10.1
hardening: a full
regression pass and crash-proofing audit verified that failures
degrade honestly instead of crashing: a corrupt or unwritable task
history database no longer stops startup, unexpected brain-provider
errors fall back or refuse honestly, malformed `.env` values and
non-finite settings are sanitised, voice failures (missing key,
missing microphone, broken recording timer) report in the Response
panel with typed commands unaffected, and worker-thread tool errors
surface as honest task failures while the app stays alive.

Implemented and tested:

- **Hero dashboard (Alpha 0.10.2):** a large glowing orb panel on
  the left shows live state (standby / listening / thinking /
  executing / done / error / stopped) with a gentle pulse while
  VYRON works, the prominent **Speak (F9)** button, and a
  voice-readiness line. On the right: a command pill, one-click
  suggestion chips, the Response panel as the primary surface, a
  prominent confirmation panel when an action needs approval, a
  compact Execution Monitor, and a collapsed activity log. One teal
  accent on calm dark slate; the floating assistant matches.
- **Framework-agnostic Python core:** task/plan model, typed events
  and event bus, session and task state machines, permission tiers,
  and separate Stop/Abort cancellation semantics. The core never
  imports Qt, so it is fully testable without a GUI.
- **Allowlisted tool registry** with typed argument validation. A
  capability exists only if a tool is registered; unregistered tools
  are denied. Arbitrary shell execution is never permitted.
- **Deterministic command router** (no API call, works offline):
  `help`, `status`, app/folder/website opening, web search, and
  system information, including natural Hinglish phrasing such as
  `vyron, calculator open karo bhai`, `chrome kholo`,
  `downloads kholo`, and `battery kitni hai`. Known commands are
  always handled locally and never call the cloud.
- **Free-first LLM brain (Alpha 0.3):** anything the router does not
  recognise goes to Gemini's free tier (primary, via Google's native
  `generateContent` endpoint, so both legacy AIza and newer AQ. auth
  keys work) or Groq's free plan (fallback), which plans using only
  the registered tools. Every planned step is validated against the
  tool registry before execution; invalid or unsupported plans are
  refused honestly and execute nothing. Only the command text and
  tool schemas are sent to the provider — never file contents or
  personal data. With no API key configured, VYRON runs on built-in
  commands and says so.
- **Browser operation (Alpha 0.6):** VYRON drives your installed
  Chrome (Edge as fallback) through Playwright in a visible window,
  with a persistent profile under your user data folder
  (`%LOCALAPPDATA%\VYRON\browser-profile` on Windows) so your own
  logins persist between runs. It can play the first real YouTube
  video result for a query (skipping ads and Shorts), open the first
  Google result, and read the title and visible text of the current
  page into the Response panel. Page text stays on this computer: it
  is never sent to the brain and is not written to task history.
- **Confirmation-gated inside actions (Alpha 0.7 and 0.9):**
  consequential actions pause in a waiting-for-confirmation state and
  show the exact action in a confirmation panel with Confirm/Cancel
  buttons. Cancel, Stop/Abort, or no answer within 120 seconds
  cancels safely and nothing is executed. This covers creating a
  GitHub repository (form filled, submitted only after Confirm, URL
  verified) and sending a chat message (exact text typed as a draft,
  exact message and page shown, sent exactly once only after
  Confirm; Cancel leaves the draft unsent). Typing a draft without
  sending is also available. Password fields are always refused.
- **Wake word and voice (Alpha 0.8, wake word 0.11):** press
  **Speak (F9)** and say the command, or turn on **Wake word** and
  say **"hey VYRON"** followed by the command. Recording stops by
  itself when you finish speaking (silence detection), with a
  no-speech timeout and a 30-second hard cap, so VYRON never waits
  forever. Wake detection is local sherpa-onnx keyword spotting
  (off by default, visible "Waiting for wake word" indicator, model
  downloads once at about 17 MB on first enable). Only the command
  recording is transcribed by Groq Whisper (`whisper-large-v3`, free
  plan, the same `GROQ_API_KEY` as the Groq brain) with automatic
  English/Hindi/Hinglish detection, then submitted through exactly
  the same engine path as typed text. A transcription watchdog
  returns VYRON to Ready if the network hangs. Replies are spoken
  as at most two short sentences with the built-in Windows voices
  (fully offline); **Voice replies: On/Off** mutes speech and
  **Stop speaking** interrupts it. Greetings such as `kaise ho` get
  a brief spoken reply.
- **Response panel and Execution Monitor (Alpha 0.4):** the latest
  reply in plain language ("Done — checked", "Done — could not
  confirm", "Failed", "Stopped", "Aborted"), live plan steps with
  progress and elapsed time, and prominent Stop/Abort buttons
  enabled only while a task runs. Collapsing the monitor never stops
  a task.
- **SQLite task history** (WAL mode, migrations) with clear-history
  support. No secrets are stored, and typed/message/page text is
  redacted from events, the activity log, and history (see Privacy
  and safety).

Not implemented yet (planned):

- Authorised-speaker checks (only your voice wakes VYRON) and
  Piper local voices for better Hindi pronunciation.
- File/clipboard/window tools behind permission tiers.
- V1.0: packaging and full acceptance testing on Windows.

VYRON is **free-first**: no paid API is required. Known commands are
handled locally; free-form requests use free tiers with strict data
minimisation for anything sent to a cloud provider.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full plan and
architecture design, including locked decisions and phase exit
criteria.

## Command list

Type or speak any of these. English, Hindi, and Hinglish phrasing all
work; the examples below are the canonical forms. Type `help` in
VYRON for the same list in the app.

| Area | Commands |
| --- | --- |
| Help and status | `help`, `madad`, `what can you do`; `status`, `status batao` |
| Open apps | Calculator, Notepad, Chrome, Edge, VS Code, File Explorer, Settings, Paint, Task Manager — for example `chrome kholo`, `vscode kholo`, `calculator`, `browser kholo` (Chrome) |
| Open folders | Downloads, Documents, Desktop, Pictures, Music, Videos, Home — for example `downloads kholo`, `mera documents folder` |
| Open websites | YouTube, Google, Gmail, GitHub, ChatGPT, WhatsApp Web, Instagram, LinkedIn — for example `youtube kholo`, `chrome mein youtube kholo`, `gmail kholo` |
| Web search | `google par python search karo`, `youtube par lofi music search karo`, `<query> search karo` (Google). Results are listed; nothing plays. |
| Play on YouTube | `arijit singh song play karo`, `play lofi music` — searches YouTube in VYRON's browser and plays the first real video result |
| First Google result | `python tutorial ka pehla result kholo` |
| Read current page | `page par kya hai` — title and visible text of the page open in VYRON's browser |
| Type a draft | `page mein likho hello` — types into the focused text box in VYRON's browser without sending; password fields are refused |
| Send a message (confirmation required) | `message bhejo hello bhai`, `bhej do hello`, `send message hello` — open the chat and click into the empty message box in VYRON's browser first; VYRON types the draft, shows the exact message and page, and sends only after you press Confirm. Cancel leaves the draft unsent. |
| Create a GitHub repository (confirmation required) | `github par my-project naam ki private repository banao`, `create a public repo named my-project` — the form is filled and submitted only after you press Confirm |
| System information | `time kya hai`, `battery kitni hai`, `system info` — time/date, battery, OS, CPU, RAM, and disk summary |
| Voice | Press **Speak (F9)** and say the command (it stops by itself), or turn on **Wake word** and say `hey VYRON` then the command. Try `kaise ho` for a spoken reply. **Voice replies: On/Off** mutes speech; **Stop speaking** interrupts it. Voice needs a Groq key (see Brain setup). |

With the brain configured, free-form and multi-step requests also
work, for example `bhai calculator khol de aur status bhi bata`,
`mujhe kuch likhna hai`, or `downloads khol ke battery bhi bata`.
Anything outside the registered tools — unlisted apps such as
Spotify, arbitrary URLs, deleting, payments, changing settings,
logging in, or general chat — is declined honestly and nothing is
executed.

## Install and update (Windows, VS Code)

Requirements: Windows 10/11, Python 3.11 or newer, VS Code with the
Python extension, and Google Chrome or Microsoft Edge for browser
operation.

### Updating an existing checkout (one time per release)

In the VS Code terminal, in the project folder:

```powershell
git pull
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Install into the project virtual environment exactly as shown:
installing into a different Python leaves voice and browser support
missing inside VYRON even though the install "succeeded". Then start
VYRON with **Fn+F5** (the **Run VYRON** launch configuration). The
window title shows the version, for example `VYRON 0.12.1-alpha`.
Under the Speak button, the voice line should read "Voice ready";
if it does not, it names the exact fix. The install step is needed
once whenever
`requirements.txt` changes; it installs PySide6 (UI), Playwright
(browser control — it drives your installed Chrome/Edge, so there is
no `playwright install` browser download), sounddevice (microphone;
its Windows wheel bundles PortAudio), and sherpa-onnx (local
wake-word detection; the model itself downloads once, about 17 MB,
the first time you turn the wake word on).

### First-time setup

```powershell
git clone https://github.com/jaiwpant-dev/Vyron.git
cd Vyron
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Open the folder in VS Code (`code .`). The repository ships `.vscode/`
settings, launch configurations, and recommended extensions, so
pressing **Fn+F5** starts the app and the **Run Tests** configuration
(or `python -m pytest -q` in the terminal) runs the test suite. For
development, `pip install -r requirements-dev.txt` adds pytest.

If PowerShell blocks venv activation, run once:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or call the
venv Python directly: `.venv\Scripts\python.exe -m vyron.main`.

## Brain setup (free API key)

VYRON works without any key for built-in commands. To enable
free-form English/Hindi/Hinglish requests — and voice transcription,
which uses Groq Whisper — add a free API key with the setup helper.
No manual file editing is needed, and the key is never echoed.

Provider order is **Groq (primary) → NVIDIA (second) → Gemini
(last)**. Groq is fast and also powers voice transcription; NVIDIA
Build hosts a larger model that helps with longer answers and covers
Groq rate limits; Gemini remains a final fallback.

**Groq (primary brain, required for voice):**

1. Open [GroqCloud](https://console.groq.com/keys), sign in, and
   create a free API key (Groq keys start with `gsk_`). Copy it.
2. Run `.venv\Scripts\python.exe -m vyron.setup_brain --groq`.
3. Paste the key when prompted and press Enter. **The input is
   hidden — nothing appears on screen while pasting; that is
   normal.** It is saved to the project `.env` only. Never share
   your key in chat or anywhere else.

**NVIDIA (second brain):**

1. Open [NVIDIA Build](https://build.nvidia.com), sign in (free
   Developer Program, no credit card), open a model with a free
   endpoint such as Meta Llama 3.3 70B Instruct, and choose
   **Get API Key** (keys start with `nvapi-`). Copy it.
2. Run `.venv\Scripts\python.exe -m vyron.setup_brain --nvidia`
   and paste the key (hidden input — nothing shows on screen).
3. Verify with `--test`, restart VYRON (Fn+F5), and type `status`:
   it should list Groq, then NVIDIA, in that order.

NVIDIA trial access is for prototyping/evaluation, not production,
and rate limits apply; VYRON falls back automatically.

**Gemini (last fallback):** create a free key in
[Google AI Studio](https://aistudio.google.com/apikey) and run
`.venv\Scripts\python.exe -m vyron.setup_brain`. Some new Gemini
`AQ.` keys are rejected with HTTP 401 (a known Google issue); Groq
and NVIDIA are unaffected.

Conversation replies adapt to the request: greetings stay short,
explanations/code can be long and structured on screen, while the
spoken reply remains a short summary. VYRON uses recent persisted
chat history as context, so follow-ups work across restarts.

**Diagnostics (safe to share; they never show key values):**

```powershell
.venv\Scripts\python.exe -m vyron.setup_brain --check
.venv\Scripts\python.exe -m vyron.setup_brain --test
```

`--check` reports which key files exist and whether each key is
present (length only). `--test` makes one real planning call
(nothing is executed) and prints the provider, model, and any
provider error in a redacted form that is safe to paste anywhere.

Model IDs and provider order can be changed in `.env` (see
`.env.example`); defaults are free-tier models. Manual alternative:
copy `.env.example` to `.env` and replace the placeholder with your
key. The loader is forgiving about formatting (BOM, spaces, quotes,
lowercase names, `GOOGLE_API_KEY` alias, a bare pasted key, even a
`.env.txt` file), but the setup helper is the recommended path. The
`.env` file is gitignored — never commit it.

## Privacy and safety

- **Allowlist, not blocklist:** only registered tools with validated,
  typed arguments can run. User or model text never supplies a raw
  path, URL, or shell command.
- **Confirmation before consequential actions:** creating a GitHub
  repository and sending a chat message pause for explicit Confirm
  in VYRON, showing the exact action (for a message, the exact text
  and page). Cancel, Stop/Abort, or a 120-second timeout means the
  action does not happen.
- **No passwords, ever:** VYRON never fills in credentials and
  refuses password fields. If a site in the controlled browser asks
  for a login, you log in yourself once in the visible window; the
  browser profile remembers it.
- **Wake word is local and off by default:** standby listening
  starts only when you turn the **Wake word** toggle on, and the UI
  shows a visible "Waiting for wake word" indicator while it is on.
  Standby audio is processed on this laptop by the local keyword
  spotter and discarded chunk by chunk — it is never recorded,
  written to disk, or sent anywhere. Only the command you say after
  "hey VYRON" (or a push-to-talk recording) is held in memory, sent
  to Groq for transcription, and discarded immediately. Turning the
  toggle off closes the microphone.
- **Spoken replies:** by default VYRON speaks with Microsoft Edge
  neural voices (hi-IN for Hindi/Hinglish, en-IN for English) for
  natural pronunciation. Only the short reply text — never
  microphone or standby audio — is sent to Microsoft for synthesis,
  and common phrases are cached locally. Set
  `VYRON_TTS_ENGINE=sapi` in `.env` for fully offline Windows
  voices; neural speech also falls back to those voices
  automatically when offline.
- **Redaction:** typed draft text, message text, and page text are
  shown only in the Response/confirmation panels. They are never
  written to events, the activity log, or SQLite history — including
  the original request for those commands. Brain diagnostics redact
  key-like tokens before display.
- **Data minimisation:** the brain receives only the command text
  and tool schemas. Known commands never call the cloud. Page text
  and file contents are never sent to a provider.
- **Secrets:** keys come from environment variables or the local,
  gitignored `.env` file only. They are never logged, stored in the
  database, shown in the UI, or committed. The controlled-browser
  profile (logins/cookies) lives outside the repository under your
  user data folder and is gitignored if it ever appears locally.
- **Verification before claims:** a tool returning without an error
  is not automatically "done". Unchecked results are reported as
  "Done — could not confirm", and failures say plainly what did not
  happen.

## Known limits

- **Gemini `AQ.` key issue:** some newly created Gemini auth keys
  are rejected by Google with HTTP 401 even when copied correctly.
  VYRON falls back to Groq automatically when a Groq key is
  configured; if `--test` shows the 401, set up Groq (see Brain
  setup). Voice transcription always uses Groq.
- **Separate controlled-browser login:** browser operation uses
  VYRON's own Chrome/Edge window with its own profile, separate from
  your regular Chrome. Sites such as GitHub or WhatsApp Web need a
  one-time login inside that window. `whatsapp kholo` opens your
  regular Chrome, which VYRON cannot type into — for `message bhejo`
  the chat must be open in VYRON's browser window with the empty
  message box focused. VYRON cannot choose a person or open a chat.
- **Website selectors may break:** YouTube/Google/GitHub/chat page
  automation depends on those sites' current page structure. If a
  site changes its layout, the affected action fails honestly
  (nothing is sent or submitted) until the selectors are updated.
- **Windows-only app launching:** opening apps and folders, battery
  reporting, and spoken replies use Windows facilities. The core,
  router, brain, and tests run anywhere, but the full product
  targets Windows 10/11.
- **Wake-word accuracy is best-effort:** "VYRON" is an invented
  word, so the local spotter also listens for close pronunciations
  ("hey viran", "hey viron", "hey byron"). It can occasionally miss
  you or wake on similar-sounding speech; a false wake only opens a
  short recording that times out on silence and runs nothing.
  Speak clearly at a normal distance, and use Speak (F9) whenever
  the wake word does not respond. There is no speaker
  authentication yet: anyone nearby can say the wake word, and
  consequential actions still need your Confirm click.
- **Free-tier quotas:** Gemini/Groq free plans have rate limits.
  When a quota is exhausted VYRON says so and built-in commands keep
  working offline.
- **Allowlist scope:** unlisted apps (for example Spotify), arbitrary
  URLs, file operations, deleting, payments, and settings changes
  are not available in this version and are declined honestly.
  Conversation uses the configured brain and remembers only the
  last 8 turns of the session; without a key, only local greetings
  answer.

## Voice troubleshooting

If voice does not listen, start with the built-in diagnostic. In
the VS Code terminal, in the VYRON folder:

```powershell
.venv\Scripts\python.exe -m vyron.voice_check
```

It checks the sounddevice package, lists input devices and the
default microphone, records two seconds locally to measure the
microphone level (speak when prompted; the audio is measured in
memory and discarded), and reports whether the Groq key, the
wake-word engine and model, and Windows text-to-speech are
present. The output never contains your API key and is safe to
paste into a bug report. Use `--quick` to skip the recording.
Exit code 0 means every core check passed.

Then check, in order:

1. **Level bar:** press **Speak** and talk. The microphone level
   bar under the Speak button must move. If it stays flat, VYRON
   is receiving silence: check the microphone is not muted, is
   the Windows default input device (Settings > System > Sound),
   and that desktop apps may use it (Settings > Privacy &
   security > Microphone). The diagnostic's peak RMS line says
   the same thing in numbers.
2. **Voice ready line:** under the Speak button it must read
   "Voice ready". If it names a missing Groq key, run
   `.venv\Scripts\python.exe -m vyron.setup_brain --groq` and
   restart VYRON. If it names missing microphone support, the
   packages were installed into a different Python: run
   `.venv\Scripts\python.exe -m pip install -r requirements.txt`
   in the VYRON folder.
3. **Wake word:** turning it on the first time downloads the
   local model (about 17 MB) with a percentage in the Response
   panel; a stalled download retries once and then explains
   itself. If wake listening stops by itself, the panel says
   why, and **Speak (F9)** keeps working regardless.
4. **Transcription errors** include the provider's reason (for
   example `HTTP 401: Invalid API Key`). A 401/403 means the
   Groq key in `.env` is wrong or revoked; 429 means the free
   quota is exhausted for now.

## Alpha 0.12.1 exit test

One-time after updating: `git pull`, then
`.venv\Scripts\python.exe -m pip install -r requirements.txt`,
then start VYRON with Fn+F5. The window title shows
`VYRON 0.12.1-alpha` and the line under the Speak button reads
"Voice ready". The wake word starts **off** ("Wake word: Off",
microphone closed).

1. Type `help`: the full command list appears in the Response panel.
2. Type `status`: version, tools, and the brain line appear.
3. Type `chrome kholo`, `downloads kholo`, and `battery kitni hai`:
   each works, or VYRON honestly reports what is missing.
4. Type `spotify kholo`: VYRON declines honestly — it is not on the
   allowlist yet — and stays responsive.
5. Type `arijit singh song play karo`: VYRON's browser opens and the
   first video plays; `page par kya hai` then reads the page back.
6. With a chat open and its empty message box focused in VYRON's
   browser, type `message bhejo hello bhai`: press **Cancel** and
   confirm nothing was sent; ask again and press **Confirm** to send
   exactly once. (Use your own number or a test contact.)
7. Press **Speak (F9)** and say `calculator kholo`, then pause:
   the microphone level bar under the Speak button moves while
   you speak, recording stops by itself, the orb shows
   **Transcribing** with elapsed seconds, the transcript runs
   like a typed command, and a short summary (at most two
   sentences) is spoken.
   Toggle **Voice replies: Off** and confirm silence; toggle back
   on.
8. Click **Wake word: Off** to turn it on. The first time, the
   local model downloads (about 17 MB, one time only) with a
   percentage in the Response panel; then the orb
   shows **Waiting for wake word** and the line under the toggle
   says it is listening on this device only. Say **"hey VYRON"**:
   VYRON answers "Yes?" and listens. Say `kaise ho` for a short
   spoken reply, then "hey VYRON" again and `battery kitni hai`.
   Say "hey VYRON" and nothing else: after a few seconds VYRON
   returns to waiting by itself. Click **Wake word: On** to turn
   it off and confirm the microphone-closed line returns.
9. Click **Floating assistant**: the compact window appears and
   hides again. Collapse and expand the Execution Monitor and the
   Activity log; nothing stops or crashes.
10. Optional degradation checks: rename `.env` temporarily, restart,
   and press **Speak** — VYRON explains that voice needs a Groq key
   and typed commands still work. Restore `.env` afterwards.

## Project layout

```text
vyron/
  main.py            Entry point: build core, build UI, wire together
  setup_brain.py     Brain key setup helper (--groq / --nvidia / --check / --test)
  app/               PySide6 UI (dashboard, floating widget, orb, monitor)
  core/              Framework-agnostic core (no Qt imports)
  brain/             Free-first LLM planner (Groq/NVIDIA/Gemini adapters)
  tools/             Allowlisted tools and the tool registry
  voice/             Recording, local wake word, Groq Whisper STT, Windows TTS
  voice_check.py     Voice self-test diagnostic (python -m vyron.voice_check)
  storage/           SQLite history and preferences
  config/            Typed settings, .env loading, secret handling
tests/
  unit/              Router, brain, tools, voice, UI smoke, crash-proofing
  integration/       Task runner with fake tools, storage round-trips
  acceptance/        End-to-end command scenarios
docs/
  ARCHITECTURE.md    Plan and architecture design
```

Dependency direction is one-way: UI → Core → Tools. The core never
imports Qt, so it is fully testable without a GUI.

## Development

```powershell
python -m pytest -q                         # full test suite
python -m unittest discover -s tests -t .   # stdlib-only alternative
python -m compileall vyron tests            # byte-compile check
```

Every phase has an exit test in the architecture document. A phase
is done only when its exit test passes on the target Windows laptop,
not when the code merely exists.
