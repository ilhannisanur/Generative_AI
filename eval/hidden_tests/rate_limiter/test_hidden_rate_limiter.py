"""Hidden acceptance tests for the rate limiter spec. Run from the workspace root."""

import pytest
from rate_limiter import RateLimiter, TokenBucket


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.mark.parametrize(("capacity", "rate"), [(0, 1.0), (1, 0.0), (1, -1.0)])
def test_invalid_configuration(capacity: int, rate: float) -> None:
    with pytest.raises(ValueError):
        TokenBucket(capacity, rate, FakeClock())
    with pytest.raises(ValueError):
        RateLimiter(capacity, rate, FakeClock())


def test_bucket_starts_full_and_empties() -> None:
    bucket = TokenBucket(3, 1.0, FakeClock())
    assert bucket.available() == pytest.approx(3.0)
    assert [bucket.allow() for _ in range(4)] == [True, True, True, False]


def test_refills_over_time_up_to_capacity() -> None:
    clock = FakeClock()
    bucket = TokenBucket(2, 0.5, clock)
    assert bucket.allow(2)
    clock.advance(1)
    assert bucket.available() == pytest.approx(0.5)
    assert not bucket.allow()
    clock.advance(1)
    assert bucket.allow()
    clock.advance(100)
    assert bucket.available() == pytest.approx(2.0)


def test_failed_allow_takes_nothing() -> None:
    clock = FakeClock()
    bucket = TokenBucket(5, 1.0, clock)
    assert bucket.allow(4)
    assert not bucket.allow(2)
    assert bucket.available() == pytest.approx(1.0)


def test_wait_time() -> None:
    clock = FakeClock()
    bucket = TokenBucket(4, 2.0, clock)
    assert bucket.wait_time(4) == 0.0
    assert bucket.allow(4)
    assert bucket.wait_time() == pytest.approx(0.5)
    assert bucket.wait_time(3) == pytest.approx(1.5)
    clock.advance(0.5)
    assert bucket.wait_time() == 0.0
    assert bucket.available() == pytest.approx(1.0)


@pytest.mark.parametrize("tokens", [0, -1, 6])
def test_invalid_token_counts(tokens: int) -> None:
    bucket = TokenBucket(5, 1.0, FakeClock())
    with pytest.raises(ValueError):
        bucket.allow(tokens)
    with pytest.raises(ValueError):
        bucket.wait_time(tokens)


def test_uses_monotonic_clock_by_default() -> None:
    bucket = TokenBucket(1, 1000.0)
    assert bucket.allow()


def test_rate_limiter_keeps_one_bucket_per_key() -> None:
    clock = FakeClock()
    limiter = RateLimiter(2, 1.0, clock)
    assert limiter.allow("alice")
    assert limiter.allow("alice")
    assert not limiter.allow("alice")
    assert limiter.allow("bob", 2)
    assert limiter.wait_time("alice") == pytest.approx(1.0)
    assert limiter.wait_time("carol") == 0.0
    clock.advance(1)
    assert limiter.allow("alice")
    assert not limiter.allow("alice")


def test_rate_limiter_validates_tokens() -> None:
    limiter = RateLimiter(2, 1.0, FakeClock())
    with pytest.raises(ValueError):
        limiter.allow("alice", 3)
