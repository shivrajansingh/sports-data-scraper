import unittest

from sports_data_scraper.errors import ScraperError
from sports_data_scraper.fixtures import (
    build_demo_routes,
    demo_dates,
    load_demo_data,
    validate_demo_data,
)
from sports_data_scraper.transport import FixtureTransport


class DemoDataTests(unittest.TestCase):
    def test_demo_data_is_valid_and_fictional(self):
        data = load_demo_data()
        validate_demo_data(data)
        self.assertEqual([sport["id"] for sport in data["sports"]], ["football", "basketball", "tennis"])
        self.assertEqual(len(data["events"]), 7)
        self.assertEqual(demo_dates(), ["2025-03-08", "2025-03-09"])

    def test_validation_rejects_inconsistent_sport(self):
        data = load_demo_data()
        broken = {**data, "events": [dict(data["events"][0])]}
        broken["events"][0] = {**broken["events"][0], "sport": "curling"}
        with self.assertRaises(ScraperError):
            validate_demo_data(broken)

    def test_routes_cover_sports_events_and_details(self):
        routes = build_demo_routes()
        self.assertIn("/sports", routes)
        self.assertIn("/sports/football/events?date=2025-03-08", routes)
        self.assertIn("/events/evt-1001", routes)
        self.assertIn("/events/evt-1001/statistics", routes)
        self.assertIn("/events/evt-3001/h2h", routes)

    def test_pagination_uses_cursor_links(self):
        routes = build_demo_routes()
        first = routes["/sports/tennis/events?date=2025-03-08"]
        self.assertEqual([item["id"] for item in first["events"]], ["evt-3001"])
        self.assertIsNotNone(first["next"])
        second = routes[f"/sports/tennis/events?cursor={first['next']}&date=2025-03-08"]
        self.assertEqual([item["id"] for item in second["events"]], ["evt-3003"])
        self.assertIsNone(second["next"])
        single = routes["/sports/football/events?date=2025-03-08"]
        self.assertEqual(len(single["events"]), 1)
        self.assertIsNone(single["next"])

    def test_fixture_transport_normalises_query_order(self):
        routes = build_demo_routes()
        transport = FixtureTransport(routes)
        response = transport.get(
            "https://demo.invalid/sports/tennis/events?date=2025-03-08&cursor=page-1",
            {},
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(transport.calls, ["/sports/tennis/events?cursor=page-1&date=2025-03-08"])
        missing = transport.get("https://demo.invalid/nope", {})
        self.assertEqual(missing.status, 404)

    def test_failures_once_only_trigger_once(self):
        transport = FixtureTransport({"/sports": {"sports": []}}, failures_once={"/sports": 503})
        self.assertEqual(transport.get("https://demo.invalid/sports", {}).status, 503)
        self.assertEqual(transport.get("https://demo.invalid/sports", {}).status, 200)

    def test_failures_always_trigger_on_every_call(self):
        transport = FixtureTransport(
            {"/sports": {"sports": []}},
            failures_once={"/sports": 502},
            failures_always={"/sports": 503},
        )
        self.assertEqual(transport.get("https://demo.invalid/sports", {}).status, 503)
        self.assertEqual(transport.get("https://demo.invalid/sports", {}).status, 503)


if __name__ == "__main__":
    unittest.main()
