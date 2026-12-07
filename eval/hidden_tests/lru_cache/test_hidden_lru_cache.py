"""Hidden acceptance tests for the LRU cache spec. Run from the workspace root."""

import time

import pytest
from lru_cache import LRUCache


@pytest.mark.parametrize("capacity", [0, -1])
def test_capacity_below_one_is_rejected(capacity: int) -> None:
    with pytest.raises(ValueError):
        LRUCache(capacity)


def test_get_and_put() -> None:
    cache = LRUCache(2)
    cache.put("a", 1)
    assert cache.get("a") == 1
    assert cache.get("missing") is None
    assert cache.get("missing", "fallback") == "fallback"


def test_evicts_least_recently_used() -> None:
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")
    cache.put("c", 3)
    assert "b" not in cache
    assert cache.keys() == ["a", "c"]


def test_put_existing_key_updates_value_and_recency() -> None:
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("a", 10)
    cache.put("c", 3)
    assert cache.get("a") == 10
    assert "b" not in cache
    assert len(cache) == 2


def test_keys_are_ordered_least_to_most_recent() -> None:
    cache = LRUCache(3)
    for key in "abc":
        cache.put(key, key)
    cache.get("a")
    assert cache.keys() == ["b", "c", "a"]


def test_contains_and_len_do_not_change_order_or_counts() -> None:
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    assert "a" in cache
    assert len(cache) == 2
    cache.put("c", 3)
    assert "a" not in cache
    assert (cache.hits, cache.misses) == (0, 0)


def test_hits_and_misses() -> None:
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.get("a")
    cache.get("a")
    cache.get("x")
    assert (cache.hits, cache.misses) == (2, 1)


def test_delete() -> None:
    cache = LRUCache(2)
    cache.put("a", 1)
    assert cache.delete("a") is True
    assert cache.delete("a") is False
    assert len(cache) == 0


def test_none_values_are_stored() -> None:
    cache = LRUCache(1)
    cache.put("a", None)
    assert "a" in cache
    assert cache.get("a", "default") is None
    assert cache.hits == 1


def test_clear_keeps_counts() -> None:
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.get("a")
    cache.clear()
    assert len(cache) == 0
    assert cache.keys() == []
    assert cache.hits == 1


def test_capacity_one() -> None:
    cache = LRUCache(1)
    cache.put("a", 1)
    cache.put("b", 2)
    assert cache.keys() == ["b"]


def test_operations_are_constant_time() -> None:
    cache = LRUCache(100_000)
    start = time.perf_counter()
    for i in range(200_000):
        cache.put(i, i)
        cache.get(i // 2)
    assert time.perf_counter() - start < 10
    assert len(cache) == 100_000
