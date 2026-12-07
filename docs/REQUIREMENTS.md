# Requirements — AI Software Development Team

SENG 481 – Introduction to Generative AI, final project.

## Product summary

The user describes a small software product in a few sentences. A team of specialised LLM agents (Product Manager, Architect, Engineers, QA, Reviewer) turns the description into a working, tested codebase. The user watches the agents work live in a web UI, approves key decisions, and downloads the result.

The agents use generic tools only: file read/write/edit, search, and a shell inside a sandbox. They are therefore not tied to one programming language. The sandbox ships Python 3.12 and Node 24. The primary demo targets are small Python CLIs and libraries, because pytest makes success objectively visible. A small single-page web app is the secondary (stretch) scenario.

## Glossary

| Term | Meaning |
|---|---|
| Run | One end-to-end execution: idea → spec → design → code → tests → review → result |
| Artifact | A typed deliverable produced by an agent: Spec, Design, Task, TestReport, Review |
| Workspace | The run's project directory: a git repository mounted into the sandbox container |
| Sandbox | The Docker container in which all generated code and shell commands run |
| Gate | A point where the run pauses for the user's approval |
| Event | A persisted record of something that happened in a run (LLM output, tool call, state change, usage) |

## Functional requirements

| ID | Requirement | Milestone |
|---|---|---|
| FR-1 | The user submits a project idea (free text, plus optional constraints such as language or "no external deps") and starts a run. | M1 |
| FR-2 | The **PM agent** produces a structured **Spec**: summary, user stories, acceptance criteria, out-of-scope items. It may ask the user up to 3 clarifying questions. | M2 |
| FR-3 | The **Architect agent** produces a **Design**: tech choices, file tree, module interfaces, test command, and a **task list as a DAG**. Each task lists the files it owns and the tasks it depends on. | M2 |
| FR-4 | **Engineer agents** implement tasks. Independent tasks (no shared files, all dependencies done) run in parallel, up to N concurrent engineers (default 2). | M1 (single), M2 (parallel) |
| FR-5 | The **QA agent** writes tests from the acceptance criteria, runs the test command in the sandbox, and produces a **TestReport** with failures mapped to tasks. | M2 |
| FR-6 | The **Reviewer agent** reviews the diff against the Spec and Design and returns approve or request-changes with concrete comments. | M2 |
| FR-7 | **Feedback loops**: test failures and review comments become fix tasks for Engineers. The loop repeats until tests pass and the review approves, or until the iteration cap is hit (default 3). | M2 |
| FR-8 | **Human-in-the-loop gates**: the user approves or edits the Spec and the Design before coding starts, and accepts the final result. A run setting enables auto-approve. | M2 |
| FR-9 | **Live UI**: agent activity timeline (per-agent lanes, streaming text, tool calls), task board, file tree with code viewer, per-step diffs, test results, tokens and cost so far. | M1 (timeline), M2 (rest) |
| FR-10 | Runs are persisted. The user can reopen past runs, download the workspace as a zip, and cancel a running run. | M1 (persist), M3 (cancel, download) |
| FR-11 | **Budget control**: a per-run cost cap. When it is reached, the run stops with a clear message. | M2 |

## Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 Safety | Generated code runs only inside a per-run Docker container: non-root user, CPU/memory/pids limits, per-command timeout (default 120 s), the workspace volume as the only writable mount. File tools reject any path outside the workspace. |
| NFR-2 Context protection | Tool output returned to the LLM is capped by bytes: 16 KiB per tool result, keeping head and tail with an explicit truncation marker. |
| NFR-3 Reliability | The Anthropic SDK handles retries of transient API errors. Refusals use the server-side fallback. Any unrecoverable error fails the run visibly with a readable message. No silent fallbacks or synthetic results. |
| NFR-4 Observability | Every LLM call, tool call, and state transition is stored as an Event in SQLite, so a run can be replayed in the UI and analysed in the evaluation. |
| NFR-5 Responsiveness | Agent output appears in the UI within about 1 s of generation (streamed over WebSocket). |
| NFR-6 Usability | The UI never shows internal IDs, enum names, stack traces, or error codes. Statuses read as "Planning", "Writing code", "Running tests", "Waiting for your approval", and so on. |
| NFR-7 Reproducibility | The orchestration (phases, scheduling, caps, budgets) is deterministic code. Every agent step is a git commit in the workspace. |
| NFR-8 Secrets | API credentials live in `backend/.env` (gitignored) or the `ant auth login` profile. They are never sent into the sandbox or shown in the UI. |

## Out of scope

- Deploying generated projects to any hosting provider.
- Multi-user accounts and authentication for the web UI (single local user).
- Editing large existing codebases; runs start from an empty workspace.
- Languages beyond what the sandbox image ships (Python 3.12, Node 24).

## Acceptance for the course

- Live demo: at least two rehearsed ideas run end to end through the UI, with tests passing and the review approved.
- Evaluation: benchmark and ablation results (see [ARCHITECTURE.md § Evaluation](ARCHITECTURE.md#evaluation)) included in the report.
- Report and a .pptx of 10–15 slides submitted by Dec 18, 2026 23:59.
