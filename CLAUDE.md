# CLAUDE.md — instructions for coding agents on this repo

This repo is a SENG 481 course project: a multi-agent "AI software development team". Read these before changing anything:

- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md): what the system must do
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): design, contracts, API, Claude API usage
- [docs/MILESTONES.md](docs/MILESTONES.md): ownership and schedule
- [CONTRIBUTING.md](CONTRIBUTING.md): branch, PR, and review rules

## Module boundaries

| Path | Owner | Notes |
|---|---|---|
| `backend/app/schemas/` | all | Frozen contracts. Do not change unless the task says so explicitly. |
| `backend/app/llm/`, `agents/`, `orchestrator/` | Life45 | Claude tool loop, role prompts and config, phases and scheduler |
| `backend/app/tools/`, `sandbox/`, `sandbox/Dockerfile`, `eval/` | emirulasozdag | Agent tools, Docker sandbox, benchmark |
| `backend/app/api/`, `store/`, `main.py`, `config.py`, `export_openapi.py`, `docker-compose.yml`, `.github/` | ceydayildizz | HTTP/WS API, persistence, CI |
| `frontend/` | ilhannisanur | React UI |

Some issues cross these areas, and then the issue's assignee owns the files listed under **Files** in that issue: #4 workspace git (`sandbox/workspace.py`, ceydayildizz), #10 PM/Architect/QA/Reviewer roles (`agents/`, ceydayildizz), #12 DAG scheduler (`orchestrator/scheduler.py`, emirulasozdag), #13 ownership checks in the write tools (`tools/`, ceydayildizz), #26 sandbox preview port (`sandbox/`, Life45). See [docs/MILESTONES.md § Team & ownership](docs/MILESTONES.md#team--ownership).

Only edit files inside the area your task belongs to: the path table above, or the **Files** of the issue you are working on. If the task needs a change elsewhere, stop and say so.

## Commands

Backend (from `backend/`):

```
uv sync
uv run ruff check .
uv run mypy app
uv run pytest -m "not llm and not docker"   # what CI's backend job runs
uv run pytest -m docker                     # needs Docker and the sandbox image
uv run pytest -m llm                        # calls the Claude API
uv run fastapi dev app/main.py
uv run python -m app.llm.check_access       # verifies your Claude credentials
uv run python -m app.export_openapi ../frontend/src/api/openapi.json
```

After changing anything in `backend/app/schemas/` or a route, run the export above and then `npm run gen:api` in `frontend/`, and commit both generated files. CI fails when they are stale.

Frontend (from `frontend/`):

```
npm install
npm run gen:api     # regenerate src/api/schema.ts from src/api/openapi.json
npm run typecheck
npm run build
npm run dev         # http://localhost:5173, proxies /api to the backend on :8000
```

Whole stack: `docker compose up --build` (UI on http://localhost:8080, API on :8000). The sandbox image is built by the same command; to rebuild it alone: `docker build -t devteam-sandbox:latest sandbox`.

## Rules

- **No placeholders.** No stubs, mock implementations, hardcoded demo data, or `TODO`/`FIXME` markers. If something cannot be implemented correctly with the information available, stop and ask.
- **Fail loudly.** Do not catch errors to return synthetic results. Propagate them; the orchestrator turns unrecoverable errors into a failed run with a readable reason.
- **No over-abstraction.** No interfaces, base classes, factories, or registries for things with one implementation. Agent roles are data (`roles.py`) run by one `run_agent()` function.
- **No backwards compatibility.** Breaking changes are free during development; delete old code instead of keeping it alongside new code.
- **User-facing UI.** Never show internal IDs, enum values, stack traces, or error codes. Map every internal state to plain wording.
- **Byte-cap unknown output.** Any command or tool output of unknown size is capped by bytes, both in your own shell commands and in the tools we give our agents.
- **Claude API.** Follow [ARCHITECTURE.md § Claude API usage](docs/ARCHITECTURE.md#claude-api-usage): `claude-opus-5-5`, streaming, strict tools with `tool_choice` auto, append-only history, `stop_reason` checked before reading content.
- **Secrets.** Never write API keys into code, tests, fixtures, logs, or the sandbox.
- **Tests.** New backend logic comes with pytest tests. Tests that call the real Claude API or Docker are marked (`@pytest.mark.llm`, `@pytest.mark.docker`) so CI can run the rest without credentials.
