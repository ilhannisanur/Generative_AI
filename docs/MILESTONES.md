# Milestones & Team Plan — AI Software Development Team

## Course deadlines

| What | When |
|---|---|
| Final report + PowerPoint (.pptx, 10–15 slides, max 15) uploaded to Teams by one team representative | **Fri Dec 18, 2026, 23:59** |
| Presentation + live demo (10–15 min total, most of it demo) | During class hours, Dec 21, 2026 – Jan 3, 2027, in team-list order |

Internal target for submission: **Dec 18, 18:00** (6 h buffer).

## Team & ownership

| Owner | Workstream | Owns |
|---|---|---|
| **Life45** | Agent brain | `backend/app/llm/`, `backend/app/agents/`, `backend/app/orchestrator/` |
| **emirulasozdag** | Execution & evaluation | `backend/app/sandbox/`, `backend/app/tools/`, `sandbox/`, `eval/` |
| **ceydayildizz** | Platform backend | `backend/app/api/`, `backend/app/store/`, `backend/app/main.py`, `docker-compose.yml`, `.github/` |
| **ilhannisanur** | Frontend & presentation | `frontend/`, demo script, slide deck |
| All | Contracts, docs, report | `backend/app/schemas/`, `docs/` |

Names are GitHub usernames. Teams submitter: to be chosen in issue #1.

Work is split per issue so that every member carries about the same load in each milestone, so some issues cross the areas above. The issue's assignee owns the files listed under **Files** in that issue:

| Issue | Assignee | Files outside their own area |
|---|---|---|
| #4 Workspace git | ceydayildizz | `backend/app/sandbox/workspace.py` |
| #10 PM, Architect, QA and Reviewer roles | ceydayildizz | `backend/app/agents/` (those four roles and their prompts) |
| #12 DAG scheduler | emirulasozdag | `backend/app/orchestrator/scheduler.py` |
| #13 File ownership enforcement | ceydayildizz | `backend/app/tools/` (ownership checks in the write tools) |
| #26 Live preview (stretch), sandbox part | Life45 | `backend/app/sandbox/` (exposing the preview port) |

**Critical path:** M0 contracts → M1 agent loop, tools, workspace git and runs API → M2 orchestrator. Life45 (loop, orchestrator), emirulasozdag (tools, scheduler) and ceydayildizz (workspace git, runs API, roles) are on it; ilhannisanur builds the UI against the generated API types in parallel.

## Timeline

```
Dec  7  8 | 9 10 11 | 12 13 14 | 15 16 | 17 18 | 19 ........ slot (Dec 21 – Jan 3)
   M0     |   M1    |    M2    |  M3   |  M4   |  M5 demo readiness
                                     ▲ freeze  ▲ submit
```

### M0 Foundations — Dec 7–8

| Owner | Work |
|---|---|
| All | Agree and merge `backend/app/schemas/` (see [ARCHITECTURE.md § Contracts](ARCHITECTURE.md#contracts-frozen-at-the-end-of-m0)); agree the team API budget; install Docker Desktop (WSL2), `uv`, Node 24 |
| Life45 | Verify Claude API access for every member (`ant auth login` or `ANTHROPIC_API_KEY`); spike one streamed tool call |
| emirulasozdag | `sandbox/Dockerfile` builds; start/exec/stop a container from Python |
| ceydayildizz | Backend scaffold (`uv`, FastAPI, health endpoint), SQLite setup, `docker-compose.yml`, CI workflow (ruff, mypy, pytest, `tsc`, `vite build`) |
| ilhannisanur | Vite + React + TS scaffold, layout shell, OpenAPI type generation script |

**Exit:** `docker compose up` serves the UI shell and the API health check; schemas PR merged; every member's environment runs the stack.

**Status (Dec 7):** the code side is done on `main`: contracts, backend scaffold with health check and SQLite tables, sandbox image and container manager (with tests), Claude access check (`uv run python -m app.llm.check_access`), frontend shell with generated API types, Docker Compose, CI. Still open, per person: review the contracts and raise objections before the freeze on Dec 8, agree the API budget, and have every member run `docker compose up --build` and the Claude access check on their own machine.

### M1 Walking skeleton — Dec 9–11

| Owner | Work |
|---|---|
| Life45 | `run_agent()` tool loop: streaming, strict tools, input validation, parallel tool results, refusal and `max_tokens` handling, usage events; Engineer role prompt and the single-Engineer run |
| emirulasozdag | All file tools + `run_command` with path checks, byte caps, timeouts; M1 exit check: the pieces put together end to end on `main` |
| ceydayildizz | Workspace git: repo init, per-step commits, diffs, reading a finished run; `POST /api/runs`, `GET /api/runs/{id}`, event store, `WS /api/runs/{id}/events` with replay from `seq` |
| ilhannisanur | New-project page; run view with a live agent timeline from the WebSocket |

**Exit:** idea → a single Engineer agent builds files in the sandbox → visible live in the UI, end to end on `main`.

### M2 Full team — Dec 12–14

| Owner | Work |
|---|---|
| Life45 | Orchestrator phases; gates; fix loops; iteration cap; budget stop; M2 exit check: 3 benchmark specs green through the UI |
| emirulasozdag | DAG scheduler with parallel engineers and file ownership; test-report parsing for pytest and `node --test`; first 5 benchmark specs + hidden tests + scorer |
| ceydayildizz | PM, Architect, QA, Reviewer roles and prompts; ownership enforcement in write tools; approvals, answers, cancel, files, diff endpoints |
| ilhannisanur | Phase stepper, approval and question dialogs, task board, file tree + code viewer + diff, tests panel, cost meter |

**Exit:** 3 benchmark specs finish green end to end through the UI.

### M3 Evaluation & hardening — Dec 15–16

| Owner | Work |
|---|---|
| Life45 | Prompt tuning on failing benchmark cases; single-agent baseline mode for the ablation |
| emirulasozdag | Remaining benchmark specs; `eval/run_eval.py` matrix; CSV + charts |
| ceydayildizz | Download zip, run history endpoint; readable error states end to end; feature freeze check |
| ilhannisanur | Run history page; error and empty states; UI polish; capture screenshots for the report |
| Stretch | Web-app scenario: Life45 exposes one sandbox port, ceydayildizz proxies it through the API, ilhannisanur shows it as a preview in the UI |

**Feature freeze: Dec 16, 20:00.** After it, only bug fixes merge.

**Exit:** eval CSV and charts committed in `docs/report/`; screenshots captured; no open bugs that block the demo.

### M4 Report & slides — Dec 17–18

| Owner | Work |
|---|---|
| All | Each person drafts their report sections by Dec 17, 20:00 (section numbers from the report outline below) |
| Life45 | Sections 5–6: agents, orchestration, prompting and structured outputs; edits the whole report for consistency |
| emirulasozdag | Section 4 requirements; sections 5–6: tools, sandbox, safety and parallelism; section 7 evaluation |
| ceydayildizz | Sections 1–3: abstract, introduction, related work; section 5: API and persistence; section 8 limitations |
| ilhannisanur | Section 5: UI; builds the deck (≤15 slides) |
| All | Review both on Dec 18 morning; submitter uploads by 18:00 |

**Exit:** report and .pptx submitted on Teams.

### M5 Demo readiness — Dec 19 → our slot

- Choose 2 demo ideas that run green reliably; script the narration.
- Time split for a 15-minute slot: ~4 min slides, ~9 min live demo, ~2 min Q&A.
- Record a backup video of one full run in case the venue network fails.
- Two full timed rehearsals under 15 minutes.
- Check the presentation laptop: Docker running, sandbox image pulled, API credentials working, stack started before the slot.

## Report outline

1. Abstract
2. Introduction and motivation
3. Related work (MetaGPT, ChatDev, SWE-agent, AutoGen)
4. Requirements
5. Architecture: agents, orchestration, tools, sandbox, communication
6. Implementation: prompting, structured outputs, parallelism, safety
7. Evaluation: benchmark, ablations, cost
8. Limitations and future work
9. Team contributions
10. References

## Slide outline (13 slides)

1. Title and team
2. Problem and motivation
3. Related work
4. System overview diagram
5. The agent roles
6. Orchestration and feedback loops
7. Tools and sandbox safety
8. Parallel engineers and file ownership
9. UI tour (screenshots)
10. Evaluation results
11. Ablations and cost
12. Limitations and lessons
13. Live demo + Q&A

## Risks & mitigations

| Risk | Mitigation |
|---|---|
| API cost or rate limits during development and the demo | Per-run budget cap; small specs during development; cost shown live; team budget agreed in M0 |
| Flaky live demo | Two rehearsed demo ideas; recorded backup video; auto-approve to keep pace |
| Docker on Windows machines | Docker Desktop with WSL2 installed in M0; part of the M0 exit check |
| Parallel engineers overwrite each other's files | File-ownership enforcement in tools; git commit per step |
| Agents loop forever | Iteration cap, budget stop, per-command timeouts |
| Report is due before the demo | Feature freeze Dec 16 so results and screenshots exist by Dec 17 |
