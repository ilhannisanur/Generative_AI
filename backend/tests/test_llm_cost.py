from typing import Any

import pytest
from anthropic.types.beta import BetaMessage

from app.llm.cost import BudgetExceeded, RunCost, TokenCounts, message_token_counts, tokens_cost
from app.llm.errors import AgentError


def _message(usage: dict[str, Any], model: str = "claude-opus-5-5") -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": usage,
        }
    )


def test_tokens_cost_prices_every_token_kind() -> None:
    counts = TokenCounts(
        model="claude-opus-5-5",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_input_tokens=1_000_000,
        cache_creation_input_tokens=1_000_000,
    )
    # input 4 + output 20 + cache read 0.20 + cache write 4 * 1.25
    assert tokens_cost(counts) == pytest.approx(29.20)


def test_tokens_cost_rejects_unpriced_model() -> None:
    counts = TokenCounts("claude-unknown", 1, 1, 0, 0)
    with pytest.raises(AgentError, match="no price"):
        tokens_cost(counts)


def test_counts_from_top_level_usage() -> None:
    message = _message(
        {
            "input_tokens": 10,
            "output_tokens": 20,
            "cache_read_input_tokens": None,
            "cache_creation_input_tokens": 5,
        }
    )
    assert message_token_counts(message) == [TokenCounts("claude-opus-5-5", 10, 20, 0, 5)]


def test_counts_from_fallback_iterations_use_each_attempts_model() -> None:
    message = _message(
        {
            "input_tokens": 300,
            "output_tokens": 40,
            "iterations": [
                {
                    "type": "message",
                    "model": None,
                    "input_tokens": 300,
                    "output_tokens": 2,
                    "cache_read_input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                },
                {
                    "type": "fallback_message",
                    "model": "claude-opus-4-8",
                    "input_tokens": 300,
                    "output_tokens": 40,
                    "cache_read_input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                },
            ],
        },
        model="claude-opus-4-8",
    )
    assert message_token_counts(message) == [
        TokenCounts("claude-opus-5-5", 300, 2, 0, 0),
        TokenCounts("claude-opus-4-8", 300, 40, 0, 0),
    ]


def test_run_cost_stops_once_over_budget() -> None:
    cost = RunCost(budget_usd=1.0)
    assert cost.add(0.6) == pytest.approx(0.6)
    cost.check_budget()
    assert cost.add(0.6) == pytest.approx(1.2)
    with pytest.raises(BudgetExceeded, match=r"\$1\.00 budget"):
        cost.check_budget()
