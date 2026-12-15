# Benchmark

Small project specs for evaluating the agent team, each with hidden acceptance tests the agents never see. See [ARCHITECTURE.md § Evaluation](../docs/ARCHITECTURE.md#evaluation).

| Path | Contents |
|---|---|
| `specs/<name>.md` | The idea and constraints, exactly as a user would type them into the New project form. Each names the module, functions or CLI the hidden tests use. |
| `hidden_tests/<name>/` | pytest suite run from the workspace root. Never copied into a run's workspace while the run is going. |
| `reference/<name>/` | Hand-written solution. It passes its hidden suite, so a failing score means the agents failed, not the test. |
| `score.py` | The scorer. |
| `run_eval.py` | Runs the evaluation matrix and writes `docs/report/eval.csv`. |
| `charts.py` | Draws the report charts from that CSV. |

Specs: `csv_stats`, `expense_splitter`, `lru_cache`, `markdown_to_html`, `rate_limiter`, `tip_calculator_page` (a small web page: HTML checked with Python's parser, `tip.js` run in Node), `todo_cli`, `url_shortener`, `word_freq`.

## Scoring

The scorer needs Docker and the sandbox image (`docker build -t devteam-sandbox:latest sandbox`). Run it from `backend/`.

Score a finished run against a spec, by its run id:

```
uv run python ../eval/score.py run <run_id> <spec>
```

Check the reference solutions (all specs, or the ones named):

```
uv run python ../eval/score.py reference [spec ...]
```

For each spec it prints `<spec>: <n> passed, <n> failed` and the failing tests with their messages. The exit code is 0 only when nothing failed.

### How it works

1. A fresh sandbox gets a new volume. For a run, a short-lived helper container mounts the run's volume read-only and copies its files into the new volume, so the run's own workspace is never changed. For `reference`, the reference solution is written instead.
2. The hidden tests are written to `devteam_hidden_tests/` in that workspace.
3. `python -m pytest -p no:cacheprovider devteam_hidden_tests` runs from the workspace root through `app.sandbox.testrun.run_tests`. Collection errors, such as a missing module, and timeouts count as failures.
4. The sandbox and its volume are removed.

`score()` in `score.py` is the same step as a function, for the evaluation matrix.

## Evaluation matrix

`run_eval.py` runs every spec in every mode, a number of times each, with auto-approve. It calls the Claude API, so it costs money. Before starting it prints how many runs are left and their estimated cost, and asks. Run it from `backend/` with the same credentials as the backend and the sandbox image built:

```
uv run python ../eval/run_eval.py --repeats 3
```

| Option | Default | Meaning |
|---|---|---|
| `--specs` | every spec | Specs to run, each named once |
| `--modes` | every mode | Modes to run, each named once |
| `--repeats` | 1 | Runs per spec and mode |
| `--budget-usd` | 5.0 | Spending limit of each run, checked like the run settings (above 0, at most 50) |
| `--max-iterations` | 3 | Build, test and review rounds per run (1 to 5) |
| `--cost-per-run` | 1.0 | Estimate per run, a finite number of at least 0, while the CSV has no finished runs; after that, the mean cost of the finished runs is used |
| `--csv` | `docs/report/eval.csv` | Where rows are appended |
| `--yes` | off | Start without asking |

Modes, the ablations of [ARCHITECTURE.md § Evaluation](../docs/ARCHITECTURE.md#evaluation):

| Mode | Who does the work |
|---|---|
| `team` | The full team (PM, Architect, Engineers, QA, Reviewer) with 2 parallel engineers |
| `team-1-engineer` | The full team with 1 engineer |
| `no-reviewer` | The team without the Reviewer, with 2 parallel engineers: the run ends when the tests pass |
| `single-agent` | One agent with every workspace tool builds and tests the whole idea; failing tests come back to it as fix rounds |

The API always runs the full team. The other teams are reached only through the orchestrator (`execute_run(run_id, team)`), which is why the evaluation runs in this process.

Each run goes through the real orchestrator in this process and is stored in the backend's local database. The run's clarifying questions get a fixed "no further preference" answer, and the final result is accepted. When the run ends, its workspace is scored against the hidden tests and one row is appended to the CSV. Rows already in the CSV are skipped, so after an interruption the same command continues where it stopped. A run interrupted halfway has no row and is run again.

One CSV is one experiment. Every row records its conditions: the mode's team and parallel engineers, `--budget-usd`, `--max-iterations`, and a SHA-256 of the spec file and its hidden tests. Before anything is asked or spent, the runner checks every row in the CSV against the current options, modes and specs. If any differs, it stops with exit code 2 and names the rows. Use the same options, or move the CSV away to start a new evaluation. A plan with nothing in it (no specs) is an error, not "every run is done".

CSV columns, one row per run:

| Column | Meaning |
|---|---|
| `spec`, `mode`, `repeat` | Which run of the matrix this is |
| `team`, `max_parallel_engineers` | The orchestrator team and engineers the mode ran with |
| `budget_usd`, `max_iterations` | The run's spending limit and round cap |
| `spec_sha256` | SHA-256 of the spec file and its hidden tests at the time of the run |
| `run_id` | The run, for `score.py run` and the run page |
| `status`, `failure_reason` | How the run ended |
| `hidden_passed`, `hidden_failed`, `hidden_pass_rate` | Hidden-test result of the final workspace, also for failed runs; the rate is not rounded |
| `tests_green` | Whether the team's own last test run passed |
| `fix_rounds` | Rounds after the first build, caused by failing tests or review changes. For a run that succeeded, the rounds it took to get to green |
| `input_tokens`, `output_tokens` | Every Claude response of the run; input includes cached and cache-write tokens |
| `cost_usd` | The run's cost |
| `wall_clock_s` | Seconds from creating the run to its end |
| `human_interventions` | Clarifying questions asked, plus any gate other than the final one |

### Charts

`charts.py` writes three charts next to the CSV, one bar per mode, each labelled with its number of runs:

- `pass_rate.png`: the mean hidden-test pass rate. Each run's rate is computed from its passed and failed counts, and only the label is rounded.
- `cost.png`: the mean cost per run.
- `fix_rounds.png`: the mean fix rounds to green, over the runs whose tests went green only. The label gives that number of runs, or "no green run".

It needs matplotlib, which the backend does not depend on, so it is added for this command only:

```
uv run --with matplotlib python ../eval/charts.py
```
