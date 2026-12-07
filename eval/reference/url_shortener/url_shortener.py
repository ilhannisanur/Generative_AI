"""Reference solution for the URL shortener spec."""

import re
import secrets
import string
from urllib.parse import urlparse

CODE_ALPHABET = string.ascii_letters + string.digits
CODE_LENGTH = 6
ALIAS_PATTERN = re.compile(r"[A-Za-z0-9_-]{3,30}")


class URLShortener:
    def __init__(self, base_url: str = "https://sho.rt/") -> None:
        self.base_url = base_url
        self._urls: dict[str, str] = {}  # code -> original URL
        self._clicks: dict[str, int] = {}
        self._generated: dict[str, str] = {}  # original URL -> generated code

    def shorten(self, url: str, alias: str | None = None) -> str:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"not an http or https URL: {url!r}")
        if alias is not None:
            if not ALIAS_PATTERN.fullmatch(alias):
                raise ValueError(f"invalid alias: {alias!r}")
            existing = self._urls.get(alias)
            if existing is not None and existing != url:
                raise ValueError(f"alias already in use: {alias!r}")
            code = alias
        elif url in self._generated:
            code = self._generated[url]
        else:
            code = self._new_code()
            self._generated[url] = code
        if code not in self._urls:
            self._urls[code] = url
            self._clicks[code] = 0
        return self.base_url + code

    def expand(self, short: str) -> str:
        code = self._known(short)
        self._clicks[code] += 1
        return self._urls[code]

    def clicks(self, short: str) -> int:
        return self._clicks[self._known(short)]

    def delete(self, short: str) -> None:
        code = self._known(short)
        url = self._urls.pop(code)
        del self._clicks[code]
        if self._generated.get(url) == code:
            del self._generated[url]

    def _known(self, short: str) -> str:
        code = short.removeprefix(self.base_url)
        if code not in self._urls:
            raise KeyError(short)
        return code

    def _new_code(self) -> str:
        while True:
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if code not in self._urls:
                return code
