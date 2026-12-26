"""Domain exceptions. Messages never contain credentials or tokens."""


class ScraperError(Exception):
    """Base class for all errors raised by this package."""


class ConfigError(ScraperError):
    """Invalid or missing configuration."""


class TransportError(ScraperError):
    """Network-level failure (DNS, connection, TLS, timeout)."""


class UpstreamError(ScraperError):
    """Upstream returned an unexpected HTTP status or malformed payload."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status
