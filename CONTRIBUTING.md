# Contributing

How the four of us, and the AI coding agents each of us uses, work on this repo without stepping on each other. Ownership and dates are in [docs/MILESTONES.md](docs/MILESTONES.md).

## Workflow

1. **Issue first.** Every piece of work is a GitHub issue on the project board, with a workstream label (`brain`, `execution`, `platform`, `frontend`, `docs`) and a milestone (`M0`–`M5`).
2. **One issue → one branch → one small PR.** Branch names: `<owner-initials>/<issue-number>-<short-slug>`, for example `bk/12-ws-event-replay`.
3. **Stay in your directories.** Change only what your workstream owns. If you need a change in someone else's area, open an issue for them or pair on it.
4. **Integrate daily.** Rebase on `main` at least once a day and merge small PRs often. No long-lived branches.
5. **Board columns:** Backlog → In progress → Review → Done. Move your own cards.

## Pull requests

- CI must be green: `ruff`, `mypy`, `pytest`, `tsc`, `vite build`.
- At least **one approving review from another owner**. Nobody merges their own PR.
- The PR description says what changed, why, and how it was tested (commands run, screenshots for UI changes).
- Squash-merge into `main`.

## Contracts

`backend/app/schemas/` and the API surface are frozen after M0. A change to them needs:

- a PR that touches only the contract (plus the minimal code to keep CI green), and
- approval from **every** owner whose code uses the changed model.

Frontend types are regenerated from the OpenAPI document in the same PR.

## Working with AI coding agents

- Read [CLAUDE.md](CLAUDE.md); it is the instruction file every coding agent on this repo loads.
- Run your agent on your own branch or git worktree, never directly on `main`.
- You are responsible for everything your agent writes: read the diff before you open the PR.
- Do not let an agent edit contracts, CI, or another workstream's directories as a side effect of your task.

## Daily sync

15 minutes each day (or async in the group chat): what I finished, what I'm doing next, what blocks me.

## Secrets

- API credentials go in `backend/.env` (gitignored) or your `ant auth login` profile.
- Never commit keys, never paste them into issues, PRs, or the chat.
