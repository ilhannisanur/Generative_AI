from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from app.schemas.artifacts import Design, Review, Spec, TaskResult, TestReport
from app.schemas.events import Event
from app.schemas.run import ApprovalRequest, DesignApproval, RunCreate, RunSettings, SpecApproval

AGENT_DELIVERABLES: list[type[BaseModel]] = [Spec, Design, TaskResult, TestReport, Review]


def _object_schemas(schema: dict[str, Any]) -> list[dict[str, Any]]:
    found = [schema] if schema.get("type") == "object" else []
    found += [d for d in schema.get("$defs", {}).values() if d.get("type") == "object"]
    return found


@pytest.mark.parametrize("model", AGENT_DELIVERABLES, ids=lambda m: m.__name__)
def test_deliverables_are_strict_tool_compatible(model: type[BaseModel]) -> None:
    """Strict tool schemas need additionalProperties false and every property required."""
    for obj in _object_schemas(model.model_json_schema()):
        assert obj["additionalProperties"] is False, obj.get("title")
        assert set(obj.get("required", [])) == set(obj["properties"]), obj.get("title")


def test_spec_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        Spec.model_validate(
            {
                "summary": "s",
                "user_stories": [],
                "acceptance_criteria": [],
                "out_of_scope": [],
                "priority": "high",
            }
        )


def test_run_create_defaults_and_limits() -> None:
    run = RunCreate(idea="A command line todo list manager")
    assert run.settings == RunSettings()
    with pytest.raises(ValidationError):
        RunCreate(idea="short")
    with pytest.raises(ValidationError):
        RunCreate(idea="A command line todo list manager", settings=RunSettings(budget_usd=0))


def test_approval_request_is_discriminated_by_gate() -> None:
    adapter: TypeAdapter[ApprovalRequest] = TypeAdapter(ApprovalRequest)
    assert isinstance(adapter.validate_python({"gate": "spec"}), SpecApproval)
    assert isinstance(adapter.validate_python({"gate": "design"}), DesignApproval)
    with pytest.raises(ValidationError):
        adapter.validate_python({"gate": "deploy"})


def test_event_round_trip_keeps_payload_type() -> None:
    event = Event.model_validate(
        {
            "run_id": "r1",
            "seq": 3,
            "timestamp": datetime(2026, 12, 7, tzinfo=UTC).isoformat(),
            "agent": {"role": "engineer", "instance": 2},
            "payload": {
                "type": "tool_call",
                "tool_use_id": "toolu_1",
                "name": "write_file",
                "input": {"path": "app.py", "content": "print(1)"},
            },
        }
    )
    restored = Event.model_validate_json(event.model_dump_json())
    assert restored == event
    assert restored.payload.type == "tool_call"


def test_event_rejects_unknown_payload_type() -> None:
    with pytest.raises(ValidationError):
        Event.model_validate(
            {
                "run_id": "r1",
                "seq": 1,
                "timestamp": datetime(2026, 12, 7, tzinfo=UTC).isoformat(),
                "agent": None,
                "payload": {"type": "agent_dreamed"},
            }
        )
