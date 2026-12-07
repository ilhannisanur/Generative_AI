import shlex
import uuid
from collections.abc import Iterator

import docker
import pytest

from app.config import get_settings
from app.sandbox.container import Sandbox, volume_name
from app.sandbox.testrun import (
    MESSAGE_LIMIT_BYTES,
    OUTPUT_LIMIT_BYTES,
    TestFailureDetail,
    TestRun,
    _runner_argv,
    _with_report,
    parse_junit,
    run_tests,
)

REPORT = "/tmp/r.xml"  # noqa: S108  (a path inside the sandbox)

# --- pure logic ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "runner", "env", "argv"),
    [
        ("pytest -q tests", "pytest", [], ["pytest", "-q", "tests"]),
        ("python -m pytest", "pytest", [], ["python", "-m", "pytest"]),
        ("python3.12 -m pytest -x", "pytest", [], ["python3.12", "-m", "pytest", "-x"]),
        ("PYTHONPATH=src pytest", "pytest", ["PYTHONPATH=src"], ["pytest"]),
        ("node --test", "node", [], ["node", "--test"]),
        ("node --test test/", "node", [], ["node", "--test", "test/"]),
    ],
)
def test_runner_argv_accepts_supported_commands(
    command: str, runner: str, env: list[str], argv: list[str]
) -> None:
    assert _runner_argv(command) == (runner, env, argv)


@pytest.mark.parametrize(
    "command",
    ["npm test", "node app.js", "python app.py", "cd src && pytest", "", "pytest 'unclosed"],
)
def test_runner_argv_rejects_other_commands(command: str) -> None:
    with pytest.raises(ValueError, match="Supported runners: pytest"):
        _runner_argv(command)


def test_with_report_adds_junit_output() -> None:
    assert _with_report("pytest", ["pytest", "-q"], REPORT) == [
        "pytest",
        "-q",
        "--junitxml=/tmp/r.xml",
    ]
    assert _with_report("node", ["node", "--test", "t/"], REPORT) == [
        "node",
        "--test-reporter=spec",
        "--test-reporter-destination=stdout",
        "--test-reporter=junit",
        "--test-reporter-destination=/tmp/r.xml",
        "--test",
        "t/",
    ]


def test_parse_junit_pytest_report() -> None:
    xml = (
        '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
        '<testsuite name="pytest" errors="1" failures="1" skipped="1" tests="4">'
        '<testcase classname="tests.test_a" name="test_ok" />'
        '<testcase classname="tests.test_a" name="test_skip"><skipped message="s" /></testcase>'
        '<testcase classname="tests.test_a" name="test_bad">'
        '<failure message="assert 1 == 2">E       assert 1 == 2</failure></testcase>'
        '<testcase classname="" name="tests.test_b">'
        '<error message="collection failure">ModuleNotFoundError: nope</error></testcase>'
        "</testsuite></testsuites>"
    )
    assert parse_junit("pytest", xml) == (
        1,
        [
            TestFailureDetail("tests.test_a::test_bad", "assert 1 == 2\nE       assert 1 == 2"),
            TestFailureDetail("tests.test_b", "collection failure\nModuleNotFoundError: nope"),
        ],
    )


def test_parse_junit_node_report_names_file_and_suites() -> None:
    xml = (
        "<testsuites>"
        '<testcase name="adds" classname="test" file="/workspace/a.test.js"/>'
        '<testsuite name="math">'
        '<testcase name="divides" classname="math" file="/workspace/a.test.js">'
        '<failure type="testCodeFailure" message="boom">stack</failure></testcase>'
        "</testsuite></testsuites>"
    )
    assert parse_junit("node", xml) == (
        1,
        [TestFailureDetail("a.test.js > math > divides", "boom\nstack")],
    )


def test_parse_junit_caps_failure_messages() -> None:
    body = "x" * 10_000
    xml = (
        f'<testsuites><testcase name="t"><failure message="m">{body}</failure>'
        "</testcase></testsuites>"
    )
    _, failures = parse_junit("pytest", xml)
    assert len(failures[0].message.encode()) <= MESSAGE_LIMIT_BYTES + 64
    assert "bytes omitted" in failures[0].message


def test_parse_junit_rejects_doctype() -> None:
    xml = '<!DOCTYPE x [<!ENTITY a "aaaa">]><testsuites><testcase name="&a;"/></testsuites>'
    with pytest.raises(RuntimeError, match="DOCTYPE"):
        parse_junit("pytest", xml)


# --- in the sandbox --------------------------------------------------------------------


@pytest.fixture
def sandbox() -> Iterator[Sandbox]:
    client = docker.from_env()
    run_id = f"test-{uuid.uuid4().hex[:12]}"
    box = Sandbox.create(client, get_settings(), run_id)
    try:
        yield box
    finally:
        box.remove()
        client.volumes.get(volume_name(run_id)).remove(force=True)
        client.close()


def write(sandbox: Sandbox, path: str, content: str) -> None:
    target = shlex.quote(path)
    command = f"mkdir -p $(dirname {target}) && printf %s {shlex.quote(content)} > {target}"
    result = sandbox.exec(command, timeout_s=30, max_output_bytes=4096)
    assert result.exit_code == 0, result.stderr


def assert_capped(run: TestRun) -> None:
    assert len(run.output.encode()) <= OUTPUT_LIMIT_BYTES + 128


PY_PASSING = "def test_one():\n    assert 1 + 1 == 2\n\n\ndef test_two():\n    assert True\n"
PY_FAILING = "def test_ok():\n    assert True\n\n\ndef test_bad():\n    assert 1 + 1 == 3\n"
JS_PASSING = (
    'const test = require("node:test");\nconst assert = require("node:assert");\n'
    'test("adds", () => assert.strictEqual(1 + 1, 2));\n'
    'test.describe("group", () => { test.it("inner", () => {}); });\n'
)
JS_FAILING = (
    'const test = require("node:test");\nconst assert = require("node:assert");\n'
    'test("adds", () => assert.strictEqual(1 + 1, 2));\n'
    'test("breaks", () => assert.strictEqual(1 + 1, 3));\n'
)


@pytest.mark.docker
def test_pytest_passing_suite(sandbox: Sandbox) -> None:
    write(sandbox, "tests/test_app.py", PY_PASSING)
    run = run_tests(sandbox, "pytest -q", timeout_s=60)
    assert (run.command, run.exit_code, run.passed, run.failed, run.failures) == (
        "pytest -q",
        0,
        2,
        0,
        [],
    )
    assert "2 passed" in run.output
    assert_capped(run)


@pytest.mark.docker
def test_pytest_failing_suite(sandbox: Sandbox) -> None:
    write(sandbox, "tests/test_app.py", PY_FAILING)
    run = run_tests(sandbox, "python -m pytest", timeout_s=60)
    assert (run.exit_code, run.passed, run.failed) == (1, 1, 1)
    assert run.failures[0].test == "tests.test_app::test_bad"
    assert "assert (1 + 1) == 3" in run.failures[0].message


@pytest.mark.docker
def test_pytest_collection_error_is_a_failure(sandbox: Sandbox) -> None:
    write(sandbox, "tests/test_app.py", PY_PASSING)
    write(sandbox, "tests/test_broken.py", "import no_such_module\n")
    run = run_tests(sandbox, "pytest", timeout_s=60)
    assert run.exit_code == 2
    assert run.failed == 1
    assert run.failures[0].test == "tests.test_broken"
    assert "No module named 'no_such_module'" in run.failures[0].message


@pytest.mark.docker
def test_pytest_with_no_tests_is_a_failure(sandbox: Sandbox) -> None:
    run = run_tests(sandbox, "pytest", timeout_s=60)
    assert (run.exit_code, run.passed, run.failed) == (5, 0, 1)
    assert run.failures[0].test == "(test run)"
    assert run.failures[0].message.startswith("No tests ran (exit code 5).")


@pytest.mark.docker
def test_pytest_usage_error_is_a_failure(sandbox: Sandbox) -> None:
    write(sandbox, "tests/test_app.py", PY_PASSING)
    run = run_tests(sandbox, "pytest --no-such-option", timeout_s=60)
    assert run.exit_code == 4
    assert run.failed == 1
    assert "without writing a test report" in run.failures[0].message


@pytest.mark.docker
def test_pytest_timeout_is_a_failure(sandbox: Sandbox) -> None:
    write(sandbox, "tests/test_slow.py", "import time\n\n\ndef test_slow():\n    time.sleep(30)\n")
    run = run_tests(sandbox, "pytest", timeout_s=2)
    assert (run.passed, run.failed) == (0, 1)
    assert run.failures[0].message.startswith("The test command timed out after 2 s")
    assert sandbox.exec("ls /tmp", 30, 4096).stdout == ""  # report file removed


@pytest.mark.docker
def test_pytest_environment_prefix(sandbox: Sandbox) -> None:
    write(sandbox, "src/calc.py", "def add(a, b):\n    return a + b\n")
    write(
        sandbox,
        "tests/test_calc.py",
        "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
    )
    run = run_tests(sandbox, "PYTHONPATH=src pytest", timeout_s=60)
    assert (run.exit_code, run.passed, run.failed) == (0, 1, 0)


@pytest.mark.docker
def test_node_passing_suite(sandbox: Sandbox) -> None:
    write(sandbox, "test/app.test.js", JS_PASSING)
    run = run_tests(sandbox, "node --test", timeout_s=60)
    assert (run.exit_code, run.passed, run.failed, run.failures) == (0, 2, 0, [])
    assert "adds" in run.output
    assert_capped(run)


@pytest.mark.docker
def test_node_failing_suite(sandbox: Sandbox) -> None:
    write(sandbox, "test/app.test.js", JS_FAILING)
    run = run_tests(sandbox, "node --test", timeout_s=60)
    assert (run.exit_code, run.passed, run.failed) == (1, 1, 1)
    assert run.failures[0].test == "test/app.test.js > breaks"
    assert "2 !== 3" in run.failures[0].message


@pytest.mark.docker
def test_node_syntax_error_is_a_failure(sandbox: Sandbox) -> None:
    write(sandbox, "test/app.test.js", JS_PASSING)
    write(sandbox, "test/broken.test.js", "this is not javascript (\n")
    run = run_tests(sandbox, "node --test", timeout_s=60)
    assert run.exit_code == 1
    assert (run.passed, run.failed) == (2, 1)
    assert run.failures[0].test == "test/broken.test.js > test/broken.test.js"
    assert "SyntaxError" in run.output


@pytest.mark.docker
def test_node_timeout_is_a_failure(sandbox: Sandbox) -> None:
    write(
        sandbox,
        "test/slow.test.js",
        'const test = require("node:test");\n'
        'test("slow", () => new Promise((r) => setTimeout(r, 30000)));\n',
    )
    run = run_tests(sandbox, "node --test", timeout_s=2)
    assert (run.passed, run.failed) == (0, 1)
    assert run.failures[0].message.startswith("The test command timed out after 2 s")
