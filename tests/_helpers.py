"""Shared test helpers. Nothing in the test-suite opens a network connection."""

from __future__ import annotations

import json
import stat
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sports_data_scraper.config import Settings
from sports_data_scraper.transport import HttpResponse


class QueueTransport:
    """Returns scripted responses (or raises scripted exceptions) and records calls."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, headers: Mapping[str, str]) -> HttpResponse:
        self.calls.append((url, dict(headers)))
        if not self.responses:
            raise AssertionError(f"unexpected request: {url}")
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    @staticmethod
    def json(payload: Any, status: int = 200, headers: Mapping[str, str] | None = None) -> HttpResponse:
        return HttpResponse(status, json.dumps(payload).encode("utf-8"), dict(headers or {}))


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "base_url": "https://api.example.com/v1",
        "api_token": "unit-test-token-value",
        "delay": 0.0,
        "timeout": 2.0,
        "max_retries": 2,
        "max_pages": 5,
    }
    values.update(overrides)
    return Settings(**values)


def temp_dir(testcase: Any) -> Path:
    holder = tempfile.TemporaryDirectory(prefix="sports-data-scraper-test-")
    testcase.addCleanup(holder.cleanup)
    path = Path(holder.name)
    return path


def make_read_only(path: Path) -> None:
    path.chmod(stat.S_IREAD)


def make_writable(path: Path) -> None:
    path.chmod(stat.S_IWRITE | stat.S_IREAD)
