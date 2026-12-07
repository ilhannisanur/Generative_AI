# URL shortener library

## Idea

A URL shortener library that turns long URLs into short codes, lets me pick a custom alias, expands short URLs back to the original, and counts how often each short URL was opened.

## Constraints

- Python 3.12, standard library only. Everything is kept in memory.
- A module `url_shortener.py` at the workspace root with a class `URLShortener`:
  - `URLShortener(base_url: str = "https://sho.rt/")`. A short URL is `base_url` followed by the code.
  - `shorten(url: str, alias: str | None = None) -> str` returns the short URL.
    - The URL must use the `http` or `https` scheme and have a host; otherwise raise `ValueError`.
    - Without an alias, the code is 6 characters from `A-Z`, `a-z` and `0-9`, different from every code in use. Shortening a URL that already has a generated code returns the same short URL again.
    - An alias is 3 to 30 characters from `A-Z`, `a-z`, `0-9`, `-` and `_`; otherwise raise `ValueError`. An alias that is already in use for a different URL raises `ValueError`. Using the same alias for the same URL again returns the same short URL.
  - `expand(short: str) -> str` takes a short URL or a bare code and returns the original URL. Each call adds one click. An unknown code raises `KeyError`.
  - `clicks(short: str) -> int` returns the number of clicks of a short URL or code. An unknown code raises `KeyError`.
  - `delete(short: str) -> None` removes a short URL or code, so it can be reused. An unknown code raises `KeyError`.
