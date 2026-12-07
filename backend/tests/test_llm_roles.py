"""One run per role on a tiny fixed input, against the real model API.

The QA and Reviewer runs also need Docker and the sandbox image.
"""

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import docker
import pytest

from app.agents.roles import ARCHITECT, ASK_USER_TOOL, PM, QA, REVIEWER, Role
from app.config import get_settings
from app.llm.client import make_async_client
from app.llm.cost import RunCost
from app.llm.loop import RunTool, ToolOutput, run_agent
from app.sandbox.container import Sandbox, volume_name
from app.sandbox.testrun import run_tests
from app.sandbox.workspace import commit_step, diff_since, init_repo
from app.schemas.artifacts import Design, Review, Spec, TestReport
from app.schemas.events import AgentRef, EventPayload
from app.schemas.run import Answer, ClarifyingQuestion
from app.tools.workspace import ToolContext, execute_tool, tool_definitions

BUDGET_USD = 2.0

SPEC = Spec.model_validate(
    {
        "summary": "A Python library with one function, slugify, that turns a title into a "
        "URL slug.",
        "user_stories": ["As a blogger, I want slugs from titles, so that my URLs are clean"],
        "acceptance_criteria": [
            {"id": "AC1", "text": 'slugify("Hello World") returns "hello-world"'},
            {"id": "AC2", "text": 'slugify("  Many   spaces  ") returns "many-spaces"'},
            {"id": "AC3", "text": 'slugify("C++ & Python!") returns "c-python"'},
            {"id": "AC4", "text": 'slugify("") returns ""'},
        ],
        "out_of_scope": ["Non-ASCII transliteration"],
    }
)

DESIGN = Design.model_validate(
    {
        "stack": "Python 3.12, standard library only, pytest",
        "file_tree": ["slug.py", "test_slug.py", "README.md"],
        "interfaces": [
            {
                "module": "slug.py",
                "description": "Slug generation",
                "signatures": ["def slugify(text: str) -> str"],
            }
        ],
        "test_command": "python -m pytest -q",
        "tasks": [
            {
                "id": "T1",
                "title": "slugify",
                "description": "Implement slugify and its tests",
                "owned_files": ["slug.py", "test_slug.py", "README.md"],
                "depends_on": [],
            }
        ],
    }
)

SLUG_PY = '''import re


def slugify(text: str) -> str:
    """Lowercase ASCII words joined by single hyphens."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return "-".join(words)
'''


async def _no_events(agent: AgentRef, payload: EventPayload) -> None:
    return None


def _run(
    role: Role,
    message: str,
    run_tool: RunTool,
    ask_user: Any = None,
) -> Any:
    names = [name for name in role.tools if name != ASK_USER_TOOL]

    async def scenario() -> Any:
        cost = RunCost(budget_usd=BUDGET_USD)
        return await run_agent(
            role,
            1,
            message,
            client=make_async_client(),
            workspace_tools=tool_definitions(names),
            run_tool=run_tool,
            emit=_no_events,
            cost=cost,
            ask_user=ask_user,
        )

    return asyncio.run(scenario())


def _sandbox_tools(sandbox: Sandbox) -> RunTool:
    ctx = ToolContext(sandbox=sandbox, owned_files=None)

    async def run_tool(name: str, tool_input: dict[str, Any]) -> ToolOutput:
        return await execute_tool(name, tool_input, ctx)

    return run_tool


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


def _write(sandbox: Sandbox, path: str, content: str) -> None:
    result = asyncio.run(
        execute_tool(
            "write_file",
            {"path": path, "content": content},
            ToolContext(sandbox=sandbox, owned_files=None),
        )
    )
    assert not result.is_error, result.text


@pytest.mark.llm
def test_pm_writes_a_spec() -> None:
    asked: list[list[ClarifyingQuestion]] = []

    async def ask_user(questions: list[ClarifyingQuestion]) -> list[Answer]:
        asked.append(questions)
        return [Answer(question_id=q.id, text="Use your best judgement.") for q in questions]

    async def no_tools(name: str, tool_input: dict[str, Any]) -> ToolOutput:
        raise AssertionError(f"the PM has no workspace tools, got {name}")

    idea = (
        "Idea: A Python command line tool that counts the words in a text file and prints the "
        "count.\nConstraints: Python, standard library only."
    )
    spec = _run(PM, idea, no_tools, ask_user)

    assert isinstance(spec, Spec)
    assert spec.acceptance_criteria
    assert len(asked) <= 1
    assert all(len(questions) <= 3 for questions in asked)


@pytest.mark.llm
def test_architect_writes_a_valid_design() -> None:
    async def empty_workspace(name: str, tool_input: dict[str, Any]) -> ToolOutput:
        if name == "list_dir":
            return ToolOutput(text="./ (depth 3):\n(empty directory)", is_error=False)
        return ToolOutput(text=f"{tool_input.get('path')} does not exist.", is_error=True)

    message = "Specification:\n" + SPEC.model_dump_json(indent=2)
    design = _run(ARCHITECT, message, empty_workspace)

    # run_agent only returns a design that passed check_design.
    assert isinstance(design, Design)
    assert "pytest" in design.test_command
    assert any(path.endswith(".py") for path in design.file_tree)


@pytest.mark.llm
@pytest.mark.docker
def test_qa_reports_the_real_test_results(sandbox: Sandbox) -> None:
    _write(sandbox, "slug.py", SLUG_PY)
    message = (
        "Specification:\n"
        + SPEC.model_dump_json(indent=2)
        + "\n\nDesign:\n"
        + DESIGN.model_dump_json(indent=2)
        + "\n\nTasks:\n"
        + json.dumps([task.model_dump() for task in DESIGN.tasks], indent=2)
    )
    report = _run(QA, message, _sandbox_tools(sandbox))

    assert isinstance(report, TestReport)
    truth = run_tests(sandbox, DESIGN.test_command, timeout_s=120)
    assert truth.passed > 0, truth.output
    assert (report.passed, report.failed) == (truth.passed, truth.failed)


@pytest.mark.llm
@pytest.mark.docker
def test_reviewer_requests_changes_for_a_wrong_result(sandbox: Sandbox) -> None:
    base = init_repo(sandbox)
    # AC3 fails: "&" and "+" are kept.
    broken = SLUG_PY.replace('r"[a-z0-9]+"', 'r"[a-z0-9&+]+"')
    _write(sandbox, "slug.py", broken)
    _write(
        sandbox,
        "test_slug.py",
        "from slug import slugify\n\n\ndef test_ac1():\n"
        '    assert slugify("Hello World") == "hello-world"\n',
    )
    _write(sandbox, "README.md", "# slug\n\nRun the tests with `python -m pytest -q`.\n")
    assert commit_step(sandbox, "Engineer 1: T1 slugify") is not None
    message = (
        "Specification:\n"
        + SPEC.model_dump_json(indent=2)
        + "\n\nDesign:\n"
        + DESIGN.model_dump_json(indent=2)
        + "\n\nCumulative diff:\n"
        + diff_since(sandbox, base, 64 * 1024)
    )
    review = _run(REVIEWER, message, _sandbox_tools(sandbox))

    assert isinstance(review, Review)
    assert review.verdict == "request_changes"
    assert any(comment.file.endswith("slug.py") for comment in review.comments)
