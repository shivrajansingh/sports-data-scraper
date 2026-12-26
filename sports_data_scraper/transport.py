"""HTTP transports.

`RequestsTransport` is the only component that touches the network. `FixtureTransport`
serves bundled demo data and is used by `--demo` and the test-suite, so neither ever
performs a live third-party request.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from .errors import TransportError

try:
    import requests
except ImportError:  # pragma: no cover - exercised only when requests is missing
    requests = None  # type: ignore[assignment]


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str]


class HttpTransport:
    def get(self, url: str, headers: Mapping[str, str]) -> HttpResponse:
        raise NotImplementedError


class RequestsTransport(HttpTransport):
    """Thin wrapper around `requests` with redirects disabled and bounded reads."""

    max_bytes = 8 * 1024 * 1024

    def __init__(self, timeout: float = 15.0) -> None:
        if requests is None:
            raise TransportError("The 'requests' package is required for live runs. Install requirements.txt.")
        self.timeout = timeout
        self._session = requests.Session()
        self._session.max_redirects = 0

    def get(self, url: str, headers: Mapping[str, str]) -> HttpResponse:
        try:
            response = self._session.get(
                url,
                headers=dict(headers),
                timeout=(min(5.0, self.timeout), self.timeout),
                allow_redirects=False,
                stream=True,
            )
        except requests.RequestException as exc:
            raise TransportError(f"request failed ({type(exc).__name__})") from exc

        try:
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > self.max_bytes:
                    raise TransportError("upstream response exceeded the size limit")
                chunks.append(chunk)
            return HttpResponse(response.status_code, b"".join(chunks), dict(response.headers))
        except requests.RequestException as exc:
            raise TransportError(f"response read failed ({type(exc).__name__})") from exc
        finally:
            response.close()

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> RequestsTransport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


class FixtureTransport(HttpTransport):
    """Offline transport backed by an in-memory mapping of "path?query" to JSON payload.

    `failures_once` maps a route to an HTTP status returned on its first call only, so
    transient retry behaviour can be demonstrated and tested without network access.
    `failures_always` maps a route to an HTTP status returned on every call, so bounded
    retries and graceful degradation can be demonstrated too.
    """

    def __init__(
        self,
        routes: Mapping[str, Any],
        failures_once: Mapping[str, int] | None = None,
        failures_always: Mapping[str, int] | None = None,
    ) -> None:
        self._routes = {self.cache_key(key): value for key, value in routes.items()}
        self._failures_once = {self.cache_key(key): value for key, value in (failures_once or {}).items()}
        self._failures_always = {self.cache_key(key): value for key, value in (failures_always or {}).items()}
        self.calls: list[str] = []

    @staticmethod
    def cache_key(url: str) -> str:
        if url.startswith(("http://", "https://")):
            parts = urlsplit(url)
            path, query = parts.path, parts.query
        else:
            path, _, query = url.partition("?")
        pairs = sorted(parse_qsl(query, keep_blank_values=True))
        encoded = "&".join(f"{key}={value}" for key, value in pairs)
        return f"{path}?{encoded}" if encoded else path

    def get(self, url: str, headers: Mapping[str, str]) -> HttpResponse:
        del headers
        key = self.cache_key(url)
        self.calls.append(key)
        if key in self._failures_always:
            status = self._failures_always[key]
            return HttpResponse(status, b'{"error": "simulated upstream failure"}', {"Content-Type": "application/json"})
        if key in self._failures_once:
            status = self._failures_once.pop(key)
            return HttpResponse(status, b'{"error": "simulated transient failure"}', {"Content-Type": "application/json"})
        if key not in self._routes:
            return HttpResponse(404, b'{"error": "not found in fixtures"}', {"Content-Type": "application/json"})
        payload = json.dumps(self._routes[key]).encode("utf-8")
        return HttpResponse(200, payload, {"Content-Type": "application/json"})
