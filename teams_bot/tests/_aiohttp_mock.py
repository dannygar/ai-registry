"""Shared aiohttp mock helpers for surface tests.

Avoids requiring ``aresponses``: builds a fake :class:`aiohttp.ClientSession`
that returns canned ``(status, headers, json_body)`` responses keyed by
``(method, url_substring)``. URLs are matched by ``startswith`` so query
strings don't need to be reproduced exactly.
"""
from __future__ import annotations

from typing import Any, Iterable
from unittest.mock import MagicMock


class FakeResponse:
    """Async context manager mimicking ``aiohttp.ClientResponse``."""

    def __init__(
        self,
        status: int = 200,
        json_body: Any = None,
        headers: dict | None = None,
        content_type: str = "application/json",
    ) -> None:
        self.status = status
        self._json = json_body if json_body is not None else {}
        self.headers = headers or {}
        self.content_type = content_type

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        return None

    async def json(self) -> Any:
        return self._json

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")


class FakeSession:
    """Stand-in for ``aiohttp.ClientSession`` matching by ``(method, url-prefix)``.

    Construct with a list of ``(method, url_prefix, FakeResponse)`` tuples.
    The first tuple whose method matches and whose URL is a prefix of the
    requested URL wins. Once consumed, a tuple is removed so sequential
    requests can return different responses.
    """

    def __init__(
        self,
        routes: Iterable[tuple[str, str, FakeResponse]],
        *,
        sticky: bool = False,
    ) -> None:
        self._routes = list(routes)
        self._sticky = sticky
        self.requests: list[tuple[str, str]] = []

    def _match(self, method: str, url: str) -> FakeResponse:
        for i, (m, prefix, resp) in enumerate(self._routes):
            if m.upper() == method.upper() and url.startswith(prefix):
                if not self._sticky:
                    self._routes.pop(i)
                return resp
        raise AssertionError(f"FakeSession: no route for {method} {url}")

    def get(self, url: str, **_kwargs: Any) -> FakeResponse:
        self.requests.append(("GET", url))
        return self._match("GET", url)

    def post(self, url: str, **_kwargs: Any) -> FakeResponse:
        self.requests.append(("POST", url))
        return self._match("POST", url)

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        return None


def patch_aiohttp_client_session(monkeypatch, module, session: FakeSession) -> None:
    """Patch ``module.aiohttp.ClientSession`` to return ``session``."""
    fake_aiohttp = MagicMock()
    fake_aiohttp.ClientSession = lambda *_a, **_kw: session
    # Preserve the real exception types that callers may reference.
    import aiohttp as _real

    fake_aiohttp.ClientResponseError = _real.ClientResponseError
    fake_aiohttp.ContentTypeError = _real.ContentTypeError
    monkeypatch.setattr(module, "aiohttp", fake_aiohttp)
