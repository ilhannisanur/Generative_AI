# Benchmark

Small project specs for evaluating the agent team, each with hidden acceptance tests the agents never see. See [ARCHITECTURE.md § Evaluation](../docs/ARCHITECTURE.md#evaluation).

| Path | Contents |
|---|---|
| `specs/<name>.md` | The idea and constraints, exactly as a user would type them into the New project form. Each names the module, functions or CLI the hidden tests use. |
| `hidden_tests/<name>/` | pytest suite run from the workspace root. Never copied into a run's workspace while the run is going. |
| `reference/<name>/` | Hand-written solution. It passes its hidden suite, so a failing score means the agents failed, not the test. |
| `score.py` | The scorer. |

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
