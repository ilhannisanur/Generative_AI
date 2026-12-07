"""Ground-truth test runs: run a test command in the sandbox and parse its JUnit report.

Two runners are supported, the ones the Architect may choose: pytest and `node --test`.
Both write a JUnit XML report to a temporary file in the sandbox, which is read back and
parsed here. Results that a report cannot express (a timeout, a crash before any test ran,
no tests at all) become failures with a readable message, so a broken suite never looks
like "0 passed, 0 failed".
"""

from __future__ import annotations

import posixpath
import re
import shlex
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import ClassVar, Literal

from app.sandbox.container import WORKSPACE, CommandResult, Sandbox, _CappedBuffer

OUTPUT_LIMIT_BYTES = 16 * 1024
MESSAGE_LIMIT_BYTES = 2 * 1024
MAX_FAILURE_DETAILS = 50
MAX_REPORT_BYTES = 16 * 1024 * 1024
REPORT_READ_TIMEOUT_S = 30
SUPPORTED_RUNNERS = "pytest (`pytest ...` or `python -m pytest ...`) and `node --test ...`"

Runner = Literal["pytest", "node"]

_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


@dataclass(frozen=True)
class TestFailureDetail:
    __test__: ClassVar[bool] = False  # not a pytest test class

    test: str  # e.g. tests/test_app.py::test_add, or app.test.js > group > case
    message: str  # byte-capped, head + tail


@dataclass(frozen=True)
class TestRun:
    """Outcome of one test command.

    `failed` counts every failing test, including run-level failures such as a timeout.
    `failures` holds the details of at most MAX_FAILURE_DETAILS of them.
    """

    __test__: ClassVar[bool] = False  # not a pytest test class

    command: str
    exit_code: int
    passed: int
    failed: int
    failures: list[TestFailureDetail]
    output: str  # stdout and stderr, byte-capped, head + tail


def cap_bytes(text: str, limit: int) -> str:
    buffer = _CappedBuffer(limit)
    buffer.write(text.encode("utf-8"))
    return buffer.text()


def _runner_argv(command: str) -> tuple[Runner, list[str], list[str]]:
    """Split a test command into its runner, leading environment assignments and argv.

    Raises ValueError for any command that is not a plain pytest or `node --test` call.
    """
    unsupported = ValueError(
        f"Unsupported test command {command!r}. Supported runners: {SUPPORTED_RUNNERS}, "
        "as a single command without shell operators."
    )
    try:
        tokens = shlex.split(command)
    except ValueError as error:
        raise unsupported from error
    env: list[str] = []
    while tokens and _ENV_ASSIGNMENT.match(tokens[0]):
        env.append(tokens.pop(0))
    if not tokens:
        raise unsupported
    program = posixpath.basename(tokens[0])
    if program in ("pytest", "py.test"):
        return "pytest", env, tokens
    if re.fullmatch(r"python(3(\.\d+)?)?", program) and tokens[1:3] == ["-m", "pytest"]:
        return "pytest", env, tokens
    if program == "node" and "--test" in tokens[1:]:
        return "node", env, tokens
    raise unsupported


def _with_report(runner: Runner, argv: list[str], report: str) -> list[str]:
    if runner == "pytest":
        return [*argv, f"--junitxml={report}"]
    # Reporters pair with destinations in order: readable output to stdout, JUnit to file.
    return [
        argv[0],
        "--test-reporter=spec",
        "--test-reporter-destination=stdout",
        "--test-reporter=junit",
        f"--test-reporter-destination={report}",
        *argv[1:],
    ]


def _read_report(sandbox: Sandbox, report: str) -> str | None:
    """Return the report's XML and delete the file, or None if the runner wrote none."""
    quoted = shlex.quote(report)
    result = sandbox.exec(
        f"[ -f {quoted} ] || exit 3\ncat -- {quoted}\nrm -f -- {quoted}",
        REPORT_READ_TIMEOUT_S,
        2 * MAX_REPORT_BYTES,
    )
    if result.exit_code == 3:
        return None
    if result.exit_code != 0 or result.truncated:
        raise RuntimeError(
            f"Could not read the test report {report} (exit code {result.exit_code}, "
            f"truncated: {result.truncated}): {result.stderr.strip()}"
        )
    return result.stdout


def _failure_message(element: ET.Element) -> str:
    message = (element.get("message") or "").strip()
    body = (element.text or "").strip()
    if body and body != message:
        message = f"{message}\n{body}" if message else body
    return cap_bytes(
        message or f"Test reported a {element.tag} without a message.", MESSAGE_LIMIT_BYTES
    )


def _test_id(runner: Runner, case: ET.Element, suites: list[str]) -> str:
    name = case.get("name", "")
    if runner == "pytest":
        classname = case.get("classname", "")
        return f"{classname}::{name}" if classname else name
    file = case.get("file", "")
    if file.startswith(WORKSPACE + "/"):
        file = file[len(WORKSPACE) + 1 :]
    return " > ".join(part for part in [file, *suites, name] if part)


def parse_junit(runner: Runner, xml: str) -> tuple[int, list[TestFailureDetail]]:
    """Return the number of passed tests and the details of every failed test."""
    if "<!DOCTYPE" in xml:
        raise RuntimeError("The JUnit test report contains a DOCTYPE, which is not allowed")
    root = ET.fromstring(xml)  # noqa: S314  (no DOCTYPE, so no entity expansion)
    passed = 0
    failures: list[TestFailureDetail] = []

    def walk(element: ET.Element, suites: list[str]) -> None:
        nonlocal passed
        for child in element:
            if child.tag == "testsuite":
                # pytest wraps everything in one suite named "pytest" that adds nothing.
                name = child.get("name", "")
                walk(child, suites if runner == "pytest" else [*suites, name])
            elif child.tag == "testcase":
                problems = [c for c in child if c.tag in ("failure", "error")]
                if problems:
                    message = "\n".join(_failure_message(p) for p in problems)
                    failures.append(TestFailureDetail(_test_id(runner, child, suites), message))
                elif child.find("skipped") is None:
                    passed += 1

    walk(root, [])
    return passed, failures


def _output(result: CommandResult) -> str:
    if not result.stderr:
        return result.stdout
    return f"{result.stdout}\n--- stderr ---\n{result.stderr}"


def run_tests(sandbox: Sandbox, command: str, timeout_s: int) -> TestRun:
    """Run a pytest or `node --test` command in /workspace and parse its results.

    Blocking: async callers wrap it in `asyncio.to_thread`. Raises ValueError for a command
    that does not use a supported runner.
    """
    runner, env, argv = _runner_argv(command)
    report = f"/tmp/devteam-junit-{uuid.uuid4().hex}.xml"  # noqa: S108  (the sandbox's /tmp)
    full_argv = _with_report(runner, argv, report)
    prefix = f"env {shlex.join(env)} " if env else ""
    result = sandbox.exec(prefix + shlex.join(full_argv), timeout_s, OUTPUT_LIMIT_BYTES)
    output = _output(result)
    xml = _read_report(sandbox, report)
    passed = 0
    failures: list[TestFailureDetail] = []
    # A killed runner may have left a partial report, so a timeout ignores it.
    if xml is not None and not result.timed_out:
        passed, failures = parse_junit(runner, xml)

    run_level: str | None = None
    if result.timed_out:
        run_level = f"The test command timed out after {timeout_s} s and was killed."
    elif xml is None:
        run_level = (
            f"The test command exited with code {result.exit_code} without writing a test "
            "report, so no test results are available."
        )
    elif passed == 0 and not failures:
        run_level = f"No tests ran (exit code {result.exit_code})."
    elif result.exit_code != 0 and not failures:
        run_level = f"The test command exited with code {result.exit_code} although no test failed."
    if run_level is not None:
        tail = cap_bytes(output.strip(), MESSAGE_LIMIT_BYTES)
        message = f"{run_level}\n{tail}" if tail else run_level
        failures.insert(0, TestFailureDetail("(test run)", message))

    return TestRun(
        command=command,
        exit_code=result.exit_code,
        passed=passed,
        failed=len(failures),
        failures=failures[:MAX_FAILURE_DETAILS],
        output=output,
    )
