"""Run the evaluation matrix: benchmark specs x modes x repeats, with auto-approve.

Each run goes through the real orchestrator in this process, against the Claude API and the
local Docker sandbox. When it ends, its workspace is scored against the spec's hidden tests
and one row is appended to the CSV. Rows already in the CSV are skipped, so an interrupted
evaluation resumes where it stopped. See eval/README.md for the commands.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import dataclasses
import hashlib
import math
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL_DIR.parent / "backend"))
sys.path.insert(0, str(EVAL_DIR))

import docker  # noqa: E402
from score import HIDDEN_TESTS_DIR, SPECS_DIR, score, spec_names  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.orchestrator.run import Team, execute_run, resolve_gate, submit_answers  # noqa: E402
from app.sandbox.testrun import TestRun  # noqa: E402
from app.schemas.events import Event  # noqa: E402
from app.schemas.run import (  # noqa: E402
    Answer,
    AnswersRequest,
    FinalApproval,
    RunCreate,
    RunDetail,
    RunSettings,
)
from app.store import runs  # noqa: E402
from app.store.db import create_tables  # noqa: E402
from app.store.events import stream_events  # noqa: E402

DEFAULT_CSV = EVAL_DIR.parent / "docs" / "report" / "eval.csv"


@dataclass(frozen=True)
class Mode:
    """Who does the work (the orchestrator's team) and how many engineers run at once."""

    team: Team
    max_parallel_engineers: int


# The ablations of ARCHITECTURE § Evaluation. The single agent works alone, so the number
# of parallel engineers does not apply to it; it is recorded as 1.
MODES: dict[str, Mode] = {
    "team": Mode(team="full", max_parallel_engineers=2),
    "team-1-engineer": Mode(team="full", max_parallel_engineers=1),
    "no-reviewer": Mode(team="no_reviewer", max_parallel_engineers=2),
    "single-agent": Mode(team="single_agent", max_parallel_engineers=1),
}

# Given to every clarifying question the PM asks. The specs are meant to be complete, so a
# question counts as a human intervention.
QUESTION_ANSWER = (
    "No further preference. Decide what fits the idea and the constraints best, and keep "
    "every stated constraint exactly."
)


@dataclass(frozen=True)
class Job:
    spec: str
    mode: str
    repeat: int

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.spec, self.mode, self.repeat)


@dataclass(frozen=True)
class EvalRow:
    spec: str
    mode: str
    repeat: int
    # The conditions of the run. Resuming refuses a CSV made under other conditions, so one
    # CSV is one experiment.
    team: str
    max_parallel_engineers: int
    budget_usd: float
    max_iterations: int
    spec_sha256: str
    run_id: str
    status: str
    failure_reason: str
    hidden_passed: int
    hidden_failed: int
    hidden_pass_rate: float
    tests_green: bool
    fix_rounds: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    wall_clock_s: float
    human_interventions: int


CSV_FIELDS = [field.name for field in dataclasses.fields(EvalRow)]


# --- specs and the matrix --------------------------------------------------------------------


def parse_spec(text: str) -> tuple[str, str]:
    """The idea and constraints of a spec file, as a user would type them into the form."""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        heading = re.fullmatch(r"## (.+)", line.strip())
        if heading:
            current = sections.setdefault(heading.group(1).strip().lower(), [])
        elif current is not None:
            current.append(line)
    if "idea" not in sections or "constraints" not in sections:
        raise ValueError("A spec needs an '## Idea' and a '## Constraints' section")
    idea = "\n".join(sections["idea"]).strip()
    constraints = "\n".join(sections["constraints"]).strip()
    if not idea or not constraints:
        raise ValueError("A spec's '## Idea' and '## Constraints' sections must not be empty")
    return idea, constraints


def spec_sha256(spec: str) -> str:
    """SHA-256 of the spec file and its hidden tests, so a changed benchmark is noticed."""
    digest = hashlib.sha256((SPECS_DIR / f"{spec}.md").read_bytes())
    hidden_dir = HIDDEN_TESTS_DIR / spec
    for path in sorted(hidden_dir.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(b"\0" + path.relative_to(hidden_dir).as_posix().encode() + b"\0")
            digest.update(path.read_bytes())
    return digest.hexdigest()


def run_create(spec: str, mode: str, budget_usd: float, max_iterations: int) -> RunCreate:
    idea, constraints = parse_spec((SPECS_DIR / f"{spec}.md").read_text(encoding="utf-8"))
    settings = RunSettings(
        auto_approve=True,
        budget_usd=budget_usd,
        max_iterations=max_iterations,
        max_parallel_engineers=MODES[mode].max_parallel_engineers,
    )
    return RunCreate(idea=idea, constraints=constraints, settings=settings)


def plan_jobs(specs: list[str], modes: list[str], repeats: int) -> list[Job]:
    """Every spec x mode x repeat. Names given twice are refused: each would be a paid run."""
    for kind, names in (("spec", specs), ("mode", modes)):
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"Each {kind} can be named only once: {', '.join(repeated)}")
    return [
        Job(spec, mode, repeat)
        for spec in specs
        for mode in modes
        for repeat in range(1, repeats + 1)
    ]


def read_rows(path: Path) -> list[EvalRow]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != CSV_FIELDS:
            raise ValueError(
                f"{path} has the columns {reader.fieldnames}, expected {CSV_FIELDS}. "
                "Move it away to start a new evaluation."
            )
        return [_row_from_csv(record) for record in reader]


def _row_from_csv(record: dict[str, str]) -> EvalRow:
    values: dict[str, object] = {}
    for field in dataclasses.fields(EvalRow):
        raw = record[field.name]
        if field.type == "int":
            values[field.name] = int(raw)
        elif field.type == "float":
            values[field.name] = float(raw)
        elif field.type == "bool":
            if raw not in ("True", "False"):
                raise ValueError(f"{field.name} must be True or False, not {raw!r}")
            values[field.name] = raw == "True"
        else:
            values[field.name] = raw
    return EvalRow(**values)  # type: ignore[arg-type]


def _last_byte(path: Path) -> bytes:
    with path.open("rb") as file:
        file.seek(-1, 2)
        return file.read(1)


def append_row(path: Path, row: EvalRow) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    # A last line without its newline would be glued to the new record.
    needs_newline = not new_file and _last_byte(path) != b"\n"
    with path.open("a", newline="", encoding="utf-8") as file:
        if needs_newline:
            file.write("\r\n")
        writer = csv.DictWriter(file, fieldnames=CSV_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerow(dataclasses.asdict(row))


def condition_problems(rows: list[EvalRow], budget_usd: float, max_iterations: int) -> list[str]:
    """How the rows' conditions differ from the current options, modes and specs."""
    problems = []
    hashes: dict[str, str] = {}
    known_specs = set(spec_names())
    for row in rows:
        where = f"{row.spec} / {row.mode} / repeat {row.repeat}"
        if row.budget_usd != budget_usd:
            problems.append(f"{where} ran with --budget-usd {row.budget_usd}")
        if row.max_iterations != max_iterations:
            problems.append(f"{where} ran with --max-iterations {row.max_iterations}")
        mode = MODES.get(row.mode)
        if mode is None:
            problems.append(f"{where} is a mode that no longer exists")
        elif (row.team, row.max_parallel_engineers) != (mode.team, mode.max_parallel_engineers):
            problems.append(f"{where} ran the mode with other settings")
        if row.spec not in known_specs:
            problems.append(f"{where} is a spec that no longer exists")
        else:
            if row.spec not in hashes:
                hashes[row.spec] = spec_sha256(row.spec)
            if row.spec_sha256 != hashes[row.spec]:
                problems.append(f"{where} ran an earlier version of the spec or its hidden tests")
    return problems


def pending_jobs(jobs: list[Job], done: Iterable[EvalRow]) -> list[Job]:
    finished = {(row.spec, row.mode, row.repeat) for row in done}
    return [job for job in jobs if job.key not in finished]


def cost_per_run(done: list[EvalRow], default_usd: float) -> tuple[float, str]:
    """The cost estimate for one run, and where it comes from."""
    if not done:
        return default_usd, "--cost-per-run"
    return sum(row.cost_usd for row in done) / len(done), f"the mean of {len(done)} finished runs"


# --- metrics ---------------------------------------------------------------------------------


@dataclass
class RunTally:
    """What the CSV needs from a run's events, counted as they stream past."""

    input_tokens: int = 0
    output_tokens: int = 0
    human_interventions: int = 0
    events: int = 0

    def add(self, event: Event) -> None:
        self.events += 1
        payload = event.payload
        if payload.type == "usage":
            self.input_tokens += (
                payload.input_tokens
                + payload.cache_read_input_tokens
                + payload.cache_creation_input_tokens
            )
            self.output_tokens += payload.output_tokens
        elif payload.type == "questions_asked":
            self.human_interventions += len(payload.questions)
        elif payload.type == "gate_opened" and payload.gate != "final":
            self.human_interventions += 1


def eval_row(
    job: Job, detail: RunDetail, tally: RunTally, hidden: TestRun, spec_hash: str
) -> EvalRow:
    """One CSV row from a finished run, its event tally and its hidden-test result."""
    if detail.finished_at is None:
        raise ValueError(f"Run {detail.id} has not finished")
    total = hidden.passed + hidden.failed
    if total == 0:
        raise ValueError(f"The hidden tests of {job.spec} ran no test for run {detail.id}")
    report = detail.test_report
    return EvalRow(
        spec=job.spec,
        mode=job.mode,
        repeat=job.repeat,
        team=MODES[job.mode].team,
        max_parallel_engineers=detail.settings.max_parallel_engineers,
        budget_usd=detail.settings.budget_usd,
        max_iterations=detail.settings.max_iterations,
        spec_sha256=spec_hash,
        run_id=detail.id,
        status=detail.status,
        failure_reason=detail.failure_reason or "",
        hidden_passed=hidden.passed,
        hidden_failed=hidden.failed,
        hidden_pass_rate=hidden.passed / total,
        tests_green=report is not None and report.failed == 0,
        fix_rounds=max((task.iteration for task in detail.tasks), default=0),
        input_tokens=tally.input_tokens,
        output_tokens=tally.output_tokens,
        cost_usd=round(detail.cost_usd, 6),
        wall_clock_s=round((detail.finished_at - detail.created_at).total_seconds(), 1),
        human_interventions=tally.human_interventions,
    )


# --- running ---------------------------------------------------------------------------------


async def drive_run(run_id: str, team: Team) -> RunTally:
    """Runs the orchestrator for `run_id` with `team` to its end and tallies its events.

    Clarifying questions get QUESTION_ANSWER and the final gate is accepted, as the user
    would in the UI. Other gates do not open with auto-approve.
    """
    tally = RunTally()

    async def follow() -> None:
        async for event in stream_events(run_id, 0):
            tally.add(event)
            payload = event.payload
            if payload.type == "questions_asked":
                answers = [
                    Answer(question_id=question.id, text=QUESTION_ANSWER)
                    for question in payload.questions
                ]
                await submit_answers(run_id, AnswersRequest(answers=answers))
            elif payload.type == "gate_opened":
                if payload.gate != "final":
                    raise RuntimeError(f"Run {run_id} opened the {payload.gate} gate")
                await resolve_gate(run_id, FinalApproval(gate="final"))

    run_task = asyncio.create_task(execute_run(run_id, team), name=f"eval-run-{run_id}")
    follower = asyncio.create_task(follow(), name=f"eval-follow-{run_id}")
    try:
        # execute_run raises only when it could not record the run's outcome; the event
        # stream would then never end, so whichever finishes first is checked.
        await asyncio.wait({run_task, follower}, return_when=asyncio.FIRST_COMPLETED)
        if run_task.done():
            run_task.result()
        await follower
        await run_task
    finally:
        for task in (run_task, follower):
            task.cancel()
        await asyncio.gather(run_task, follower, return_exceptions=True)
    return tally


async def run_job(
    job: Job, client: docker.DockerClient, budget_usd: float, max_iterations: int
) -> EvalRow:
    spec_hash = spec_sha256(job.spec)
    create = run_create(job.spec, job.mode, budget_usd, max_iterations)
    run = await asyncio.to_thread(runs.create_run, create)
    tally = await drive_run(run.id, MODES[job.mode].team)
    detail = await asyncio.to_thread(runs.get_run_detail, run.id)
    if detail is None:
        raise RuntimeError(f"Run {run.id} disappeared from the database")
    hidden = await asyncio.to_thread(score, client, get_settings(), job.spec, run_id=run.id)
    # The row must describe the spec and hidden tests the run and the score really used.
    if spec_sha256(job.spec) != spec_hash:
        raise RuntimeError(
            f"The spec or hidden tests of {job.spec} changed during run {run.id}, so its "
            "score is not written. Keep eval/ unchanged while the evaluation runs."
        )
    return eval_row(job, detail, tally, hidden, spec_hash)


async def run_jobs(jobs: list[Job], csv_path: Path, budget_usd: float, max_iterations: int) -> None:
    """Runs the jobs one after another, appending each row as soon as it is scored."""
    await asyncio.to_thread(create_tables)
    client = docker.from_env()
    try:
        for number, job in enumerate(jobs, start=1):
            print(f"[{number}/{len(jobs)}] {job.spec} / {job.mode} / repeat {job.repeat}")
            row = await run_job(job, client, budget_usd, max_iterations)
            append_row(csv_path, row)
            print(
                f"  {row.status}: hidden tests {row.hidden_passed}/"
                f"{row.hidden_passed + row.hidden_failed}, ${row.cost_usd:.2f}, "
                f"{row.fix_rounds} fix rounds, {row.wall_clock_s:.0f} s"
            )
    finally:
        client.close()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="run_eval.py", description=__doc__)
    parser.add_argument("--specs", nargs="+", choices=spec_names(), default=spec_names())
    parser.add_argument("--modes", nargs="+", choices=list(MODES), default=list(MODES))
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--budget-usd", type=float, default=RunSettings().budget_usd)
    parser.add_argument("--max-iterations", type=int, default=RunSettings().max_iterations)
    parser.add_argument(
        "--cost-per-run",
        type=float,
        default=1.0,
        help="estimate in US dollars for one run while the CSV has no finished runs",
    )
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--yes", action="store_true", help="start without asking")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    if not math.isfinite(args.cost_per_run) or args.cost_per_run < 0:
        parser.error("--cost-per-run must be a finite number of at least 0")
    try:
        # The same checks a run's settings get, before anything is asked or spent.
        RunSettings(budget_usd=args.budget_usd, max_iterations=args.max_iterations)
        plan = plan_jobs(args.specs, args.modes, args.repeats)
    except ValueError as error:
        parser.error(str(error))
    if not plan:
        parser.error(f"There is nothing to run: no specs in {SPECS_DIR}")

    done = read_rows(args.csv)
    problems = condition_problems(done, args.budget_usd, args.max_iterations)
    if problems:
        shown = "; ".join(problems[:5])
        more = f" (and {len(problems) - 5} more)" if len(problems) > 5 else ""
        print(
            f"{args.csv} was made under other conditions: {shown}{more}. Use the same "
            "options, or move the file away to start a new evaluation.",
            file=sys.stderr,
        )
        return 2
    todo = pending_jobs(plan, done)
    if not todo:
        print(f"Every run is already in {args.csv}.")
        return 0
    per_run, source = cost_per_run(done, args.cost_per_run)
    print(
        f"{len(todo)} runs to do ({len(done)} already in {args.csv}). "
        f"Estimated cost: ${per_run * len(todo):.2f} (${per_run:.2f} per run, from {source}); "
        f"each run stops at ${args.budget_usd:.2f}."
    )
    if not args.yes and input("Start? [y/N] ").strip().lower() != "y":
        print("Not started.")
        return 1

    asyncio.run(run_jobs(todo, args.csv, args.budget_usd, args.max_iterations))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
