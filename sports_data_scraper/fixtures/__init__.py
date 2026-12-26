"""Bundled, entirely fictional demo data and the route table derived from it."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any

from ..errors import ScraperError

DEMO_PAGE_SIZE = 1
DEMO_UNAVAILABLE_ROUTES = {
    "/events/evt-2001/statistics": 503,
}


@lru_cache(maxsize=1)
def load_demo_data() -> dict[str, Any]:
    raw = resources.files(__package__).joinpath("demo_data.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    validate_demo_data(data)
    return data


def validate_demo_data(data: dict[str, Any]) -> None:
    sports = data.get("sports")
    events = data.get("events")
    if not isinstance(sports, list) or not isinstance(events, list):
        raise ScraperError("demo data must contain 'sports' and 'events' lists")
    sport_ids = {item["id"] for item in sports}
    seen: set[str] = set()
    for item in events:
        event = item["event"]
        if item["sport"] not in sport_ids:
            raise ScraperError(f"demo event {item['id']} references an unknown sport")
        if event["id"] != item["id"]:
            raise ScraperError(f"demo event id mismatch for {item['id']}")
        if item["id"] in seen:
            raise ScraperError(f"duplicate demo event id {item['id']}")
        seen.add(item["id"])
        if event.get("sport") != item["sport"]:
            raise ScraperError(f"demo event {item['id']} has an inconsistent sport")


def demo_dates() -> list[str]:
    return sorted({item["date"] for item in load_demo_data()["events"]})


def build_demo_routes(data: dict[str, Any] | None = None, *, page_size: int = DEMO_PAGE_SIZE) -> dict[str, Any]:
    data = data or load_demo_data()
    routes: dict[str, Any] = {"/sports": {"sports": data["sports"]}}
    for sport in data["sports"]:
        sport_id = sport["id"]
        dates = sorted({item["date"] for item in data["events"] if item["sport"] == sport_id})
        for day in dates:
            items = [
                item["event"]
                for item in data["events"]
                if item["sport"] == sport_id and item["date"] == day
            ]
            _add_paginated(routes, f"/sports/{sport_id}/events", day, items, page_size)
    for item in data["events"]:
        routes[f"/events/{item['id']}"] = {"event": item["event"]}
        for kind, payload in sorted(item.get("details", {}).items()):
            routes[f"/events/{item['id']}/{kind}"] = payload
    return routes


def _add_paginated(
    routes: dict[str, Any], path: str, day: str, items: list[dict[str, Any]], page_size: int
) -> None:
    offsets = list(range(0, max(len(items), 1), page_size))
    for index, offset in enumerate(offsets):
        page = items[offset : offset + page_size]
        following = offsets[index + 1] if index + 1 < len(offsets) else None
        cursor = f"page-{following}" if following is not None else None
        # Keys use the sorted-query form that FixtureTransport looks up.
        key = f"{path}?cursor=page-{offset}&date={day}" if offset else f"{path}?date={day}"
        routes[key] = {"events": page, "next": cursor}
