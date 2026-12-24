# VYRON — Plan and Architecture Design

**Status:** Draft v1.1 for review and approval — free-first provider stack locked by the user on 24 Dec 2026 (Section 8.1); no implementation starts from this document until the full design is approved.
**Date:** 24 December 2026
**Source of truth for product intent:** `VYRON_Master_Context_Document.pdf` (24 Dec 2026)
**Target machine:** Windows, Intel Core i5 12th gen, Intel Iris Xe, 8 GB RAM

---

## 1. Purpose of this document

VYRON will not be blindly vibe-coded. This document fixes, before any serious code is written:

1. What VYRON is and is not (scope and non-goals).
2. The system architecture: layers, modules, boundaries, and dependency direction.
3. The core contracts every feature must obey (task model, tool contract, events, permissions, verification, cancellation).
4. The phased build plan, with an exit test for every phase.
5. Which decisions are locked, which are open, and when each open decision must be made.

If code and this document ever disagree, we stop and reconcile — we do not silently drift.

## 2. Product definition

VYRON is a personal desktop-automation agent for Windows. The user speaks or types a request in English, Hindi, or Hinglish; VYRON understands it, plans, checks permission, executes through approved tools, verifies the outcome, and reports honestly.

**Core loop:** Understand → Plan → Permission check → Select tool → Execute → Verify → Report → Standby / follow-up.

**Differentiator:** execution with verification. Telling the user how to do something is not the same as VYRON doing it. No fake intelligence: a capability is only claimed after it works and is tested on the target laptop.

### 2.1 In scope for V1 (reliable desktop agent)

- Voice (wake phrase "VYRON!") and keyboard/text input, English/Hindi/Hinglish.
- Full dashboard + floating assistant + state orb, one shared core.
- Execution Monitor: plan steps, active tool, progress, errors, verification, Stop/Abort.
- Safe launching of allowlisted applications; permitted file/folder operations; clipboard with permission; window management; supported browser workflows.
- Multi-step tasks with step-level state, cancellation, and post-action verification.
- Local task history and preferences with user controls to clear/disable.
- Windows packaging (PyInstaller direction) after reliability testing.

### 2.2 Non-goals (explicitly not V1)

- Generic chatbot behaviour or open-ended conversation as the product.
- Heavy local LLM inference on 8 GB RAM.
- Microservices, a localhost HTTP server, or a web frontend.
- Phone integration (V2 direction only).
- Covert monitoring: no silent screen capture, file inspection, or activity tracking.
- Arbitrary shell/command execution from model output. Ever.
- Production-readiness claims before permissions, cancellation, verification, and packaging are tested.

## 3. Architecture principles

1. **One process, one shared core.** Dashboard and floating assistant are two views over the same engine, task state, and permission layer — never two assistants.
2. **Dependency direction is one-way:** UI → Core → Tools. Tools never import UI. The core never imports Qt widgets.
3. **Core is framework-agnostic and testable.** Orchestration, planning, routing, permissions, and task state are plain Python. A thin Qt adapter bridges core events to Qt signals. This keeps the brain unit-testable without a GUI.
4. **Allowlist, not blocklist.** VYRON can only do what a registered tool explicitly permits, with validated, typed arguments.
5. **Plan before execution, verify after.** No multi-step action runs without a visible plan; no success is reported without a verification result (or an honest "not verified").
6. **UI never blocks.** All tool execution, network, and voice work runs off the GUI thread. The interface stays responsive during every task, including failures.
7. **Lightweight by default.** Low idle CPU/memory is a feature: VYRON must be comfortable living in the background on 8 GB RAM.
8. **Honest states.** Mocked, hard-coded, or simulated behaviour is labelled as such in code, UI, and reports.
9. **Free-first providers.** VYRON is built and run on free tiers and local open models (Section 8.1). No paid API is required for V1; a paid provider may only be added later behind the same provider-agnostic interface, with explicit user approval.
10. **Deterministic before cloud.** Every command the local deterministic router can handle is handled locally — faster, offline, private, and free. Cloud calls are reserved for phrasing the router cannot resolve.

## 4. System overview

```text
┌──────────────────────────────────────────────────────────────┐
│  UI LAYER (PySide6)                                          │
│  Dashboard │ Floating assistant │ Orb │ Execution Monitor    │
│  Renders state, sends user intent. No business logic.        │
└───────────────────────────▲──────────────────────────────────┘
                            │ typed events / commands
┌───────────────────────────┴──────────────────────────────────┐
│  CORE (plain Python, no Qt widgets)                          │
│  Session & state machine │ Planner │ Router                  │
│  Task runner │ Permission gate │ Verification                │
│  Event bus │ Cancellation (Stop / Abort)                     │
└──────┬──────────────────┬───────────────────┬────────────────┘
       │                  │                   │
┌──────▼───────┐  ┌───────▼────────┐  ┌───────▼────────────────┐
│ TOOL REGISTRY│  │ VOICE LAYER    │  │ STORAGE (SQLite)       │
│ Allowlisted  │  │ Wake word, STT,│  │ Tasks, steps, events,  │
│ typed tools  │  │ TTS, speaker   │  │ preferences, history   │
│ + adapters   │  │ authorisation  │  │ (local, user-clearable)│
└──────────────┘  └────────────────┘  └────────────────────────┘
```

**Data flow for one command:**

```text
User input (voice/text)
  → Session accepts request, creates Task (status: queued)
  → Planner produces Plan (ordered PlanSteps, each bound to a registered tool)
  → Plan validation (tools exist, arguments valid, risk tiers computed)
  → Permission gate (auto-allow / confirm / strong-confirm / deny, per step)
  → Task runner executes steps on worker threads, emitting events
  → Each step verified; result recorded (verified / attempted-not-verified / failed)
  → Task completes; UI + voice report the verified outcome
  → Return to standby, short follow-up window
```

## 5. Module design

Proposed package layout (evolves from the Alpha 0.1 starter; existing files are inspected before anything is overwritten):

```text
vyron/
  main.py                  # entry point: build core, build UI, wire adapter
  app/                     # UI layer (PySide6 only)
    main_window.py         # dashboard
    floating_widget.py     # compact assistant surface
    orb.py                 # state orb widget
    execution_monitor.py   # plan/step/timeline view
    qt_adapter.py          # core events <-> Qt signals bridge
    view_models.py         # UI-ready state derived from core events
  core/                    # framework-agnostic brain
    engine.py              # session + top-level state machine
    planner.py             # request -> validated Plan (deterministic first, LLM later)
    router.py              # intent -> registered tool, argument validation
    task_runner.py         # executes plans, step state, retries, cancellation
    permissions.py         # risk tiers, confirmation policy
    verification.py        # post-action checks and honest result labelling
    events.py              # typed event definitions + event bus
    models.py              # Task, PlanStep, ToolSpec, ToolResult, enums
    cancellation.py        # Stop/Abort tokens and propagation
  tools/                   # allowlisted capabilities
    registry.py            # tool catalogue, registration, lookup
    app_launcher.py        # allowlisted application launching
    files.py               # permitted file/folder operations (later phase)
    clipboard.py           # clipboard with permission (later phase)
    browser.py             # supported browser workflows (later phase)
  voice/                   # staged: interfaces first, providers later
    wake_word.py           # local "VYRON!" detection (Alpha 0.6)
    stt.py                 # speech-to-text after activation (Alpha 0.5)
    tts.py                 # spoken responses, interruptible (Alpha 0.5)
    speaker_auth.py        # authorised-speaker check (Alpha 0.6)
  storage/
    db.py                  # SQLite setup, migrations
    repositories.py        # task/history/preference persistence
  config/
    settings.py            # typed settings, defaults, validation
    secrets.py             # secret loading (env / OS credential store), never logged
tests/
  unit/                    # core logic, router, permissions, models
  integration/             # task runner + fake tools, storage
  acceptance/              # scripted end-to-end command scenarios
```

**Boundary rules:**

- `app/` may import `core/` models and events; `core/` imports nothing from `app/` or PySide6 widgets.
- `tools/` implement the tool contract (Section 6.2) and know nothing about UI or planning.
- `voice/` produces text/intent events and consumes speak/stop commands; it never executes tools directly.
- Every cross-layer interaction is a typed model or event — no ad-hoc dicts passed around as contracts.

## 6. Core contracts

### 6.1 Task and plan model

```text
Task
  id, original_request, interpreted_intent, language
  status: queued | planning | waiting_confirmation | running
          | completed | failed | stopped | aborted
  created_at, updated_at
  plan_steps: [PlanStep]
  active_step_id
  result_summary, verification_result

PlanStep
  id, description
  tool_name, arguments (validated, typed)
  status: pending | running | completed | failed | skipped
  risk_tier, requires_confirmation
  cancellable: bool
  output_summary, error
  verification: verified | not_verified | failed | not_applicable
```

Rules: one active task at a time in early phases (further requests queue visibly); every state change emits an event; partial effects after Stop/Abort remain recorded and visible.

### 6.2 Tool contract

Every tool registers a `ToolSpec` before it can be used:

```text
ToolSpec
  name, description
  input_schema        # typed arguments; validated before execution
  risk_tier           # see Section 7
  cancellable         # can Stop interrupt it mid-run?
  timeout_seconds
  idempotent          # safe to retry?
  verify()            # post-action check, or explicit "cannot verify"
```

Execution returns a structured `ToolResult` (success/failure, output summary, error, verification outcome). A tool raising no exception is **not** automatically success — verification decides what VYRON may claim.

Example — application launching: the planner may only reference an allowlisted app ID (e.g. `calculator`, `notepad`); the adapter maps ID → executable. The model/user text never supplies a raw executable path or shell string.

### 6.3 Events

The core publishes typed events; dashboard, floating assistant, orb, and monitor all render from the same stream:

`SessionStateChanged`, `TaskCreated`, `PlanReady`, `ConfirmationRequested`, `StepStarted`, `StepProgress`, `StepCompleted`, `StepFailed`, `VerificationCompleted`, `TaskCompleted`, `TaskStopped`, `TaskAborted`, `SpeechStarted`, `SpeechStopped`, `ErrorRaised`.

This is what guarantees the two interfaces can never disagree about what VYRON is doing.

### 6.4 State machines

**Session:** `standby → listening → thinking/planning → executing → reporting → standby`, with `stopped` reachable from any active state via STOP, and a visible indicator for every state (orb + text label).

**Task:** as in 6.1. Illegal transitions are rejected in the core, not merely hidden in the UI.

### 6.5 Cancellation semantics (locked intent, precise definition)

- **STOP:** immediately halt speech; interrupt the currently running step if it is cancellable; mark task `stopped`; return session to standby. If the active tool is non-cancellable, the UI says so honestly while it finishes or times out — Stop never pretends to reverse it.
- **ABORT:** cancel all remaining/pending steps and pending changes; no new step starts; task marked `aborted`. Already-completed steps stay completed and are listed as partial effects.
- Cancellation propagates via a token checked by the runner between steps and passed into cancellable tools.

## 7. Safety and permission design

| Tier | Meaning | Examples | Policy |
|------|---------|----------|--------|
| 0 | Read-only | status, help, list permitted items | Auto-allow |
| 1 | Low-risk, reversible | open allowlisted app, set clipboard (with notice) | Auto-allow + visible feedback |
| 2 | Consequential | move/rename files, browser form actions, send anything externally | Explicit user confirmation showing action + target |
| 3 | Sensitive | delete, security settings, financial, credentials | Strong confirmation and/or OS authentication |
| — | Denied | arbitrary shell, unregistered tools, unvalidated arguments | Never executed |

Additional rules:

- Least privilege: no administrator rights by default.
- Voice authorisation is a convenience/security signal, not proof of identity; Tier 2/3 actions still confirm.
- Standby wake-word detection is local; standby microphone audio is never streamed to cloud services. Clear listening indicator and mute/disable control at all times.
- Secrets come from environment variables or the OS credential store; never from source, logs, UI, or generated documents.
- File/project context is scoped to what the user explicitly grants. No silent inspection.
- Task history is minimal, local, transparent, and clearable; memory-like features can be disabled.

## 8. Intelligence / LLM integration design (Alpha 0.3, designed now)

- The LLM is used for **understanding and planning only**: language interpretation (English/Hindi/Hinglish), intent extraction, and selecting from the constrained tool registry with typed arguments.
- The LLM never executes anything. Its output is untrusted input: parsed into a Plan, validated against the registry and schemas, risk-tiered, and passed through the permission gate exactly like a deterministic plan.
- Deterministic routing remains for known commands (fast, offline, predictable, free); the LLM handles phrasing the router cannot.
- Unknown or unsupported requests produce an honest explanation and no action — never a guessed tool call.
- The planner interface is provider-agnostic: providers are interchangeable adapters behind one contract, model names live in config (never hard-coded), and provider failure or rate-limiting degrades gracefully — deterministic commands keep working and task state is not lost.

### 8.1 Free-first provider stack — LOCKED 24 Dec 2026

The user locked a zero-cost provider stack. Paid OpenAI API is **not** part of the V1 design (it has no free tier); it remains only an optional future adapter behind the same planner interface, requiring explicit user approval.

| Capability | Primary (free) | Fallback | Notes |
|------------|---------------|----------|-------|
| Brain / planning | Gemini API free tier (Flash / Flash-Lite class model, function calling + structured outputs) | Groq free tier (`gpt-oss-120b` / `gpt-oss-20b`, tool use) | Exact model IDs pinned in config at Alpha 0.3 after a Hinglish eval; free-tier limits are per-project and can change |
| Speech-to-text | Groq free tier `whisper-large-v3` | Local faster-whisper (offline) | Local Hindi accuracy is lower; cloud is primary while quota lasts |
| Text-to-speech | Piper, fully local (`hi_IN-pratham` Hindi + English voice) | Windows built-in voices | No API, no quota; light CPU/RAM footprint |
| Wake word "VYRON!" | Local detector | — | Standby audio never leaves the machine |
| Offline brain fallback | Small local model via Ollama (3B class, fits 8 GB RAM) | Deterministic router only | Lower quality; internet-down backup, not the primary brain |
| Known commands | Deterministic router, no API call | — | Maximising router coverage minimises quota use |

Rules that come with free tiers:

- **Data minimisation:** free-tier prompts may be used by the provider to improve its products. VYRON therefore sends only the command text and tool schemas to cloud providers — never file contents, credentials, or personal data unless a task explicitly requires it and the user confirms.
- **Quota is a design input:** rate-limit (429) responses are expected behaviour, not errors to hide. The runner queues/retries with backoff where safe, falls back to the next provider, and tells the user honestly when a request is waiting on quota.
- **Free tiers shrink:** provider limits and model availability change without notice. No single free provider is a hard dependency; the fallback chain and deterministic router keep VYRON useful if any one provider disappears.
- **Eval before lock-in:** before Alpha 0.3, a fixed set of ~100 English/Hindi/Hinglish commands is run against the primary and fallback planners; planning accuracy, latency, and quota consumption decide the final model IDs recorded in config.
- **Keys:** free API keys are still secrets — environment variables or OS credential store only, never source, logs, or UI.

## 9. Voice design (staged deliberately)

Voice is sequenced to de-risk it, not bolted on at the end:

1. **Alpha 0.5 — push-to-talk / button-activated voice first:** STT + TTS + language routing + interruptible speech + visible mic state. This proves the speech pipeline with zero standby-privacy risk.
2. **Alpha 0.6 — wake word + authorisation:** local "VYRON!" detector, false-activation measurement, authorised-speaker check, standby privacy verification, follow-up timeout, tray/background presence.
3. Startup mode (manual launch vs Windows auto-start to tray) is decided before Alpha 0.6, because true "open laptop, say VYRON" requires auto-start; the architecture supports both via a settings flag, so earlier phases are not blocked.

Voice providers follow the locked free-first stack (Section 8.1): Groq Whisper free tier for STT with local faster-whisper as offline fallback, Piper local voices for TTS, and a local wake-word detector (engine choice still open, Alpha 0.6). All are evaluated on the target laptop for Hindi/Hinglish quality, latency, and RAM footprint before their phase is declared done.

## 10. Storage design

SQLite (WAL mode), local only, with explicit migrations from day one:

- `tasks` and `plan_steps` — full task/plan history with verification outcomes.
- `events` — append-only task timeline powering the Execution Monitor history view.
- `preferences` — typed user settings (language default, startup mode, mic enabled, history retention).
- No raw microphone recordings stored by default; no secrets in the database.
- Retention is user-controlled; "clear history" actually deletes.

## 11. Concurrency and performance

- GUI thread: rendering and input only.
- Worker threads (Qt thread pool or Python threads behind the adapter): tool execution, LLM/network calls, STT/TTS, wake-word loop.
- One active task at a time initially; queue is visible and cancellable. Parallel steps only if a later design revision justifies them.
- Every tool has a timeout; every long operation emits progress or heartbeat events so the monitor never looks frozen.
- Idle budget target: negligible CPU in standby (wake-word loop excepted and measured), modest memory footprint suitable for 8 GB RAM. Measured on the target laptop each phase, not assumed.

## 12. Decisions: locked vs open

### Locked (from master context — do not change silently)

Name VYRON (no "AI" suffix) · agent, not chatbot · core loop with verification · English/Hindi/Hinglish, reply in user's language · wake phrase "VYRON!", local standby detection · authorised-speaker intent · separate Stop/Abort · dashboard + floating assistant + orb, one shared core · Execution Monitor as core feature · Python + PySide6, single process · allowlist tool registry, no raw model shell execution · lightweight for 8 GB RAM · build → test → improve → scale · **free-first provider stack (Section 8.1, locked 24 Dec 2026): Gemini free tier primary brain, Groq free tier fallback brain + Whisper STT, Piper local TTS, local wake word, small Ollama model as offline fallback, deterministic router before any cloud call; no paid API required for V1.**

### Open (decide at the stated gate, not by guessing)

| Decision | Options / notes | Decide by |
|----------|-----------------|-----------|
| Startup mode | Manual launch vs Windows auto-start to tray | Before Alpha 0.6 |
| Wake-word engine | Evaluate lightweight local options for Windows (free-first stack, Section 8.1) | Alpha 0.6 design |
| Exact free model IDs | Gemini/Groq model IDs pinned in config after the ~100-command Hinglish eval; providers themselves are locked (Section 8.1) | Alpha 0.3 design |
| Speaker authorisation approach | Local approach; strength vs convenience; never sole factor for sensitive actions | Alpha 0.6 design |
| Persistent memory scope | What is remembered, retention, user controls | Before any memory feature |
| Automation backends | Per task; prefer robust APIs/accessibility over coordinate automation (Playwright/PyAutoGUI discussed, not locked) | Per tool |
| Packaging/installer | PyInstaller suggested; update strategy open | V1 hardening |
| Alpha 0.1 code location | Starter ZIP referenced in master context; inspect actual files before building on them | Before Alpha 0.2 coding |

## 13. Phased build plan with exit criteria

Each phase is one working vertical slice. A phase is done only when its exit test passes on the target Windows laptop — not when the code merely exists.

### Phase 0 — Design lock (this document)
Deliverable: approved plan + architecture, locked/open decisions recorded.
**Exit:** user approves this design (with any changes folded in).

### Alpha 0.2 — Reliable local core
Task/plan model, event bus, tool registry with typed validation, permission tiers, safe allowlisted app launching, Execution Monitor wired to real events, real Stop/Abort for cancellable work, SQLite task history, unit + integration tests with fake tools.
**Exit:** text command → visible plan → execution → verified result in the monitor; unknown command → honest refusal, no action; UI never freezes; Stop/Abort behave per Section 6.5 in tests.

### Alpha 0.3 — LLM-backed understanding (free-first)
Gemini free-tier planner adapter behind the provider-agnostic interface, Groq free-tier fallback adapter, constrained planning into the registry, Hinglish intent handling, confirmation flow for Tier 2+, secrets handling, rate-limit/backoff and graceful provider-failure degradation. Model IDs chosen by the ~100-command Hinglish eval and recorded in config.
**Exit:** free-form English/Hindi/Hinglish requests produce valid validated plans or honest refusals; no plan can reference an unregistered tool or invalid arguments; deterministic commands still work offline; simulated primary-provider rate-limit falls back cleanly without losing task state.

### Alpha 0.4 — Multi-step execution
Plan/step state end-to-end, progress timeline, per-step verification, safe retry (idempotent tools only), partial-effect reporting, first file/clipboard/window tools behind permissions.
**Exit:** a real multi-step task completes with step-level monitor state; a mid-plan failure stops cleanly, reports partial effects, and offers only safe recovery.

### Alpha 0.5 — Voice interaction (free-first)
Push-to-talk STT (Groq Whisper free tier, local faster-whisper offline fallback) and local Piper TTS (Hindi + English voices), language routing, interruptible speech, visible mic state + mute.
**Exit:** spoken English/Hindi/Hinglish commands execute through the same core as text; STOP interrupts speech immediately; mic state is always visible.

### Alpha 0.6 — Wake word and authorisation
Local "VYRON!" detection, false-activation measurement, authorised-speaker check, tray/background mode, startup mode as decided, follow-up timeout.
**Exit:** wake phrase works in realistic room conditions with measured false activations; standby audio never leaves the machine; unauthorised speakers cannot run personal commands.

### V1.0 — Reliable desktop agent
Broader file/app/browser workflows, recovery and error handling hardening, permissions audit, logs, packaging, full acceptance test pass, performance measurement on target laptop.
**Exit:** acceptance suite (Section 14) passes; installer builds and runs clean on the target machine.

### V2.0 — Cross-device direction
Explore phone + PC integration and its permission model. Separate design document; not designed here.

## 14. Testing strategy

- **Unit:** models, state machines, router, argument validation, permission policy, cancellation tokens.
- **Integration:** task runner with fake tools (success, failure, timeout, non-cancellable, unverifiable), storage round-trips, event ordering.
- **Acceptance:** scripted scenarios from the master context — correct routing, honest unknown-command handling, verification before success claims, UI responsiveness during failure, monitor step states, Stop/Abort semantics, monitor close ≠ task stop, wake-word behaviour and standby privacy (Alpha 0.6), unauthorised-speaker rejection.
- **Manual on target laptop:** every phase exit test runs on the actual i5/8 GB Windows machine; CPU/memory recorded.
- **Security checks:** secrets absent from repo/logs; destructive actions always confirm; no tool reachable outside the registry.

## 15. Risks and honest limitations

- **Voice authorisation can be spoofed/misclassified** — mitigated by tiered confirmations, never treated as sole security.
- **Wake-word false activations** — measured in Alpha 0.6; visible state + mute are mandatory, not optional polish.
- **Desktop automation fragility** — coordinate-based automation breaks when UIs change; prefer APIs/accessibility interfaces, verify after acting.
- **LLM planning errors** — contained by registry validation and permission tiers; a bad plan cannot become a bad action silently.
- **Free-tier volatility** — quotas shrink and models are withdrawn without notice; mitigated by the provider fallback chain, deterministic router coverage, local TTS/wake word, and config-pinned (not hard-coded) model IDs.
- **Free-tier data use** — cloud free-tier prompts may be used to improve provider products; mitigated by strict data minimisation (command + tool schemas only, Section 8.1).
- **Scope creep** — the phase exit criteria are the guardrail; new capability ideas go to the roadmap, not into the current phase.
- **Single-machine reality** — everything is designed and tested for one known laptop first; generalisation comes after V1 reliability.

## 16. Immediate next steps after approval

1. Locate/inspect the Alpha 0.1 starter code (or confirm it is unavailable and scaffold fresh to this design).
2. Write the Alpha 0.2 implementation plan: exact files, contracts, and test list.
3. Build Alpha 0.2 as the first vertical slice; verify against its exit criteria before Alpha 0.3 begins.
4. Development workflow is VS Code on the user's Windows laptop: the scaffold ships `.vscode/` settings, launch configurations (run VYRON, run tests), recommended Python extensions, and Windows venv setup/run instructions in the README, so the project opens, runs (F5), debugs, and tests from VS Code without manual configuration.
