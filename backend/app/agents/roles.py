"""Agent roles as data. One `run_agent()` drives every role."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.schemas.artifacts import TaskResult
from app.schemas.events import AgentRole

Effort = Literal["low", "medium", "high", "xhigh", "max"]

# The tool a role uses to ask the user clarifying questions; handled by the loop itself.
ASK_USER_TOOL = "ask_user"

PROMPTS_DIR = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class Role:
    name: AgentRole
    # Loaded from agents/prompts/<role>.md. Must stay byte-stable (no timestamps or IDs) so
    # the prompt cache keeps working; per-run context goes into the first user message.
    system_prompt: str
    # Workspace tool names, plus ASK_USER_TOOL for roles that may ask the user.
    tools: tuple[str, ...]
    # Spec, Design, TaskResult, TestReport or Review.
    deliverable: type[BaseModel]
    # Name of the tool that hands in the deliverable, for example "submit_spec".
    submit_tool: str
    effort: Effort
    # Checks beyond the schema. Returns a message for the agent when the deliverable is not
    # acceptable, None when it is.
    check_deliverable: Callable[[BaseModel], str | None] | None = None


def load_prompt(role: AgentRole) -> str:
    """The role's system prompt, read once at import so it stays byte-stable."""
    return (PROMPTS_DIR / f"{role}.md").read_text(encoding="utf-8")


ENGINEER = Role(
    name="engineer",
    system_prompt=load_prompt("engineer"),
    tools=("list_dir", "read_file", "write_file", "edit_file", "search", "run_command"),
    deliverable=TaskResult,
    submit_tool="submit_task_result",
    effort="medium",
)
