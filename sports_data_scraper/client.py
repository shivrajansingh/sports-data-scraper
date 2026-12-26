"""Client for the configurable upstream JSON API.

Upstream contract (see README "Upstream API contract"):

    GET {base}/sports                                -> {"sports": [{"id", "name"}, ...]}
    GET {base}/sports/{sport}/events?date=YYYY-MM-DD -> {"events": [{"id": ...}, ...], "next": cursor|null}
    GET {base}/events/{event_id}                     -> {"event": {...}}
    GET {base}/events/{event_id}/{kind}              -> arbitrary JSON object
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

from .config import DETAIL_KINDS, Settings
from .errors import TransportError, UpstreamError
from .transport import HttpTransport

RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})
SAFE_EVENT_ID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")


def is_safe_event_id(value: str) -> bool:
    return bool(value) and len(value) <= 64 and all(ch in SAFE_EVENT_ID_CHARS for ch in value)


def build_url(base_url: str, path: str, params: Mapping[str, str] | None = None) -> str:
    url = f"{base_url}{path}"
    if params:
        return f"{url}?{urlencode(sorted(params.items()))}"
    return url


@dataclass
class ClientStats:
    requests: int = 0
    retries: int = 0
    cache_hits: int = 0


class SportsAPIClient:
    def __init__(
        self,
        settings: Settings,
        transport: HttpTransport,
        *,
        base_url: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
        stats: ClientStats | None = None,
    ) -> None:
        self.base_url = (base_url or settings.require_base_url()).rstrip("/")
        self.settings = settings
        self.transport = transport
        self._sleep = sleep
        self.stats = stats or ClientStats()
        self._cache: dict[str, Any] = {}

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": self.settings.user_agent,
        }
        if self.settings.api_token:
            headers["Authorization"] = f"Bearer {self.settings.api_token}"
        return headers

    def _describe(self, path: str) -> str:
        return f"GET {path}"

    def get_json(self, path: str, params: Mapping[str, str] | None = None) -> Any:
        url = build_url(self.base_url, path, params)
        key = f"{path}?{urlencode(sorted(params.items()))}" if params else path
        if key in self._cache:
            self.stats.cache_hits += 1
            return self._cache[key]

        label = self._describe(key)
        headers = self._headers()
        attempt = 0
        while True:
            attempt += 1
            self.stats.requests += 1
            try:
                response = self.transport.get(url, headers)
            except TransportError:
                if attempt > self.settings.max_retries:
                    raise
                self._backoff(attempt, label)
                continue

            if 200 <= response.status < 300:
                data = self._decode(response.body, label)
                self._cache[key] = data
                return data
            if response.status in RETRYABLE_STATUSES and attempt <= self.settings.max_retries:
                retry_after = _retry_after(response.headers)
                self._backoff(attempt, label, retry_after)
                continue
            raise UpstreamError(f"{label} failed with HTTP {response.status}", status=response.status)

    def _backoff(self, attempt: int, label: str, retry_after: float | None = None) -> None:
        self.stats.retries += 1
        wait = min(30.0, self.settings.delay * (2 ** (attempt - 1)))
        if retry_after is not None:
            wait = max(wait, min(retry_after, 30.0))
        if wait > 0:
            self._sleep(wait)

    @staticmethod
    def _decode(body: bytes, label: str) -> Any:
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UpstreamError(f"{label} returned a non-JSON body") from exc

    def list_sports(self) -> list[dict[str, str]]:
        payload = self.get_json("/sports")
        items = payload.get("sports") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            raise UpstreamError("GET /sports returned an unexpected payload shape")
        sports: list[dict[str, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            sport_id = str(item.get("id", "")).strip()
            if not sport_id:
                continue
            sports.append({"id": sport_id, "name": str(item.get("name") or sport_id).strip()})
        return sports

    def list_events(self, sport: str, date: str) -> list[dict[str, Any]]:
        path = f"/sports/{quote(sport, safe='')}/events"
        events: list[dict[str, Any]] = []
        seen_cursors: set[str] = set()
        cursor: str | None = None
        for _ in range(self.settings.max_pages):
            params = {"date": date}
            if cursor:
                params["cursor"] = cursor
            payload = self.get_json(path, params)
            if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
                raise UpstreamError(f"GET {path} returned an unexpected payload shape")
            events.extend(item for item in payload["events"] if isinstance(item, dict))
            next_cursor = payload.get("next")
            if not next_cursor:
                return events
            next_cursor = str(next_cursor)
            if next_cursor in seen_cursors:
                raise UpstreamError(f"GET {path} returned a repeating pagination cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        raise UpstreamError(f"GET {path} exceeded the pagination limit of {self.settings.max_pages} pages")

    def get_event(self, event_id: str) -> dict[str, Any]:
        payload = self.get_json(f"/events/{quote(event_id, safe='')}")
        event = payload.get("event") if isinstance(payload, dict) else None
        if not isinstance(event, dict):
            raise UpstreamError(f"GET /events/{event_id} returned an unexpected payload shape")
        return event

    def get_event_detail(self, event_id: str, kind: str) -> dict[str, Any]:
        if kind not in DETAIL_KINDS:
            raise ValueError(f"unsupported detail kind: {kind}")
        payload = self.get_json(f"/events/{quote(event_id, safe='')}/{kind}")
        if not isinstance(payload, dict):
            raise UpstreamError(f"GET /events/{event_id}/{kind} returned an unexpected payload shape")
        return payload


def _retry_after(headers: Mapping[str, str]) -> float | None:
    raw = None
    for key, value in headers.items():
        if key.lower() == "retry-after":
            raw = value
            break
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None
