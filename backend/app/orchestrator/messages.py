"""The first user message of every agent step: the per-run context.

System prompts stay byte-stable for the prompt cache, so everything that belongs to one
run (the idea, the Spec, the Design, the task, the diff) goes here. Artifacts are given as
JSON, exactly as the agents' submit tools take them.
"""

from pydantic import BaseModel

from app.schemas.artifacts import Design, Spec, Task
from app.schemas.run import Run


def _block(tag: str, content: str) -> str:
    return f"<{tag}>\n{content.strip()}\n</{tag}>"


def _json(model: BaseModel) -> str:
    return model.model_dump_json(indent=2)


def _tasks_json(tasks: list[Task]) -> str:
    return "[\n" + ",\n".join(_json(task) for task in tasks) + "\n]"


def pm_message(run: Run) -> str:
    parts = [
        "Write the specification for this idea.",
        _block("idea", run.idea),
    ]
    if run.constraints.strip():
        parts.append("The user set these constraints; respect every one of them:")
        parts.append(_block("constraints", run.constraints))
    else:
        parts.append("The user set no constraints.")
    return "\n\n".join(parts)


def architect_message(spec: Spec) -> str:
    return "\n\n".join(
        [
            "Design the project and plan its tasks for this approved specification.",
            _block("spec", _json(spec)),
        ]
    )


def engineer_message(task: Task, spec: Spec, design: Design) -> str:
    owned = "\n".join(f"- {path}" for path in task.owned_files)
    if task.kind == "fix":
        opening = (
            f"Your task ID is {task.id}. It is a fix: the code is already in /workspace and "
            "something about it must change."
        )
    else:
        opening = f"Your task ID is {task.id}. Build your part of the project in /workspace."
    return "\n\n".join(
        [
            opening,
            _block("task", f"{task.title}\n\n{task.description}"),
            "You may create and change only these files; writes to any other file are "
            f"refused:\n{owned}",
            "Other engineers may be building other tasks at the same time. Rely on the "
            "interfaces in the design for code you do not own.",
            _block("spec", _json(spec)),
            _block("design", _json(design)),
        ]
    )


def qa_message(spec: Spec, design: Design, tasks: list[Task]) -> str:
    return "\n\n".join(
        [
            "The engineers have finished their tasks. Test the project against the "
            f"specification and run the design's test command: `{design.test_command}`.",
            _block("spec", _json(spec)),
            _block("design", _json(design)),
            "The tasks and the files each one owns:",
            _block("tasks", _tasks_json(tasks)),
        ]
    )


def reviewer_message(spec: Spec, design: Design, diff: str) -> str:
    return "\n\n".join(
        [
            "The tests pass. Review everything the team changed in this run.",
            _block("spec", _json(spec)),
            _block("design", _json(design)),
            _block("diff", diff or "(no changes)"),
        ]
    )
