# AI Software Development Team

SENG 481 – Introduction to Generative AI, final project.

Describe a small software product in a few sentences, and a team of LLM agents builds it: a **PM** writes the spec, an **Architect** designs it and splits the work into tasks, **Engineers** implement the tasks in parallel inside a sandbox, **QA** writes and runs tests, and a **Reviewer** checks the result. You watch them work live in a web UI, approve the spec and design, and download the tested codebase.

Built with Python (FastAPI), React, Docker, and the Claude API.

## Quick start

Needs Docker Desktop (with WSL2 on Windows). For local development also `uv` and Node 24.

1. Claude credentials: copy `backend/.env.example` to `backend/.env` and set `ANTHROPIC_API_KEY`. For running the backend directly you can use `ant auth login` instead.
2. Start everything:

   ```
   docker compose up --build
   ```

3. Open http://localhost:8080. The "Your setup" panel shows whether storage, Docker and the sandbox are ready.

Check your Claude access from `backend/`:

```
uv sync
uv run python -m app.llm.check_access
```

More commands are in [CLAUDE.md](CLAUDE.md#commands).

## Documents

| Document | Contents |
|---|---|
| [Requirements](docs/REQUIREMENTS.md) | Functional and non-functional requirements, scope |
| [Architecture](docs/ARCHITECTURE.md) | System design, agent roles, contracts, API, evaluation |
| [Milestones](docs/MILESTONES.md) | Timeline, ownership, deliverables, report and slide outlines |
| [Contributing](CONTRIBUTING.md) | Branch, PR, review, and board rules |
| [CLAUDE.md](CLAUDE.md) | Working rules for AI coding agents on this repo |

## Key dates

- **Dec 18, 2026, 23:59**: report and .pptx due on Teams
- **Dec 21, 2026 – Jan 3, 2027**: presentations and live demo
