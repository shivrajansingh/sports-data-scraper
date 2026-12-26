"""Command-line interface for Sports Data Scraper."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import __version__
from .client import SportsAPIClient
from .config import DETAIL_KINDS, Settings, load_settings
from .errors import ConfigError, ScraperError, TransportError, UpstreamError
from .export import parse_formats, write_events_csv, write_json_bundle
from .pipeline import (
    RunResult,
    collect,
    date_range,
    normalize_detail_kinds,
    parse_dates,
    run_demo,
)
from .storage import JsonlStore
from .transport import RequestsTransport

log = logging.getLogger("sports_data_scraper")

EXIT_OK = 0
EXIT_RUNTIME = 1
EXIT_USAGE = 2


OVERRIDE_FIELDS = (
    "base_url",
    "api_token",
    "delay",
    "max_retries",
    "timeout",
    "max_pages",
    "max_events",
    "max_days",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="Sports Data Scraper",
        description=(
            "Collect scheduled sports events, tournaments and optional event details from a JSON API "
            "you are authorized to use, or explore bundled fictional fixtures with --demo."
        ),
        epilog=(
            "Configuration is read from SPORTS_API_BASE_URL, SPORTS_API_TOKEN and related variables "
            "(see .env.example). No upstream is contacted unless you configure one. "
            "Respect the upstream's terms of service, robots policy and rate limits."
        ),
    )
    parser.add_argument("--version", action="version", version=f"Sports Data Scraper {__version__}")
    subparsers = parser.add_subparsers(
        dest="command", metavar="COMMAND", title="commands", description="run `Sports Data Scraper COMMAND --help` for command options"
    )

    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--quiet", action="store_true", help="only print warnings and the final summary")
    shared.add_argument("--output", "-o", type=Path, help="directory for exported files")
    shared.add_argument("--format", choices=("json", "csv", "both"), default="both", help="export format (default: both)")
    shared.add_argument("--sports", action="append", metavar="ID", help="only collect these sport ids (repeatable)")
    shared.add_argument("--date", action="append", metavar="YYYY-MM-DD", help="event date to collect (repeatable)")
    shared.add_argument("--details", action="append", metavar="KINDS", help=f"event detail kinds, comma separated ({', '.join(DETAIL_KINDS)})")

    demo = subparsers.add_parser(
        "demo",
        parents=[shared],
        help="run against bundled fictional fixtures (no network)",
        description=(
            "Run the full pipeline against bundled, entirely fictional fixture data. "
            "No network connection is opened. Without --output, results are stored in a new temporary directory."
        ),
    )
    _add_config_flags(demo)

    live = subparsers.add_parser(
        "run",
        parents=[shared],
        help="collect from the configured upstream API",
        description=(
            "Collect data from an upstream JSON API that you are authorized to access. "
            "Set SPORTS_API_BASE_URL (or pass --base-url) first; use `check` to verify connectivity."
        ),
    )
    live.add_argument("--base-url", help="upstream API base URL (overrides SPORTS_API_BASE_URL)")
    live.add_argument("--api-token", help="optional bearer token (overrides SPORTS_API_TOKEN; prefer the environment)")
    live.add_argument("--start-date", metavar="YYYY-MM-DD", help="first date of a range (UTC calendar days)")
    live.add_argument("--end-date", metavar="YYYY-MM-DD", help="last date of a range, inclusive")
    _add_config_flags(live)

    check = subparsers.add_parser(
        "check",
        help="validate configuration and list sports exposed by the upstream (one request)",
        description="Validate configuration and confirm that the configured upstream answers GET /sports.",
    )
    check.add_argument("--base-url", help="upstream API base URL (overrides SPORTS_API_BASE_URL)")
    check.add_argument("--api-token", help="optional bearer token (overrides SPORTS_API_TOKEN; prefer the environment)")
    check.add_argument("--json", action="store_true", help="print the sport list as JSON")
    check.add_argument("--quiet", action="store_true", help="only print warnings and the final summary")
    _add_config_flags(check)
    return parser


def _add_config_flags(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("rate limiting and limits")
    group.add_argument("--delay", type=float, default=None, help="base backoff in seconds for retries (default: 1.0)")
    group.add_argument("--max-retries", type=int, default=None, help="retries for transient failures (default: 3)")
    group.add_argument("--timeout", type=float, default=None, help="per-request timeout in seconds (default: 15)")
    group.add_argument("--max-pages", type=int, default=None, help="pagination cap per event list (default: 50)")
    group.add_argument("--max-events", type=int, default=None, help="stop after this many events per run (default: 500)")
    group.add_argument("--max-days", type=int, default=None, help="cap on the number of dates per run (default: 31)")


def configure_logging(quiet: bool) -> None:
    log.handlers.clear()
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.WARNING if quiet else logging.INFO)
    log.propagate = False


def settings_from_args(args: argparse.Namespace) -> Settings:
    """Merge environment/.env settings with explicit command-line overrides."""
    base = load_settings()
    overrides = {
        name: getattr(args, name, None)
        for name in OVERRIDE_FIELDS
        if getattr(args, name, None) is not None
    }
    return replace(base, **overrides) if overrides else base


def _parse_cli_dates(values: Sequence[str]) -> list[str]:
    try:
        return parse_dates(values)
    except ScraperError as exc:
        raise ConfigError(str(exc)) from exc


def resolve_dates(args: argparse.Namespace, settings: Settings) -> list[str]:
    explicit = _parse_cli_dates(getattr(args, "date", None) or [])
    start_raw = getattr(args, "start_date", None)
    end_raw = getattr(args, "end_date", None)
    if bool(start_raw) != bool(end_raw):
        raise ConfigError("--start-date and --end-date must be provided together")
    dates = set(explicit)
    if start_raw and end_raw:
        try:
            start = date.fromisoformat(start_raw)
            end = date.fromisoformat(end_raw)
        except ValueError as exc:
            raise ConfigError("dates must use the YYYY-MM-DD format") from exc
        dates.update(day.strftime("%Y-%m-%d") for day in date_range(start, end))
    if not dates:
        dates.add(datetime.now(timezone.utc).date().strftime("%Y-%m-%d"))
        log.info("No dates given; defaulting to today (UTC): %s", max(dates))
    chosen = sorted(dates)
    if len(chosen) > settings.max_days:
        raise ConfigError(f"{len(chosen)} dates requested, which exceeds the limit of {settings.max_days} (see --max-days)")
    return chosen


def _default_output(command: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = (Path(tempfile.gettempdir()) / "sports-data-scraper") if command == "demo" else (Path.cwd() / "out")
    return base / f"{command}-{stamp}"


def _resolve_output(args: argparse.Namespace) -> Path:
    if args.output is not None:
        return Path(args.output).expanduser()
    return _default_output(args.command)


def export_run(
    output: Path,
    result: RunResult,
    formats: Sequence[str],
    *,
    metadata: dict[str, Any],
) -> list[Path]:
    output.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    if "json" in formats:
        written.append(
            write_json_bundle(
                output,
                {
                    "events": result.collections.get("events", {}).values(),
                    "tournaments": result.collections.get("tournaments", {}).values(),
                    "event_details": result.collections.get("event_details", {}).values(),
                },
                metadata=metadata,
            )
        )
    if "csv" in formats:
        written.append(write_events_csv(output, result.collections.get("events", {}).values()))
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generator": f"sports-data-scraper {__version__}",
        **metadata,
        "counts": result.counts(),
        "requests": result.stats.requests,
        "retries": result.stats.retries,
        "cache_hits": result.stats.cache_hits,
        "skipped_events": result.skipped_events,
        "unavailable_details": result.unavailable_details,
        "max_events_reached": result.max_events_reached,
        "written_files": sorted(path.name for path in written),
    }
    summary_path = output / "run-summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    written.append(summary_path)
    return written


def cmd_demo(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    kinds = normalize_detail_kinds(args.details) if args.details else tuple(DETAIL_KINDS)
    dates = _parse_cli_dates(args.date) if args.date else None
    output = _resolve_output(args)
    demo_settings = replace(
        settings,
        delay=0.0,
        max_retries=args.max_retries if args.max_retries is not None else 2,
    )
    store = JsonlStore(output)
    log.info("Running offline demo against bundled fictional fixtures")
    result = run_demo(demo_settings, store, dates=dates, sports=args.sports, detail_kinds=kinds, max_events=args.max_events)
    metadata = {
        "mode": "demo",
        "data_source": "bundled fictional fixtures (no network)",
        "dates": result.dates,
        "sports": [item["id"] for item in result.sports],
        "detail_kinds": list(result.detail_kinds),
    }
    files = export_run(output, result, parse_formats(args.format), metadata=metadata)
    print(f"Demo complete: {result.counts().get('events', 0)} events, {result.counts().get('tournaments', 0)} tournaments, {result.counts().get('event_details', 0)} detail records")
    print(f"Requests served from bundled fixtures: {result.stats.requests} (retries: {result.stats.retries})")
    if result.unavailable_details:
        print("Unavailable details after retries: " + ", ".join(result.unavailable_details))
    if result.skipped_events:
        print(f"Skipped events: {result.skipped_events}")
    if result.max_events_reached:
        print(f"Stopped at the --max-events limit ({demo_settings.max_events})")
    print("Output: " + str(output))
    for path in files:
        print(f"  - {path.name}")
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    settings.require_base_url()
    kinds = normalize_detail_kinds(args.details) if args.details else ()
    dates = resolve_dates(args, settings)
    output = _resolve_output(args)
    store = JsonlStore(output)
    with RequestsTransport(timeout=settings.timeout) as transport:
        client = SportsAPIClient(settings, transport)
        log.info("Collecting for %d date(s) from a configured upstream", len(dates))
        result = collect(
            client,
            store,
            dates=dates,
            sports=args.sports,
            detail_kinds=kinds,
            max_events=settings.max_events,
        )
    metadata = {
        "mode": "live",
        "upstream": _safe_origin(settings.base_url),
        "dates": result.dates,
        "sports": [item["id"] for item in result.sports],
        "detail_kinds": list(result.detail_kinds),
    }
    files = export_run(output, result, parse_formats(args.format), metadata=metadata)
    counts = result.counts()
    print(f"Collected {counts.get('events', 0)} events, {counts.get('tournaments', 0)} tournaments, {counts.get('event_details', 0)} detail records")
    print(f"Requests: {result.stats.requests} (retries: {result.stats.retries})")
    if result.unavailable_details:
        print("Unavailable details: " + ", ".join(result.unavailable_details))
    if result.skipped_events:
        print(f"Skipped events: {result.skipped_events}")
    if result.max_events_reached:
        print(f"Stopped at the max events limit ({settings.max_events})")
    print("Output: " + str(output))
    for path in files:
        print(f"  - {path.name}")
    return EXIT_OK


def cmd_check(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    settings.require_base_url()
    with RequestsTransport(timeout=settings.timeout) as transport:
        client = SportsAPIClient(settings, transport)
        sports = client.list_sports()
    if args.json:
        print(json.dumps({"upstream": _safe_origin(settings.base_url), "sports": sports}, indent=2))
    else:
        print(f"Upstream reachable: {_safe_origin(settings.base_url)}")
        print(f"Sports ({len(sports)}):")
        for item in sports:
            print(f"  - {item['id']}: {item['name']}")
    return EXIT_OK


def _safe_origin(base_url: str | None) -> str:
    if not base_url:
        return "(unset)"
    parts = urlsplit(base_url)
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if parts.port:
        host = f"{host}:{parts.port}"
    return f"{parts.scheme}://{host}{parts.path}"


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--demo" in raw:
        raw = [item for item in raw if item != "--demo"]
        raw.insert(0, "demo")
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
    parser = build_parser()
    args = parser.parse_args(raw)
    configure_logging(getattr(args, "quiet", False))
    if not args.command:
        parser.print_help()
        return EXIT_OK
    handlers = {"demo": cmd_demo, "run": cmd_run, "check": cmd_check}
    try:
        return handlers[args.command](args)
    except (ConfigError, ValueError) as exc:
        log.error("Configuration error: %s", exc)
        return EXIT_USAGE
    except (TransportError, UpstreamError, ScraperError) as exc:
        log.error("%s", exc)
        return EXIT_RUNTIME
    except OSError as exc:
        log.error("Filesystem error (%s)", type(exc).__name__)
        return EXIT_RUNTIME
    except KeyboardInterrupt:
        log.error("Interrupted")
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
