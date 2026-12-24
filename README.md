# VYRON

VYRON is a personal desktop-automation agent for Windows. You type (and, in
later versions, speak) a request in English, Hindi, or Hinglish; VYRON
understands it, builds a plan, checks permissions, executes through
approved tools, verifies the outcome, and reports honestly.

The core loop is: **understand → plan → permission check → execute →
verify → report**. VYRON is an agent that does work, not a chatbot that
only describes work.

## Current status: Alpha 0.2 (reliable local core)

Implemented and tested:

- Framework-agnostic Python core: task/plan model, typed events and event
  bus, session and task state machines, permission tiers, and separate
  Stop/Abort cancellation semantics.
- Allowlisted tool registry with typed argument validation. A capability
  exists only if a tool is registered; unregistered tools are denied.
- Deterministic command router (no API call, works offline):
  `help`, `status`, `open calculator`, `open notepad`, including basic
  Hinglish phrasing such as `calculator kholo` and `notepad kholo`.
  Unknown commands are refused honestly and trigger no action.
- Safe application launcher: only allowlisted application IDs
  (Calculator, Notepad) can be opened, through a fixed Windows adapter.
  User text never supplies a raw path or shell command.
- Task runner with a visible queue (one active task at a time), per-step
  events, timeouts, post-action verification, and partial-effect
  reporting when a task is stopped or aborted.
- SQLite task history (WAL mode, migrations) with clear-history support.
  No secrets are stored.
- PySide6 desktop UI: dashboard, floating assistant, state orb, and an
  Execution Monitor showing plan steps, the active tool, verification
  results, and Stop/Abort controls. The UI renders from the core event
  stream and never blocks on tool execution. UI design is intentionally
  minimal for Alpha 0.2 (calm dark slate, one accent colour, all styling
  in `vyron/app/theme.py` tokens) and will be refined later on the real
  running app; core correctness comes first.

Not implemented yet (planned, in order):

- Alpha 0.3: free-tier LLM planning (Gemini free tier primary, Groq free
  tier fallback) behind the provider-agnostic planner interface.
- Alpha 0.4: multi-step workflows and file/clipboard/window tools behind
  permission tiers.
- Alpha 0.5: push-to-talk voice (Groq Whisper speech-to-text, Piper local
  text-to-speech).
- Alpha 0.6: local "VYRON!" wake word and authorised-speaker checks.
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

## Try it

Type any of these into the command box:

- `help`
- `status`
- `open calculator`
- `notepad kholo`

Watch the Execution Monitor: it shows the plan, the active step, and the
verification result. Stop interrupts the current cancellable step; Abort
cancels all remaining steps. Closing the monitor never stops a task.

## Project layout

```text
vyron/
  main.py            Entry point: build core, build UI, wire together
  app/               PySide6 UI (dashboard, floating widget, orb, monitor)
  core/              Framework-agnostic brain (no Qt imports)
  tools/             Allowlisted tools and the tool registry
  voice/             Voice interfaces (implementations in Alpha 0.5/0.6)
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
- Secrets come from environment variables only (see `.env.example` for
  later phases). Never commit real keys.

## Development

```powershell
python -m pytest -q          # full test suite
python -m unittest discover -s tests -t .   # stdlib-only alternative
```

Every phase has an exit test in the architecture document. A phase is
done only when its exit test passes on the target Windows laptop, not
when the code merely exists.
