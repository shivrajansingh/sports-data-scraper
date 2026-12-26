import unittest

from sports_data_scraper.client import SportsAPIClient
from sports_data_scraper.pipeline import collect, mask_secrets, run_demo
from sports_data_scraper.storage import JsonlStore
from sports_data_scraper.transport import FixtureTransport, HttpResponse

from ._helpers import make_settings, temp_dir


def _sports_route():
    return {"/sports": {"sports": [{"id": "football", "name": "Football"}]}}


class DemoPipelineTests(unittest.TestCase):
    def test_run_demo_collects_all_fixture_data(self):
        root = temp_dir(self)
        store = JsonlStore(root)
        settings = make_settings(max_retries=2)
        result = run_demo(settings, store)
        self.assertEqual(result.dates, ["2025-03-08", "2025-03-09"])
        self.assertEqual(result.counts(), {"event_details": 8, "events": 7, "tournaments": 4})
        self.assertEqual(result.unavailable_details, ["evt-2001/statistics"])
        self.assertEqual(result.skipped_events, 0)
        self.assertGreater(result.stats.retries, 0)
        self.assertEqual(result.stats.cache_hits, 0)

        events = store.load("events")
        self.assertEqual(events["evt-3002"]["sport"], "tennis")
        self.assertEqual(events["evt-3002"]["date"], "2025-03-09")
        self.assertEqual(events["evt-1001"]["date"], "2025-03-08")
        self.assertNotIn("tournament", events["evt-3002"])
        details = store.load("event_details")
        self.assertEqual(details["evt-1001::lineups"]["home"]["formation"], "4-3-3")
        self.assertEqual(details["evt-3001::h2h"]["played"], 3)
        self.assertNotIn("evt-2001::statistics", details)
        self.assertNotIn("evt-3002::statistics", details)
        self.assertEqual(store.load("tournaments")["trn-201"]["name"], "Continental Basketball League")
        store.flush()
        self.assertTrue((root / "events.jsonl").exists())

    def test_run_demo_supports_filters_and_limits(self):
        store = JsonlStore(temp_dir(self))
        result = run_demo(make_settings(), store, sports=["tennis"], dates=["2025-03-08"], detail_kinds=("h2h",))
        self.assertEqual(set(result.collections["events"]), {"evt-3001", "evt-3003"})
        self.assertEqual(set(result.collections["event_details"]), {"evt-3001::h2h"})

        capped = run_demo(make_settings(), JsonlStore(temp_dir(self)), sports=["football"], max_events=1)
        self.assertTrue(capped.max_events_reached)
        self.assertEqual(len(capped.collections["events"]), 1)

    def test_run_demo_never_touches_sockets(self):
        import socket

        import requests

        original_send = requests.Session.send
        original_connect = socket.socket.connect

        def refuse(*args, **kwargs):
            raise AssertionError("network access attempted during demo")

        requests.Session.send = refuse  # type: ignore[assignment]
        socket.socket.connect = refuse  # type: ignore[assignment]
        try:
            result = run_demo(make_settings(), JsonlStore(temp_dir(self)), sports=["tennis"], dates=["2025-03-09"])
        finally:
            requests.Session.send = original_send  # type: ignore[assignment]
            socket.socket.connect = original_connect  # type: ignore[assignment]
        self.assertEqual(set(result.collections["events"]), {"evt-3002"})
        self.assertEqual(result.unavailable_details, [])


class CollectTests(unittest.TestCase):
    def run_collect(self, routes, **kwargs):
        transport = FixtureTransport(routes)
        client = SportsAPIClient(make_settings(delay=0.0, max_retries=1), transport, base_url="https://demo.invalid", sleep=lambda s: None)
        store = JsonlStore(temp_dir(self))
        result = collect(client, store, dates=kwargs.pop("dates", ["2025-03-08"]), **kwargs)
        return result, transport

    def test_event_listed_on_two_dates_is_fetched_once(self):
        routes = {
            **_sports_route(),
            "/sports/football/events?cursor=page-2&date=2025-03-08": {"events": [{"id": "evt-1"}], "next": None},
            "/sports/football/events?date=2025-03-08": {"events": [{"id": "evt-1"}], "next": "page-2"},
            "/sports/football/events?date=2025-03-09": {"events": [{"id": "evt-1"}], "next": None},
            "/events/evt-1": {"event": {"id": "evt-1", "sport": "football"}},
        }
        result, transport = self.run_collect(routes, dates=["2025-03-08", "2025-03-09"])
        self.assertEqual(len(result.collections["events"]), 1)
        self.assertEqual(result.collections["events"]["evt-1"]["date"], "2025-03-08")
        self.assertEqual(transport.calls.count("/events/evt-1"), 1)

    def test_failing_event_list_is_skipped_and_reported(self):
        routes = {
            **_sports_route(),
            "/sports/football/events?date=2025-03-08": {"events": [{"id": "evt-1"}], "next": None},
            "/events/evt-1": {"event": {"id": "evt-1"}},
        }
        result, _ = self.run_collect(routes, dates=["2025-03-08", "2025-03-09"])
        self.assertEqual(len(result.collections["events"]), 1)

    def test_unsafe_event_ids_are_skipped(self):
        routes = {
            **_sports_route(),
            "/sports/football/events?date=2025-03-08": {"events": [{"id": "../admin"}, {"id": ""}, {"id": "evt-1"}], "next": None},
            "/events/evt-1": {"event": {"id": "evt-1"}},
        }
        result, transport = self.run_collect(routes)
        self.assertEqual(result.skipped_events, 2)
        self.assertEqual(set(result.collections["events"]), {"evt-1"})
        self.assertFalse(any("../admin" in call for call in transport.calls))

    def test_detail_404_is_ignored_and_other_failures_are_bounded(self):
        routes = {
            **_sports_route(),
            "/sports/football/events?date=2025-03-08": {"events": [{"id": "evt-1"}], "next": None},
            "/events/evt-1": {"event": {"id": "evt-1", "tournament": {"id": "trn-1", "name": "Cup"}}},
            "/events/evt-1/statistics": {"possession": {"home": 50, "away": 50}},
            "/events/evt-1/h2h": {"home": 1},
        }
        transports = []

        class FailingH2H(FixtureTransport):
            def get(self, url, headers):
                if url.endswith("/h2h"):
                    self.calls.append(self.cache_key(url))
                    return HttpResponse(503, b"busy", {})
                return super().get(url, headers)

        transport = FailingH2H(routes)
        transports.append(transport)
        client = SportsAPIClient(make_settings(delay=0.0, max_retries=1), transport, base_url="https://demo.invalid", sleep=lambda s: None)
        store = JsonlStore(temp_dir(self))
        result = collect(client, store, dates=["2025-03-08"], detail_kinds=("statistics", "lineups", "h2h"))
        self.assertEqual(result.unavailable_details, ["evt-1/h2h"])
        self.assertEqual(set(result.collections["event_details"]), {"evt-1::statistics"})
        self.assertEqual(result.collections["tournaments"]["trn-1"]["sport"], "football")
        self.assertIn("/events/evt-1/lineups", transport.calls)
        retried_h2h = [call for call in transport.calls if call == "/events/evt-1/h2h"]
        self.assertEqual(len(retried_h2h), 2)

    def test_missing_event_payload_is_skipped(self):
        routes = {
            **_sports_route(),
            "/sports/football/events?date=2025-03-08": {"events": [{"id": "evt-missing"}, {"id": "evt-1"}], "next": None},
            "/events/evt-1": {"event": {"id": "evt-1"}},
        }
        result, _ = self.run_collect(routes)
        self.assertEqual(result.skipped_events, 1)
        self.assertEqual(set(result.collections["events"]), {"evt-1"})

    def test_max_events_caps_events_fetched_in_a_run(self):
        routes = {
            **_sports_route(),
            "/sports/football/events?date=2025-03-08": {"events": [{"id": "evt-1"}, {"id": "evt-2"}], "next": None},
            "/events/evt-1": {"event": {"id": "evt-1"}},
            "/events/evt-2": {"event": {"id": "evt-2"}},
        }
        result, transport = self.run_collect(routes, max_events=1)
        self.assertTrue(result.max_events_reached)
        self.assertEqual(set(result.collections["events"]), {"evt-1"})
        self.assertNotIn("/events/evt-2", transport.calls)

    def test_mask_secrets_removes_token_and_base_url(self):
        settings = make_settings()
        text = mask_secrets("failed https://api.example.com/v1/sports with unit-test-token-value", settings)
        self.assertNotIn("unit-test-token-value", text)
        self.assertNotIn("api.example.com", text)


if __name__ == "__main__":
    unittest.main()
