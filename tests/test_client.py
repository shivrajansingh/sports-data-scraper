import unittest

from sports_data_scraper.client import SportsAPIClient, build_url, is_safe_event_id
from sports_data_scraper.errors import UpstreamError
from sports_data_scraper.transport import FixtureTransport, HttpResponse

from ._helpers import QueueTransport, make_settings


class ClientTests(unittest.TestCase):
    def make_client(self, responses, **overrides):
        self.transport = QueueTransport(responses)
        self.calls = self.transport.calls
        self.sleeps = []
        settings = make_settings(**overrides)
        return SportsAPIClient(settings, self.transport, sleep=self.sleeps.append)

    def test_url_building_encodes_and_sorts_query(self):
        self.assertEqual(build_url("https://api.example.com", "/sports"), "https://api.example.com/sports")
        self.assertEqual(
            build_url("https://api.example.com", "/sports/foot ball/events", {"date": "2025-03-08", "cursor": "a b"}),
            "https://api.example.com/sports/foot ball/events?cursor=a+b&date=2025-03-08",
        )

    def test_headers_include_token_only_when_configured(self):
        client = self.make_client([QueueTransport.json({"sports": []})])
        client.list_sports()
        url, headers = self.calls[0]
        self.assertEqual(url, "https://api.example.com/v1/sports")
        self.assertEqual(headers["Authorization"], "Bearer unit-test-token-value")
        self.assertIn("SportsDataScraper", headers["User-Agent"])

        anonymous = self.make_client([QueueTransport.json({"sports": []})], api_token=None)
        anonymous.list_sports()
        self.assertNotIn("Authorization", self.calls[0][1])

    def test_successful_responses_are_cached(self):
        client = self.make_client([QueueTransport.json({"event": {"id": "evt-1"}})])
        first = client.get_event("evt-1")
        second = client.get_event("evt-1")
        self.assertEqual(first, second)
        self.assertEqual(client.stats.requests, 1)
        self.assertEqual(client.stats.cache_hits, 1)

    def test_transient_status_is_retried_with_backoff(self):
        client = self.make_client(
            [
                HttpResponse(429, b"slow down", {"Retry-After": "2"}),
                HttpResponse(503, b"busy", {}),
                QueueTransport.json({"sports": [{"id": "football", "name": "Football"}]}),
            ]
        )
        sports = client.list_sports()
        self.assertEqual(sports, [{"id": "football", "name": "Football"}])
        self.assertEqual(client.stats.retries, 2)
        self.assertEqual(len(self.sleeps), 1)

    def test_retries_are_bounded_and_error_has_no_token(self):
        client = self.make_client([HttpResponse(503, b"busy", {}) for _ in range(3)])
        with self.assertRaises(UpstreamError) as ctx:
            client.list_sports()
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(client.stats.requests, 3)
        self.assertNotIn("unit-test-token-value", str(ctx.exception))
        self.assertNotIn("api.example.com", str(ctx.exception))

    def test_client_errors_are_not_retried(self):
        client = self.make_client([HttpResponse(404, b"{}", {})])
        with self.assertRaises(UpstreamError) as ctx:
            client.list_sports()
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(client.stats.retries, 0)

    def test_non_json_body_is_reported_without_echoing_it(self):
        client = self.make_client([HttpResponse(200, b"<html>not json</html>", {})])
        with self.assertRaises(UpstreamError) as ctx:
            client.list_sports()
        self.assertIn("non-JSON", str(ctx.exception))
        self.assertNotIn("html", str(ctx.exception).lower())

    def test_network_errors_are_retried_then_raised(self):
        from sports_data_scraper.errors import TransportError

        client = self.make_client([TransportError("request failed (ConnectionError)") for _ in range(3)])
        with self.assertRaises(TransportError):
            client.list_sports()
        self.assertEqual(client.stats.requests, 3)

    def test_pagination_follows_cursor_until_exhausted(self):
        client = self.make_client(
            [
                QueueTransport.json({"events": [{"id": "a"}], "next": "c1"}),
                QueueTransport.json({"events": [{"id": "b"}], "next": "c2"}),
                QueueTransport.json({"events": [{"id": "c"}], "next": None}),
            ]
        )
        events = client.list_events("football", "2025-03-08")
        self.assertEqual([item["id"] for item in events], ["a", "b", "c"])
        self.assertIn("cursor=c1", self.calls[1][0])
        self.assertIn("cursor=c2", self.calls[2][0])

    def test_pagination_stops_on_repeating_cursor(self):
        client = self.make_client(
            [
                QueueTransport.json({"events": [], "next": "loop"}),
                QueueTransport.json({"events": [], "next": "loop"}),
            ]
        )
        with self.assertRaises(UpstreamError):
            client.list_events("football", "2025-03-08")

    def test_pagination_respects_page_limit(self):
        client = self.make_client(
            [QueueTransport.json({"events": [], "next": f"c{index}"}) for index in range(5)],
            max_pages=2,
        )
        with self.assertRaises(UpstreamError):
            client.list_events("football", "2025-03-08")
        self.assertEqual(len(self.calls), 2)

    def test_malformed_shapes_are_rejected(self):
        for payload in ([], {"sports": "nope"}, {}, {"events": {}}, {"event": []}):
            with self.subTest(payload=payload):
                client = self.make_client([QueueTransport.json(payload)])
                with self.assertRaises(UpstreamError):
                    if "sports" in payload or payload == []:
                        client.list_sports()
                    elif "events" in payload:
                        client.list_events("football", "2025-03-08")
                    else:
                        client.get_event("evt-1")

    def test_sport_and_event_ids_are_path_escaped(self):
        client = self.make_client(
            [
                QueueTransport.json({"events": [], "next": None}),
                QueueTransport.json({"event": {"id": "x"}}),
                QueueTransport.json({"stats": {}}),
            ]
        )
        client.list_events("../admin", "2025-03-08")
        client.get_event("evt 1/../x")
        client.get_event_detail("evt-1", "h2h")
        self.assertIn("/sports/..%2Fadmin/events?", self.calls[0][0])
        self.assertIn("/events/evt%201%2F..%2Fx", self.calls[1][0])
        self.assertTrue(self.calls[2][0].endswith("/events/evt-1/h2h"))

    def test_unknown_detail_kind_is_refused_before_any_request(self):
        client = self.make_client([])
        with self.assertRaises(ValueError):
            client.get_event_detail("evt-1", "../secrets")

    def test_event_id_allow_list(self):
        self.assertTrue(is_safe_event_id("evt-1001"))
        for bad in ("", "a b", "../x", "x" * 65, "id?x=1", "id/1"):
            self.assertFalse(is_safe_event_id(bad))

    def test_fixture_backed_client_reads_demo_data(self):
        from sports_data_scraper.fixtures import build_demo_routes

        transport = FixtureTransport(build_demo_routes())
        client = SportsAPIClient(make_settings(), transport, base_url="https://demo.invalid")
        self.assertEqual(len(client.list_sports()), 3)
        events = client.list_events("tennis", "2025-03-08")
        self.assertEqual([item["id"] for item in events], ["evt-3001", "evt-3003"])
        self.assertTrue(any("cursor=page-1" in call for call in transport.calls))
        self.assertIn("/sports/tennis/events?date=2025-03-08", transport.calls)
        event = client.get_event(events[0]["id"])
        self.assertIn("home_team", event)


if __name__ == "__main__":
    unittest.main()
