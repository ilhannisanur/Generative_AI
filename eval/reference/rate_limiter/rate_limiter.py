"""Reference solution for the rate limiter spec."""

import time
from collections.abc import Callable


def _validate(capacity: int, refill_rate: float) -> None:
    if capacity < 1:
        raise ValueError("capacity must be at least 1")
    if refill_rate <= 0:
        raise ValueError("refill_rate must be positive")


class TokenBucket:
    def __init__(
        self, capacity: int, refill_rate: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        _validate(capacity, refill_rate)
        self.capacity = capacity
        self.refill_rate = refill_rate
        self._clock = clock
        self._tokens = float(capacity)
        self._last = clock()

    def _refill(self) -> None:
        now = self._clock()
        self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.refill_rate)
        self._last = now

    def _check(self, tokens: int) -> None:
        if not 1 <= tokens <= self.capacity:
            raise ValueError(f"tokens must be between 1 and {self.capacity}")

    def allow(self, tokens: int = 1) -> bool:
        self._check(tokens)
        self._refill()
        if self._tokens < tokens:
            return False
        self._tokens -= tokens
        return True

    def available(self) -> float:
        self._refill()
        return self._tokens

    def wait_time(self, tokens: int = 1) -> float:
        self._check(tokens)
        self._refill()
        missing = tokens - self._tokens
        return 0.0 if missing <= 0 else missing / self.refill_rate


class RateLimiter:
    def __init__(
        self, capacity: int, refill_rate: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        _validate(capacity, refill_rate)
        self.capacity = capacity
        self.refill_rate = refill_rate
        self._clock = clock
        self._buckets: dict[str, TokenBucket] = {}

    def _bucket(self, key: str) -> TokenBucket:
        if key not in self._buckets:
            self._buckets[key] = TokenBucket(self.capacity, self.refill_rate, self._clock)
        return self._buckets[key]

    def allow(self, key: str, tokens: int = 1) -> bool:
        return self._bucket(key).allow(tokens)

    def wait_time(self, key: str, tokens: int = 1) -> float:
        return self._bucket(key).wait_time(tokens)
