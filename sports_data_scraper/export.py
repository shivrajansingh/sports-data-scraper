"""Export stored collections to JSON and flat CSV files."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from . import __version__
from .errors import ScraperError

CSV_FORMATS = frozenset({"csv", "both"})
JSON_FORMATS = frozenset({"json", "both"})
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

EVENT_COLUMNS = (
    "id",
    "sport",
    "date",
    "start_time",
    "status",
    "round",
    "tournament_id",
    "tournament_name",
    "home_team",
    "away_team",
    "score_home",
    "score_away",
    "venue",
    "city",
)


def csv_safe(value: Any) -> str:
    """Neutralise spreadsheet formula injection for string cells."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if text and text[0] in FORMULA_PREFIXES and not _is_number(text):
        return "'" + text
    return text


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def event_row(event: dict[str, Any]) -> dict[str, str]:
    tournament = event.get("tournament") if isinstance(event.get("tournament"), dict) else {}
    home = event.get("home_team") if isinstance(event.get("home_team"), dict) else {}
    away = event.get("away_team") if isinstance(event.get("away_team"), dict) else {}
    score = event.get("score") if isinstance(event.get("score"), dict) else {}
    venue = event.get("venue") if isinstance(event.get("venue"), dict) else {}
    row = {
        "id": event.get("id"),
        "sport": event.get("sport"),
        "date": event.get("date"),
        "start_time": event.get("start_time"),
        "status": event.get("status"),
        "round": event.get("round"),
        "tournament_id": tournament.get("id"),
        "tournament_name": tournament.get("name"),
        "home_team": home.get("name"),
        "away_team": away.get("name"),
        "score_home": score.get("home"),
        "score_away": score.get("away"),
        "venue": venue.get("name"),
        "city": venue.get("city"),
    }
    return {key: csv_safe(row[key]) for key in EVENT_COLUMNS}


def write_json_bundle(
    directory: Path,
    collections: dict[str, Iterable[dict[str, Any]]],
    *,
    metadata: dict[str, Any],
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    bundle: dict[str, Any] = {"metadata": {**metadata, "generator": f"sports-data-scraper {__version__}"}}
    counts: dict[str, int] = {}
    for name in sorted(collections):
        items = sorted(collections[name], key=lambda doc: json.dumps(doc, sort_keys=True, default=str))
        bundle[name] = items
        counts[name] = len(items)
    bundle["metadata"]["counts"] = counts
    path = directory / "export.json"
    _atomic_write_text(path, json.dumps(bundle, indent=2, ensure_ascii=False) + "\n")
    return path


def write_events_csv(directory: Path, events: Iterable[dict[str, Any]]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    rows = sorted((event_row(event) for event in events), key=lambda row: (row["date"], row["id"]))
    path = directory / "events.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(EVENT_COLUMNS), quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)
    return path


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def parse_formats(value: str) -> tuple[str, ...]:
    normalized = value.strip().lower()
    if normalized == "json":
        return ("json",)
    if normalized == "csv":
        return ("csv",)
    if normalized == "both":
        return ("json", "csv")
    raise ScraperError(f"unsupported export format: {value!r} (choose json, csv, or both)")
