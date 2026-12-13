from typing import Any

import pytest

from app.agents.checks import check_design, check_review, check_spec, check_test_report
from app.agents.roles import (
    ARCHITECT,
    ASK_USER_TOOL,
    ENGINEER,
    PM,
    QA,
    REVIEWER,
    SINGLE_AGENT,
    Role,
    load_prompt,
)
from app.llm.loop import build_tools, submit_tool_definition
from app.schemas.artifacts import Design, Review, Spec, TestReport
from app.tools.workspace import tool_definitions

ROLES = [PM, ARCHITECT, QA, REVIEWER]


def _design(**overrides: Any) -> Design:
    data: dict[str, Any] = {
        "stack": "Python 3.12, standard library, pytest",
        "file_tree": ["slug.py", "test_slug.py", "cli.py", "README.md"],
        "interfaces": [],
        "test_command": "python -m pytest -q",
        "tasks": [
            {
                "id": "T1",
                "title": "slugify",
                "description": "Implement slugify",
                "owned_files": ["slug.py", "./test_slug.py"],
                "depends_on": [],
            },
            {
                "id": "T2",
                "title": "CLI",
                "description": "Command line entry point",
                "owned_files": ["cli.py", "README.md"],
                "depends_on": ["T1"],
            },
        ],
    }
    data.update(overrides)
    return Design.model_validate(data)


def _tasks(*tasks: tuple[str, list[str], list[str]]) -> list[dict[str, Any]]:
    return [
        {"id": i, "title": i, "description": i, "owned_files": files, "depends_on": deps}
        for i, files, deps in tasks
    ]


@pytest.mark.parametrize("role", ROLES, ids=lambda role: role.name)
def test_role_tools_and_submit_tool_are_valid(role: Role) -> None:
    workspace = [name for name in role.tools if name != ASK_USER_TOOL]
    tools = build_tools(role, tool_definitions(workspace))
    assert {tool["name"] for tool in tools} == {*role.tools, role.submit_tool}
    assert submit_tool_definition(role)["name"] == role.submit_tool
    assert role.check_deliverable is not None


@pytest.mark.parametrize("role", ROLES, ids=lambda role: role.name)
def test_prompts_are_byte_stable_and_name_the_submit_tool(role: Role) -> None:
    assert role.system_prompt == load_prompt(role.name)
    assert f"`{role.submit_tool}`" in role.system_prompt
    assert "{" not in role.system_prompt  # no template fields to fill per run


def test_single_agent_has_every_workspace_tool_and_hands_in_a_test_report() -> None:
    tools = build_tools(SINGLE_AGENT, tool_definitions(SINGLE_AGENT.tools))
    assert [tool["name"] for tool in tools] == [*SINGLE_AGENT.tools, "submit_test_report"]
    assert set(SINGLE_AGENT.tools) == set(ENGINEER.tools) | set(QA.tools)
    assert ASK_USER_TOOL not in SINGLE_AGENT.tools
    assert SINGLE_AGENT.deliverable is TestReport
    assert SINGLE_AGENT.check_deliverable is check_test_report
    assert SINGLE_AGENT.system_prompt == load_prompt("single_agent")
    assert "`submit_test_report`" in SINGLE_AGENT.system_prompt
    assert "{" not in SINGLE_AGENT.system_prompt


def test_only_the_pm_may_ask_the_user() -> None:
    assert [role.name for role in ROLES if ASK_USER_TOOL in role.tools] == ["pm"]


def test_valid_design_passes() -> None:
    assert check_design(_design()) is None


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"test_command": "  "}, "test_command is empty"),
        ({"test_command": "npm test"}, "Unsupported test command"),
        ({"test_command": "pytest && echo ok"}, "contains shell operators (&&)"),
        ({"test_command": "pytest | tee log"}, "contains shell operators (|)"),
        ({"tasks": []}, "Add at least one task"),
        (
            {"tasks": _tasks(("T1", ["slug.py"], []), ("T1", ["cli.py"], []))},
            "Task ids must be unique; repeated: T1",
        ),
        ({"tasks": _tasks(("T1", ["slug.py"], ["T9"]))}, "depends on unknown tasks: T9"),
        ({"tasks": _tasks(("T1", ["slug.py"], ["T1"]))}, "Task T1 depends on itself"),
        (
            {
                "tasks": _tasks(
                    ("T1", ["slug.py"], ["T3"]),
                    ("T2", ["cli.py"], ["T1"]),
                    ("T3", ["README.md"], ["T2"]),
                )
            },
            "form a cycle: T1 -> T3 -> T2 -> T1",
        ),
        ({"tasks": _tasks(("T1", [], []))}, "Task T1 owns no files"),
        (
            {"tasks": _tasks(("T1", ["slug.py", "src/extra.py"], []))},
            "files that are not in file_tree: src/extra.py",
        ),
    ],
)
def test_design_problems_are_reported(overrides: dict[str, Any], expected: str) -> None:
    message = check_design(_design(**overrides))
    assert message is not None
    assert expected in message


def test_design_accepts_supported_runner_variants() -> None:
    for command in ("pytest", "pytest -q tests", "python3 -m pytest", "node --test"):
        assert check_design(_design(test_command=command)) is None, command


def test_spec_checks() -> None:
    good = Spec(
        summary="Slug tool",
        user_stories=["As a writer, I want slugs, so that URLs are clean"],
        acceptance_criteria=[{"id": "AC1", "text": "slugify('A B') returns 'a-b'"}],
        out_of_scope=[],
    )
    assert check_spec(good) is None

    duplicated = good.model_copy(
        update={"acceptance_criteria": good.acceptance_criteria * 2, "user_stories": []}
    )
    message = check_spec(duplicated)
    assert message is not None
    assert "repeated: AC1" in message
    assert "at least one user story" in message


def _report(exit_code: int, passed: int, failed: int, failures: int) -> TestReport:
    return TestReport(
        command="pytest",
        exit_code=exit_code,
        passed=passed,
        failed=failed,
        failures=[
            {"test": f"t{i}", "message": "boom", "related_task_ids": ["T1"]}
            for i in range(failures)
        ],
    )


def test_test_report_checks() -> None:
    assert check_test_report(_report(0, 5, 0, 0)) is None
    assert check_test_report(_report(1, 4, 1, 1)) is None
    assert "failures is empty" in (check_test_report(_report(1, 4, 2, 0)) or "")
    assert "Make failed count" in (check_test_report(_report(1, 4, 1, 2)) or "")
    assert "no failure explains it" in (check_test_report(_report(2, 0, 0, 0)) or "")
    assert "exited with 0" in (check_test_report(_report(0, 4, 1, 1)) or "")


def _review(verdict: str, *severities: str) -> Review:
    return Review.model_validate(
        {
            "verdict": verdict,
            "comments": [
                {"file": "slug.py", "line": 3, "text": "fix it", "severity": severity}
                for severity in severities
            ],
        }
    )


def test_review_verdict_follows_severity() -> None:
    assert check_review(_review("approve")) is None
    assert check_review(_review("approve", "minor")) is None
    assert check_review(_review("request_changes", "minor", "major")) is None
    assert "Use request_changes" in (check_review(_review("approve", "blocker")) or "")
    assert "no comment is blocker or major" in (
        check_review(_review("request_changes", "minor")) or ""
    )
