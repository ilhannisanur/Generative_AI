import pytest

from app.llm.check_access import main


@pytest.mark.llm
def test_streamed_strict_tool_call_round_trip() -> None:
    assert main() == 0
