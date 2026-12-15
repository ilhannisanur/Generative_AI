# Architecture — AI Software Development Team

See [REQUIREMENTS.md](REQUIREMENTS.md) for what the system must do and [MILESTONES.md](MILESTONES.md) for when.

## Overview

```
 React UI  ──REST/WS──►  FastAPI  ──►  Orchestrator (code-driven state machine, asyncio)
                           │              │  phases: SPEC → DESIGN → BUILD ⇄ TEST ⇄ REVIEW → DONE
                           │              ├─► Agent runner (one shared Claude tool loop, per-role config)
                           │              │        └─► Tools ─► Sandbox (Docker container per run, /workspace)
                           │              └─► Workspace git repo (every agent step = one commit → diffs, rollback)
                           └── SQLite: runs, artifacts, tasks, events, usage
```

### Run lifecycle

1. **SPEC**: the PM agent reads the idea, may call `ask_user` (max 3 questions), and calls `submit_spec`. Gate: the user approves or edits the Spec (skipped with auto-approve).
2. **DESIGN**: the Architect agent reads the Spec and calls `submit_design` (file tree, interfaces, test command, task DAG). Gate: the user approves or edits the Design.
3. **BUILD**: the scheduler runs Engineer agents on ready tasks: all dependencies done and no file overlap with a running task. Up to N run at once (default 2). Each Engineer ends with `submit_task_result`. The orchestrator commits after every task.
4. **TEST**: the QA agent writes tests from the acceptance criteria, runs the Design's test command, and calls `submit_test_report`. Failures become fix tasks → back to BUILD.
5. **REVIEW**: when the tests pass, the Reviewer reads the cumulative diff and calls `submit_review`. Request-changes produces fix tasks → back to BUILD.
6. **DONE**: tests green and review approved. Final gate: the user accepts. The run ends **FAILED** with a readable reason if the iteration cap (default 3 BUILD→TEST→REVIEW cycles), the budget, or an unrecoverable error is hit, and **CANCELLED** if the user cancels.

## Key design decisions

| Decision | Rationale |
|---|---|
| The orchestrator is deterministic Python, not an LLM | Reproducible runs, enforceable caps and budgets, reliable demo. The LLMs decide *what* to write; code decides *who acts when*. |
| Agents are data plus one shared loop | A role is `{system_prompt, allowed_tools, deliverable_schema, effort}`. One `run_agent()` drives every role. No agent class hierarchy. |
| Agents communicate through typed artifacts and the workspace (blackboard) | No free-form agent-to-agent chat. Each agent ends by calling a strict `submit_*` tool, so deliverables are schema-validated Pydantic models. |
| Git inside the workspace | One commit per agent step gives diffs for the Reviewer and the UI, plus rollback for fix loops. |
| File ownership per task | Parallel Engineers cannot overwrite each other. Write tools reject paths outside the task's owned files with a clear error message to the agent. |
| Own harness on the Messages API (not Managed Agents) | Building the orchestration is the subject of the project; we need per-event control for the live UI and the evaluation. |

## Agent roles

| Role | Effort | Tools | Deliverable |
|---|---|---|---|
| PM | medium | `ask_user`, `submit_spec` | Spec |
| Architect | high | `list_dir`, `read_file`, `submit_design` | Design |
| Engineer | medium | `list_dir`, `read_file`, `write_file`, `edit_file`, `search`, `run_command`, `submit_task_result` | TaskResult |
| QA | medium | `list_dir`, `read_file`, `write_file`, `edit_file`, `search`, `run_command`, `submit_test_report` | TestReport |
| Reviewer | high | `list_dir`, `read_file`, `search`, `submit_review` | Review |

Role prompts live in `backend/app/agents/prompts/<role>.md`; role configuration lives in `backend/app/agents/roles.py`.

## Claude API usage

Python `anthropic` SDK, Messages API, manual tool loop in `backend/app/llm/`.

- **Model**: `claude-opus-5-5` for every role. Effort is set per role through `output_config.effort` (table above). Adaptive thinking is on; it cannot be disabled on this model.
- **Streaming**: `client.messages.stream(...)` with `get_final_message()`. Text deltas are forwarded as Events to the UI. Client tools set `eager_input_streaming: true`, so the harness validates every tool input against its schema before executing it and returns a validation failure to the model as an error `tool_result`.
- **Tool definitions**: `strict: true`, `tool_choice: {"type": "auto"}`. Forced tool choice returns a 400 on this model, so each role prompt instructs the agent to finish by calling its submit tool. An agent that ends its turn without submitting gets one reminder message; a second miss fails the step loudly.
- **Refusals**: server-side fallback (`betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`). Always check `stop_reason` before reading content; handle `max_tokens` and `refusal` explicitly.
- **Caching**: `cache_control` on the tools and system prompt, which are kept byte-stable (no timestamps or run IDs in them). Per-run context goes into the first user message.
- **Append-only history**: past messages are never edited or reordered. Thinking blocks are passed back unchanged.
- **Parallel tool calls**: executed concurrently; all `tool_result` blocks go back in a single user message. Tool failures return `is_error: true`, never dropped.
- **Usage accounting**: `usage` from every response is stored as an Event and summed per run for the cost meter and the budget stop.
- **Credentials**: `ant auth login` (preferred on dev machines) or `ANTHROPIC_API_KEY` in `backend/.env`.

## Tools

| Tool | Behaviour |
|---|---|
| `list_dir(path)` | Directory listing inside `/workspace`, depth-limited |
| `read_file(path, start_line?, end_line?)` | File content, byte-capped |
| `write_file(path, content)` | Create or overwrite; ownership-checked for Engineers |
| `edit_file(path, old_text, new_text)` | Exact replace; `old_text` must occur exactly once |
| `search(pattern, path?)` | Regex search inside the sandbox, byte-capped |
| `run_command(command, timeout_s?)` | Shell in the sandbox; returns exit code, stdout, stderr, byte-capped (16 KiB, head + tail) |
| `ask_user(questions[])` | PM only; pauses the run until the user answers in the UI |
| `submit_*` | Ends the agent step with a schema-validated deliverable |

Every path argument is resolved and rejected if it escapes `/workspace`.

## Sandbox

- Image `sandbox/Dockerfile`: Python 3.12, Node 24, git, a non-root user.
- One container per run, started at run creation and removed when the run ends (after the user accepts or cancels it at the final gate).
- Limits: CPU and memory caps, `pids_limit`, per-command timeout (default 120 s), all capabilities dropped, `no-new-privileges`.
- Read-only root filesystem. The run's named volume `devteam-ws-<run id>` at `/workspace` is the only persistent writable location; `/tmp` and the home directory are small tmpfs mounts so `pip install --user` works. The volume outlives the container, so a finished run's files stay browsable.
- Network is enabled so agents can install packages from PyPI/npm. Commands run as the non-root user `sandbox`.
- Preview: the container's port 8000 is published on the host's loopback interface only, on a port Docker picks (`Sandbox.preview_host_port()`). When a run reaches the final gate with an `index.html` at the workspace root, the orchestrator serves `/workspace` there with `python -m http.server`, as the sandbox user. The container stays until the user accepts or cancels, so the preview works while the run waits for acceptance.
- Managed from the backend with the `docker` Python SDK (`backend/app/sandbox/container.py`). Under Docker Compose the backend reaches the host's Docker through the mounted socket.

## Contracts (frozen at the end of M0)

All contracts live in `backend/app/schemas/` as Pydantic v2 models: `artifacts.py` (agent deliverables), `run.py` (runs and API request/response models), `events.py`. Every contract model is published in the OpenAPI document even before a route uses it; the backend exports that document to `frontend/src/api/openapi.json` and the frontend generates `src/api/schema.ts` from it. CI fails if either file is out of date. After the freeze, a change needs a PR approved by every affected workstream owner (see [CONTRIBUTING.md](../CONTRIBUTING.md)).

Agent deliverables forbid extra fields and have every field required (nullable where optional), because strict tool schemas need that; a test enforces it.

| Model | Key fields |
|---|---|
| `Spec` | `summary`, `user_stories[]`, `acceptance_criteria[] {id, text}`, `out_of_scope[]` |
| `Design` | `stack`, `file_tree[]`, `interfaces[] {module, description, signatures[]}`, `test_command`, `tasks[]` of `TaskPlan {id, title, description, owned_files[], depends_on[]}` |
| `Task` | the `TaskPlan` fields plus `status` (pending, in progress, done, failed), `kind` (build or fix), `source` (design, test failure, or review), `iteration` |
| `TaskResult` | `task_id`, `summary`, `files_changed[]`, `notes` |
| `TestReport` | `command`, `exit_code`, `passed`, `failed`, `failures[] {test, message, related_task_ids[]}` |
| `Review` | `verdict` (approve or request changes), `comments[] {file, line \| null, text, severity}` |
| `Run` | `id`, `idea`, `constraints`, `settings {auto_approve, max_parallel_engineers, max_iterations, budget_usd}`, `phase`, `status`, `open_gate`, `cost_usd`, `created_at`, `finished_at`, `failure_reason` |
| `RunDetail` | `Run` plus the current `spec`, `design`, `tasks[]`, `test_report`, `review` |
| `Event` | `run_id`, `seq`, `timestamp`, `agent {role, instance} \| null`, `payload` (discriminated by `payload.type`) |
| API models | `RunCreate`, `SpecApproval` / `DesignApproval` / `FinalApproval` (discriminated by `gate`), `AnswersRequest`, `FileEntry`, `FileContent`, `StepDiff`, `HealthStatus` |

Event payload types: `phase_changed`, `agent_started`, `agent_finished`, `agent_text_delta`, `tool_call`, `tool_result`, `spec_submitted`, `design_submitted`, `task_result_submitted`, `test_report_submitted`, `review_submitted`, `task_updated`, `commit_created`, `gate_opened`, `gate_resolved`, `questions_asked`, `questions_answered`, `usage`, `run_finished`, `run_failed`.

`phase`, `status` and event `type` are internal values. The UI maps each of them to user-facing wording (NFR-6).

## API surface (FastAPI)

| Method & path | Purpose |
|---|---|
| `GET /api/health` | Readiness of storage, Docker and the sandbox image; 503 when something is not ready |
| `POST /api/runs` | Create and start a run |
| `GET /api/runs` | Run history |
| `GET /api/runs/{id}` | Run state, artifacts, tasks, cost |
| `POST /api/runs/{id}/cancel` | Cancel a running run |
| `POST /api/runs/{id}/approvals` | Resolve a gate (spec, design, or final): approve or submit an edited artifact |
| `POST /api/runs/{id}/answers` | Answer the PM's clarifying questions |
| `GET /api/runs/{id}/files` · `GET /api/runs/{id}/files/{path}` | Workspace tree and file content |
| `GET /api/runs/{id}/diff/{commit}` | Diff of one agent step |
| `GET /api/runs/{id}/download` | Workspace as a zip |
| `WS /api/runs/{id}/events` | Event stream; replays stored events from `seq`, then streams live |

## Frontend (React + Vite + TypeScript)

1. **New project**: idea text box, constraints, auto-approve toggle, budget.
2. **Run view**: phase stepper; agent lanes with live streaming text and tool calls; approval dialogs for gates and questions; task board (kanban by status); files panel (tree, Monaco code viewer, diff viewer); tests panel; cost meter.
3. **Run history**: list of past runs with outcome, duration, and cost.

Libraries: TanStack Query for REST, a native WebSocket for events, Monaco for code, a diff viewer component.

## Repository layout

```
backend/app/
  main.py            FastAPI app, OpenAPI with all contracts   (ceydayildizz)
  config.py          settings from DEVTEAM_* env vars         (ceydayildizz)
  export_openapi.py  writes the OpenAPI document for the UI   (ceydayildizz)
  api/               HTTP + WebSocket routes                 (ceydayildizz)
  store/             SQLModel tables, event log              (ceydayildizz)
  schemas/           Pydantic contracts                      (all, frozen after M0)
  orchestrator/      phases, gates, budgets                  (Life45)
    scheduler.py     DAG scheduler, parallel engineers       (emirulasozdag)
  agents/            roles.py, prompts/*.md                  (Engineer: Life45; PM, Architect, QA, Reviewer: ceydayildizz)
  llm/               Claude client, tool loop, access check  (Life45)
  tools/             agent tools                             (emirulasozdag; ownership checks: ceydayildizz)
  sandbox/           Docker container management             (emirulasozdag)
    workspace.py     workspace git, diffs, file reads        (ceydayildizz)
backend/tests/
frontend/src/{pages, components, api}                        (ilhannisanur)
sandbox/Dockerfile                                           (emirulasozdag)
eval/{specs, hidden_tests, run_eval.py}                      (emirulasozdag)
docs/{REQUIREMENTS.md, ARCHITECTURE.md, MILESTONES.md, adr/, report/, slides/}
docker-compose.yml, .github/workflows/ci.yml                 (ceydayildizz)
CLAUDE.md, CONTRIBUTING.md
```

Stack: Python 3.12, `uv`, FastAPI, Pydantic v2, SQLModel + SQLite, `docker` SDK, pytest, ruff, mypy. Frontend: React, Vite, TypeScript, TanStack Query, Monaco.

## Evaluation

- **Benchmark**: 8–10 small specs in `eval/specs/` (for example a todo CLI, a markdown-to-HTML converter, an LRU cache library, a CSV statistics tool, a URL shortener library, one small web page). Each spec has hidden acceptance tests in `eval/hidden_tests/` that the agents never see.
- **Metrics**: hidden-test pass rate, iterations to green, tokens and cost per run, wall-clock time, human interventions.
- **Ablations**: (a) a single agent with the same tools vs. the full team; (b) the team without the Reviewer; (c) 1 vs. 2 parallel engineers.
- `eval/run_eval.py` runs the matrix with auto-approve and writes a CSV plus charts for the report.

Architecture decisions that change any of the above are recorded as short ADRs in `docs/adr/` (`NNNN-title.md`: context, decision, consequences).
