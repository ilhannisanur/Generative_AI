# Rate limiter library

## Idea

A token-bucket rate limiter library for an API. Each client gets a bucket that refills at a steady rate, and a request is allowed only when there are enough tokens left. I also want to know how long a client has to wait before a request would be allowed.

## Constraints

- Python 3.12, standard library only.
- A module `rate_limiter.py` at the workspace root.
- `TokenBucket(capacity: int, refill_rate: float, clock: Callable[[], float] = time.monotonic)`:
  - A capacity below 1 or a refill rate of 0 or less raises `ValueError`.
  - The bucket starts full. Before every operation it adds `refill_rate` tokens per second of `clock()` time passed since the last refill, up to `capacity`. Tokens are fractional.
  - `allow(tokens: int = 1) -> bool` takes `tokens` tokens and returns `True` when there are enough. Otherwise it takes nothing and returns `False`.
  - `available() -> float` returns the current number of tokens.
  - `wait_time(tokens: int = 1) -> float` returns how many seconds until `allow(tokens)` would succeed, or `0.0` when it would succeed now. It takes nothing.
  - For `allow` and `wait_time`, `tokens` below 1 or above `capacity` raises `ValueError`.
- `RateLimiter(capacity: int, refill_rate: float, clock: Callable[[], float] = time.monotonic)` keeps one `TokenBucket` per key, created full on first use, with the same validation:
  - `allow(key: str, tokens: int = 1) -> bool`
  - `wait_time(key: str, tokens: int = 1) -> float`
- All time comes from `clock`. Nothing sleeps.
