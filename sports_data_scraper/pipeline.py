"""Collection pipeline shared by live runs and the offline demo."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from .client import ClientStats, SportsAPIClient, is_safe_event_id
from .config import DETAIL_KINDS, Settings
from .errors import ScraperError, UpstreamError
from .storage import JsonlStore

log = logging.getLogger("sports_data_scraper")

ISO_FORMAT = "%Y-%m-%d"
COLLECTIONS = ("events", "tournaments", "event_details")


@dataclass
class RunResult:
    collections: dict[str, dict[str, dict]] = field(default_factory=dict)
    stats: ClientStats = field(default_factory=ClientStats)
    sports: list[dict[str, str]] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    detail_kinds: tuple[str, ...] = ()
    unavailable_details: list[str] = field(default_factory=list)
    skipped_events: int = 0
    max_events_reached: bool = False

    def counts(self) -> dict[str, int]:
        return {name: len(docs) for name, docs in sorted(self.collections.items())}


def mask_secrets(text: str, settings: Settings) -> str:
    masked = text
    for secret in (settings.api_token, settings.base_url):
        if secret and len(secret) >= 4:
            masked = masked.replace(secret, "***")
    return masked


def parse_dates(values: Sequence[str]) -> list[str]:
    days: list[date] = []
    for raw in values:
        for part in str(raw).split(","):
            part = part.strip()
            if not part:
                continue
            try:
                days.append(date.fromisoformat(part))
            except ValueError as exc:
                raise ScraperError(f"invalid date {part!r}; expected YYYY-MM-DD") from exc
    return [day.strftime(ISO_FORMAT) for day in sorted(set(days))]


def date_range(start: date, end: date) -> list[date]:
    if end < start:
        raise ScraperError("end date must not be before start date")
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def select_sports(available: Iterable[dict[str, str]], wanted: Sequence[str] | None) -> list[dict[str, str]]:
    items = list(available)
    if not wanted:
        return items
    wanted_ids = {item.strip() for item in wanted if item.strip()}
    known = {item["id"] for item in items}
    unknown = sorted(wanted_ids - known)
    if unknown:
        raise ScraperError(f"unknown sport id(s): {', '.join(unknown)} (available: {', '.join(sorted(known))})")
    return [item for item in items if item["id"] in wanted_ids]


def normalize_detail_kinds(values: Iterable[str] | None) -> tuple[str, ...]:
    if not values:
        return ()
    wanted: set[str] = set()
    for value in values:
        for part in str(value).split(","):
            part = part.strip().lower()
            if not part:
                continue
            if part not in DETAIL_KINDS:
                raise ScraperError(f"unknown detail kind {part!r} (choose from: {', '.join(DETAIL_KINDS)})")
            wanted.add(part)
    return tuple(kind for kind in DETAIL_KINDS if kind in wanted)


def collect(
    client: SportsAPIClient,
    store: JsonlStore,
    *,
    dates: Sequence[str],
    sports: Sequence[str] | None = None,
    detail_kinds: Sequence[str] = (),
    max_events: int = 500,
) -> RunResult:
    kinds = tuple(kind for kind in DETAIL_KINDS if kind in set(detail_kinds))
    result = RunResult(dates=list(dates), detail_kinds=kinds)
    result.sports = select_sports(client.list_sports(), sports)
    if not result.sports:
        raise ScraperError("upstream returned no sports to collect")

    discovered: dict[str, tuple[str, str]] = {}

    for sport in result.sports:
        sport_id = sport["id"]
        for day in dates:
            try:
                listed = client.list_events(sport_id, day)
            except UpstreamError as exc:
                log.warning(
                    "Skipping event list for %s on %s: %s", sport_id, day, mask_secrets(str(exc), client.settings)
                )
                continue
            for item in listed:
                event_id = str(item.get("id", "")).strip()
                if not is_safe_event_id(event_id):
                    result.skipped_events += 1
                    log.warning("Skipping %s event on %s with an unusable id", sport_id, day)
                    continue
                discovered.setdefault(event_id, (sport_id, day))

    collected = 0
    for event_id, (sport_id, day) in discovered.items():
        if collected >= max_events:
            result.max_events_reached = True
            break
        try:
            event = client.get_event(event_id)
        except UpstreamError as exc:
            result.skipped_events += 1
            log.warning("Skipping event %s: %s", event_id, mask_secrets(str(exc), client.settings))
            continue
        record = dict(event)
        record["id"] = event_id
        if not record.get("sport"):
            record["sport"] = sport_id
        if not record.get("date"):
            record["date"] = day
        collected += 1
        store.upsert("events", record)

        tournament = record.get("tournament")
        if isinstance(tournament, dict) and tournament.get("id") not in (None, ""):
            tournament_record = dict(tournament)
            tournament_record.setdefault("sport", record["sport"])
            store.upsert("tournaments", tournament_record)

        for kind in kinds:
            try:
                payload = client.get_event_detail(event_id, kind)
            except UpstreamError as exc:
                if exc.status == 404:
                    continue
                result.unavailable_details.append(f"{event_id}/{kind}")
                log.warning("Detail %s/%s unavailable: %s", event_id, kind, mask_secrets(str(exc), client.settings))
                continue
            detail_record = dict(payload)
            detail_record["event_id"] = event_id
            detail_record["kind"] = kind
            store.upsert("event_details", detail_record)

    result.collections = {name: dict(store.load(name)) for name in COLLECTIONS}
    result.stats = client.stats
    result.unavailable_details.sort()
    return result


def run_demo(
    settings: Settings,
    store: JsonlStore,
    *,
    dates: Sequence[str] | None = None,
    sports: Sequence[str] | None = None,
    detail_kinds: Sequence[str] = DETAIL_KINDS,
    max_events: int | None = None,
) -> RunResult:
    from .fixtures import (
        DEMO_UNAVAILABLE_ROUTES,
        build_demo_routes,
        demo_dates,
        load_demo_data,
    )
    from .transport import FixtureTransport

    data = load_demo_data()
    transport = FixtureTransport(build_demo_routes(data), failures_always=DEMO_UNAVAILABLE_ROUTES)
    client = SportsAPIClient(
        settings,
        transport,
        base_url="https://demo.invalid",
        sleep=lambda seconds: None,
    )
    return collect(
        client,
        store,
        dates=list(dates) if dates else demo_dates(),
        sports=sports,
        detail_kinds=detail_kinds,
        max_events=max_events if max_events is not None else settings.max_events,
    )
