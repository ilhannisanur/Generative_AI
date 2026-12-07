"""Hidden acceptance tests for the URL shortener spec. Run from the workspace root."""

import re

import pytest
from url_shortener import URLShortener

CODE = re.compile(r"[A-Za-z0-9]{6}")


def code_of(short: str, base: str = "https://sho.rt/") -> str:
    assert short.startswith(base)
    return short[len(base) :]


def test_shorten_returns_base_url_and_six_character_code() -> None:
    short = URLShortener().shorten("https://example.com/a/very/long/path?q=1")
    assert CODE.fullmatch(code_of(short))


def test_custom_base_url() -> None:
    short = URLShortener("http://s.test/").shorten("http://example.com")
    assert CODE.fullmatch(code_of(short, "http://s.test/"))


def test_expand_round_trip_with_short_url_and_code() -> None:
    shortener = URLShortener()
    url = "https://example.com/page"
    short = shortener.shorten(url)
    assert shortener.expand(short) == url
    assert shortener.expand(code_of(short)) == url


def test_same_url_gets_same_short_url() -> None:
    shortener = URLShortener()
    assert shortener.shorten("https://example.com") == shortener.shorten("https://example.com")


def test_codes_are_unique() -> None:
    shortener = URLShortener()
    shorts = {shortener.shorten(f"https://example.com/{i}") for i in range(2000)}
    assert len(shorts) == 2000


@pytest.mark.parametrize(
    "url", ["example.com", "ftp://example.com/file", "https://", "", "javascript:alert(1)"]
)
def test_invalid_urls_are_rejected(url: str) -> None:
    with pytest.raises(ValueError):
        URLShortener().shorten(url)


def test_alias() -> None:
    shortener = URLShortener()
    assert shortener.shorten("https://example.com", alias="my-link_1") == "https://sho.rt/my-link_1"
    assert shortener.expand("my-link_1") == "https://example.com"


@pytest.mark.parametrize("alias", ["ab", "x" * 31, "has space", "slash/", "dot."])
def test_invalid_aliases_are_rejected(alias: str) -> None:
    with pytest.raises(ValueError):
        URLShortener().shorten("https://example.com", alias=alias)


def test_alias_in_use_for_another_url_is_rejected() -> None:
    shortener = URLShortener()
    shortener.shorten("https://example.com/a", alias="taken")
    assert shortener.shorten("https://example.com/a", alias="taken") == "https://sho.rt/taken"
    with pytest.raises(ValueError):
        shortener.shorten("https://example.com/b", alias="taken")


def test_clicks_count_expansions() -> None:
    shortener = URLShortener()
    short = shortener.shorten("https://example.com")
    assert shortener.clicks(short) == 0
    shortener.expand(short)
    shortener.expand(code_of(short))
    assert shortener.clicks(short) == 2
    assert shortener.clicks(code_of(short)) == 2


def test_unknown_codes_raise_key_error() -> None:
    shortener = URLShortener()
    for call in (shortener.expand, shortener.clicks, shortener.delete):
        with pytest.raises(KeyError):
            call("nope42")


def test_delete_frees_the_code() -> None:
    shortener = URLShortener()
    shortener.shorten("https://example.com/a", alias="reuse")
    shortener.delete("https://sho.rt/reuse")
    with pytest.raises(KeyError):
        shortener.expand("reuse")
    assert shortener.shorten("https://example.com/b", alias="reuse") == "https://sho.rt/reuse"
    assert shortener.expand("reuse") == "https://example.com/b"
