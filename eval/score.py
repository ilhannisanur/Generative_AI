"""Score a finished run, or a reference solution, against a benchmark spec's hidden tests.

The workspace is copied into a fresh sandbox (a run's own volume is only read, never
changed), the hidden tests are added under devteam_hidden_tests/, and they are run with
`run_tests`. See eval/README.md for the commands.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL_DIR.parent / "backend"))

import docker  # noqa: E402

from app.config import Settings, get_settings  # noqa: E402
from app.sandbox.container import (  # noqa: E402
    SANDBOX_USER,
    WORKSPACE,
    Sandbox,
    volume_name,
)
from app.sandbox.testrun import TestRun, run_tests  # noqa: E402
from app.tools import ToolContext, execute_tool  # noqa: E402

SPECS_DIR = EVAL_DIR / "specs"
HIDDEN_TESTS_DIR = EVAL_DIR / "hidden_tests"
REFERENCE_DIR = EVAL_DIR / "reference"
HIDDEN_DIR_IN_WORKSPACE = "devteam_hidden_tests"
TEST_COMMAND = f"python -m pytest -p no:cacheprovider {HIDDEN_DIR_IN_WORKSPACE}"
TEST_TIMEOUT_S = 300


def spec_names() -> list[str]:
    return sorted(path.stem for path in SPECS_DIR.glob("*.md"))


def _local_files(directory: Path) -> dict[str, str]:
    """Text files under `directory`, keyed by their POSIX path relative to it."""
    if not directory.is_dir():
        raise FileNotFoundError(f"{directory} does not exist")
    return {
        path.relative_to(directory).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(directory.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def _write_files(sandbox: Sandbox, files: dict[str, str], prefix: str) -> None:
    ctx = ToolContext(sandbox=sandbox, owned_files=None)
    for path, content in files.items():
        output = asyncio.run(
            execute_tool("write_file", {"path": prefix + path, "content": content}, ctx)
        )
        if output.is_error:
            raise RuntimeError(f"Could not write {prefix + path} for scoring: {output.text}")


def _copy_volume(client: docker.DockerClient, settings: Settings, source: str, target: str) -> None:
    """Copy every file of volume `source` into volume `target`, mounting `source` read-only."""
    client.volumes.get(source)  # raises docker.errors.NotFound for an unknown run
    client.containers.run(
        settings.sandbox_image,
        ["cp", "-a", "/src/.", f"{WORKSPACE}/"],
        volumes={
            source: {"bind": "/src", "mode": "ro"},
            target: {"bind": WORKSPACE, "mode": "rw"},
        },
        user=SANDBOX_USER,
        network_disabled=True,
        read_only=True,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges"],
        remove=True,
    )


def score(
    client: docker.DockerClient,
    settings: Settings,
    spec: str,
    *,
    run_id: str | None = None,
) -> TestRun:
    """Run the hidden tests of `spec` against a run's workspace, or with `run_id=None`
    against the spec's reference solution."""
    if spec not in spec_names():
        raise ValueError(f"Unknown spec {spec!r}. Known specs: {', '.join(spec_names())}")
    hidden_tests = _local_files(HIDDEN_TESTS_DIR / spec)
    reference = _local_files(REFERENCE_DIR / spec) if run_id is None else {}
    score_id = f"score-{uuid.uuid4().hex[:12]}"
    sandbox: Sandbox | None = None
    try:
        if run_id is not None:
            _copy_volume(client, settings, volume_name(run_id), volume_name(score_id))
        sandbox = Sandbox.create(client, settings, score_id)
        _write_files(sandbox, reference, "")
        _write_files(sandbox, hidden_tests, f"{HIDDEN_DIR_IN_WORKSPACE}/")
        return run_tests(sandbox, TEST_COMMAND, TEST_TIMEOUT_S)
    finally:
        if sandbox is not None:
            sandbox.remove()
        for volume in client.volumes.list(filters={"name": volume_name(score_id)}):
            volume.remove(force=True)


def _report(spec: str, result: TestRun) -> None:
    print(f"{spec}: {result.passed} passed, {result.failed} failed")
    for failure in result.failures:
        print(f"  FAILED {failure.test}")
        for line in failure.message.splitlines():
            print(f"    {line}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="score.py", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="score a finished run's workspace")
    run.add_argument("run_id")
    run.add_argument("spec", choices=spec_names())
    reference = commands.add_parser("reference", help="score the reference solutions")
    reference.add_argument("specs", nargs="*", metavar="spec", help="default: every spec")
    args = parser.parse_args(argv)
    if args.command == "reference":
        unknown = sorted(set(args.specs) - set(spec_names()))
        if unknown:
            parser.error(f"unknown specs: {', '.join(unknown)}; known: {', '.join(spec_names())}")

    client = docker.from_env()
    settings = get_settings()
    try:
        if args.command == "run":
            jobs = [(args.spec, args.run_id)]
        else:
            jobs = [(spec, None) for spec in (args.specs or spec_names())]
        failed = 0
        for spec, run_id in jobs:
            result = score(client, settings, spec, run_id=run_id)
            _report(spec, result)
            failed += result.failed
    finally:
        client.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
