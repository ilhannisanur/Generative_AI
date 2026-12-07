# LRU cache library

## Idea

A least-recently-used cache library with a fixed capacity. When it is full, adding a new key evicts the key that was used least recently. It should also count cache hits and misses so I can see how well it works.

## Constraints

- Python 3.12, standard library only. Do not use `functools.lru_cache`.
- A module `lru_cache.py` at the workspace root with a class `LRUCache`:
  - `LRUCache(capacity: int)`. A capacity below 1 raises `ValueError`.
  - `get(key, default=None)` returns the value and marks the key as most recently used. A missing key returns `default`. Every call counts as a hit or a miss.
  - `put(key, value)` inserts or updates the key and marks it as most recently used. When an insert makes the cache exceed its capacity, the least recently used key is evicted.
  - `delete(key) -> bool` removes the key and returns whether it was present.
  - `len(cache)` is the number of keys, and `key in cache` tells whether a key is present. Neither changes the usage order or the hit and miss counts.
  - `keys() -> list` returns the keys from least to most recently used.
  - `hits` and `misses` are integer attributes counting the `get` calls that found or did not find their key.
  - `clear()` removes every key; the hit and miss counts stay.
- Every operation runs in O(1) average time.
