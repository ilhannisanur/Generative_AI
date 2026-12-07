"""Turn API usage into dollars and enforce a run's budget (FR-11)."""

from dataclasses import dataclass

from anthropic.types.beta import BetaMessage

from app.llm.client import MODEL
from app.llm.errors import AgentError

# Writes use the default 5-minute cache TTL.
CACHE_WRITE_MULTIPLIER = 1.25


@dataclass(frozen=True)
class ModelPrice:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float


# Anthropic first-party API rates. A refused request can be served by a fallback model,
# which bills at that model's rates, so the likely fallback targets are listed too.
PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-5": ModelPrice(input=4.00, output=20.00, cache_read=0.20),
    "claude-opus-5": ModelPrice(input=5.00, output=25.00, cache_read=0.50),
    "claude-opus-4-8": ModelPrice(input=5.00, output=25.00, cache_read=0.50),
    "claude-sonnet-5-5": ModelPrice(input=2.00, output=10.00, cache_read=0.10),
    "claude-sonnet-5": ModelPrice(input=2.00, output=10.00, cache_read=0.20),
}


@dataclass(frozen=True)
class TokenCounts:
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int


def tokens_cost(counts: TokenCounts) -> float:
    price = PRICES.get(counts.model)
    if price is None:
        raise AgentError(
            f"The AI service answered with a model this app has no price for ({counts.model}), "
            "so the run's cost can't be tracked."
        )
    per_token = 1_000_000
    return (
        counts.input_tokens * price.input
        + counts.output_tokens * price.output
        + counts.cache_read_input_tokens * price.cache_read
        + counts.cache_creation_input_tokens * price.input * CACHE_WRITE_MULTIPLIER
    ) / per_token


def message_token_counts(message: BetaMessage) -> list[TokenCounts]:
    """One entry per billed attempt.

    With a server-side fallback, `usage.iterations` lists every attempt (the declined one
    and the fallback that served the answer), each at its own model's rates. Without one,
    the top-level usage covers the single attempt.
    """
    usage = message.usage
    if not usage.iterations:
        return [
            TokenCounts(
                model=message.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_input_tokens=usage.cache_read_input_tokens or 0,
                cache_creation_input_tokens=usage.cache_creation_input_tokens or 0,
            )
        ]
    counts: list[TokenCounts] = []
    for entry in usage.iterations:
        if entry.type == "message":
            model = entry.model or MODEL
        elif entry.type == "fallback_message":
            model = entry.model
        else:
            raise AgentError(
                f"The AI service reported a kind of usage this app can't price ({entry.type})."
            )
        counts.append(
            TokenCounts(
                model=model,
                input_tokens=entry.input_tokens,
                output_tokens=entry.output_tokens,
                cache_read_input_tokens=entry.cache_read_input_tokens,
                cache_creation_input_tokens=entry.cache_creation_input_tokens,
            )
        )
    return counts


class BudgetExceeded(AgentError):
    pass


class RunCost:
    """Running cost of one run, shared by every agent in it."""

    def __init__(self, budget_usd: float, spent_usd: float = 0.0) -> None:
        self.budget_usd = budget_usd
        self.spent_usd = spent_usd

    def add(self, cost_usd: float) -> float:
        """Record a response's cost and return the run total. The caller emits the usage event
        first, then calls `check_budget`, so the UI shows the spend that stopped the run."""
        self.spent_usd += cost_usd
        return self.spent_usd

    def check_budget(self) -> None:
        if self.spent_usd > self.budget_usd:
            raise BudgetExceeded(
                f"The run stopped because it used its ${self.budget_usd:.2f} budget "
                f"(spent ${self.spent_usd:.2f})."
            )
