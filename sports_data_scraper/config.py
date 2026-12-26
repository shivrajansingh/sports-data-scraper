"""Runtime configuration, read from environment variables and validated up front."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from . import __version__
from .errors import ConfigError

DEFAULT_USER_AGENT = f"SportsDataScraper/{__version__} (responsible-use CLI; contact: alex@example.com)"
DEFAULT_TIMEOUT = 15.0
DEFAULT_DELAY = 1.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_MAX_PAGES = 50
DEFAULT_MAX_EVENTS = 500
DEFAULT_MAX_DAYS = 31
DETAIL_KINDS = ("statistics", "lineups", "h2h")
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Settings:
    base_url: str | None = None
    api_token: str | None = field(default=None, repr=False)
    user_agent: str = DEFAULT_USER_AGENT
    timeout: float = DEFAULT_TIMEOUT
    delay: float = DEFAULT_DELAY
    max_retries: int = DEFAULT_MAX_RETRIES
    max_pages: int = DEFAULT_MAX_PAGES
    max_events: int = DEFAULT_MAX_EVENTS
    max_days: int = DEFAULT_MAX_DAYS

    def __post_init__(self) -> None:
        if self.base_url is not None:
            cleaned = normalize_base_url(self.base_url)
            object.__setattr__(self, "base_url", cleaned)
        if self.api_token is not None:
            token = self.api_token.strip()
            object.__setattr__(self, "api_token", token or None)
        if not self.user_agent.strip():
            raise ConfigError("SPORTS_USER_AGENT must not be empty")
        if not 0 < self.timeout <= 120:
            raise ConfigError("timeout must be greater than 0 and at most 120 seconds")
        if not 0 <= self.delay <= 60:
            raise ConfigError("delay must be between 0 and 60 seconds")
        if not 0 <= self.max_retries <= 10:
            raise ConfigError("max_retries must be between 0 and 10")
        if not 1 <= self.max_pages <= 1000:
            raise ConfigError("max_pages must be between 1 and 1000")
        if not 1 <= self.max_events <= 100000:
            raise ConfigError("max_events must be between 1 and 100000")
        if not 1 <= self.max_days <= 366:
            raise ConfigError("max_days must be between 1 and 366")

    @property
    def redacted(self) -> dict[str, object]:
        return {
            "base_url": self.base_url,
            "api_token": "***" if self.api_token else None,
            "user_agent": self.user_agent,
            "timeout": self.timeout,
            "delay": self.delay,
            "max_retries": self.max_retries,
            "max_pages": self.max_pages,
            "max_events": self.max_events,
            "max_days": self.max_days,
        }

    def require_base_url(self) -> str:
        if not self.base_url:
            raise ConfigError(
                "No upstream configured. Set SPORTS_API_BASE_URL (or pass --base-url) "
                "to an API you are authorized to use, or run `--demo` for the offline fixtures."
            )
        return self.base_url


def normalize_base_url(value: str) -> str:
    raw = value.strip()
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https"):
        raise ConfigError("base URL must start with http:// or https://")
    if not parsed.hostname:
        raise ConfigError("base URL must include a host name")
    if parsed.username or parsed.password:
        raise ConfigError("base URL must not embed credentials; use SPORTS_API_TOKEN instead")
    if parsed.query or parsed.fragment:
        raise ConfigError("base URL must not contain a query string or fragment")
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ConfigError("base URL must use https:// (plain http is only allowed for localhost testing)")
    return raw.rstrip("/")


def _number(env: Mapping[str, str], name: str, default, cast, minimum, maximum):
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = cast(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number") from exc
    if isinstance(value, float) and math.isnan(value):
        raise ConfigError(f"{name} must be a number")
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return value


def load_settings(env: Mapping[str, str] | None = None, *, load_dotenv_file: bool = True) -> Settings:
    if load_dotenv_file:
        try:
            from dotenv import find_dotenv, load_dotenv
        except ImportError:
            pass
        else:
            dotenv_path = find_dotenv(usecwd=True)
            if dotenv_path:
                load_dotenv(dotenv_path, override=False)

    source: Mapping[str, str] = os.environ if env is None else env
    return Settings(
        base_url=source.get("SPORTS_API_BASE_URL") or None,
        api_token=source.get("SPORTS_API_TOKEN") or None,
        user_agent=source.get("SPORTS_USER_AGENT") or DEFAULT_USER_AGENT,
        timeout=_number(source, "SPORTS_REQUEST_TIMEOUT", DEFAULT_TIMEOUT, float, 0.1, 120),
        delay=_number(source, "SPORTS_REQUEST_DELAY", DEFAULT_DELAY, float, 0, 60),
        max_retries=_number(source, "SPORTS_MAX_RETRIES", DEFAULT_MAX_RETRIES, int, 0, 10),
        max_pages=_number(source, "SPORTS_MAX_PAGES", DEFAULT_MAX_PAGES, int, 1, 1000),
        max_events=_number(source, "SPORTS_MAX_EVENTS", DEFAULT_MAX_EVENTS, int, 1, 100000),
        max_days=_number(source, "SPORTS_MAX_DAYS", DEFAULT_MAX_DAYS, int, 1, 366),
    )
