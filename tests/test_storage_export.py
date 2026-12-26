import csv
import json
import unittest
from pathlib import Path

from sports_data_scraper.errors import ScraperError
from sports_data_scraper.export import (
    CSV_FORMATS,
    JSON_FORMATS,
    csv_safe,
    event_row,
    parse_formats,
    write_events_csv,
    write_json_bundle,
)
from sports_data_scraper.storage import JsonlStore

from ._helpers import temp_dir


class StoreTests(unittest.TestCase):
    def test_upsert_deduplicates_round_trips_and_tracks_changes(self):
        root = temp_dir(self)
        store = JsonlStore(root)
        self.assertFalse(store.count("events"))
        self.assertTrue(store.upsert("events", {"id": "evt-1", "status": "scheduled"}))
        self.assertFalse(store.upsert("events", {"id": "evt-1", "status": "scheduled"}))
        self.assertTrue(store.upsert("events", {"id": "evt-1", "status": "finished"}))
        store.upsert("events", {"id": "evt-2", "status": "finished"})
        written = store.flush()
        self.assertEqual([path.name for path in written], ["events.jsonl"])
        self.assertEqual(store.flush(), [])

        reloaded = JsonlStore(root)
        docs = reloaded.load("events")
        self.assertEqual(set(docs), {"evt-1", "evt-2"})
        self.assertEqual(docs["evt-1"]["status"], "finished")

    def test_event_details_use_composite_key(self):
        store = JsonlStore(temp_dir(self))
        store.upsert("event_details", {"event_id": "evt-1", "kind": "statistics", "x": 1})
        store.upsert("event_details", {"event_id": "evt-1", "kind": "h2h", "x": 2})
        store.upsert("event_details", {"event_id": "evt-1", "kind": "h2h", "x": 3})
        self.assertEqual(store.count("event_details"), 2)

    def test_documents_without_keys_are_refused(self):
        store = JsonlStore(temp_dir(self))
        with self.assertRaises(ScraperError):
            store.upsert("events", {"name": "no id here"})

    def test_collection_names_are_restricted(self):
        store = JsonlStore(temp_dir(self))
        for bad in ("../escape", "events/../x", "Events", "", "a b"):
            with self.subTest(name=bad), self.assertRaises(ScraperError):
                store.load(bad)

    def test_corrupt_lines_are_ignored_on_load(self):
        root = temp_dir(self)
        (root / "events.jsonl").write_text(
            '{"id": "ok"}\nnot json\n[1, 2]\n{"name": "no key"}\n\n', encoding="utf-8"
        )
        store = JsonlStore(root)
        self.assertEqual(store.documents("events"), [{"id": "ok"}])

    def test_atomic_write_leaves_no_temp_files(self):
        root = temp_dir(self)
        store = JsonlStore(root)
        store.upsert("events", {"id": "evt-1"})
        store.flush()
        self.assertEqual(sorted(path.name for path in root.iterdir()), ["events.jsonl"])


class ExportTests(unittest.TestCase):
    def test_parse_formats(self):
        self.assertEqual(parse_formats("both"), ("json", "csv"))
        self.assertEqual(parse_formats(" JSON "), ("json",))
        self.assertEqual(parse_formats("csv"), ("csv",))
        self.assertIn("csv", CSV_FORMATS)
        self.assertIn("json", JSON_FORMATS)
        with self.assertRaises(ScraperError):
            parse_formats("xml")

    def test_csv_safe_neutralises_formula_prefixes(self):
        self.assertEqual(csv_safe("=HYPERLINK(\"https://example.com\")"), "'=HYPERLINK(\"https://example.com\")")
        self.assertEqual(csv_safe("+1+1"), "'+1+1")
        self.assertEqual(csv_safe("-2+3"), "'-2+3")
        self.assertEqual(csv_safe("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(csv_safe("\tcmd"), "'\tcmd")
        self.assertEqual(csv_safe("normal text"), "normal text")
        self.assertEqual(csv_safe(-3), "-3")
        self.assertEqual(csv_safe(0), "0")
        self.assertEqual(csv_safe(None), "")
        self.assertEqual(csv_safe(True), "true")

    def test_event_row_flattens_nested_fields(self):
        row = event_row(
            {
                "id": "evt-1",
                "sport": "football",
                "date": "2025-03-08",
                "tournament": {"id": "trn-1", "name": "=Cup"},
                "home_team": {"name": "Alpha"},
                "away_team": {"name": "Beta"},
                "score": {"home": 1, "away": 0},
                "venue": {"name": "Park", "city": "Fairview"},
            }
        )
        self.assertEqual(row["tournament_name"], "'=Cup")
        self.assertEqual(row["home_team"], "Alpha")
        self.assertEqual(row["score_home"], "1")
        self.assertEqual(row["city"], "Fairview")

    def test_csv_and_json_bundles_round_trip(self):
        root = temp_dir(self) / "nested" / "out"
        events = [
            {"id": "evt-2", "date": "2025-03-09", "home_team": {"name": "=Evil"}, "score": {"home": 0, "away": 0}},
            {"id": "evt-1", "date": "2025-03-08", "home_team": {"name": "Alpha"}, "score": {"home": 1, "away": 0}},
        ]
        csv_path = write_events_csv(root, events)
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([row["id"] for row in rows], ["evt-1", "evt-2"])
        self.assertEqual(rows[1]["home_team"], "'=Evil")

        json_path = write_json_bundle(
            root,
            {"events": events, "tournaments": [{"id": "trn-1"}]},
            metadata={"mode": "test"},
        )
        bundle = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(bundle["metadata"]["mode"], "test")
        self.assertEqual(bundle["metadata"]["counts"], {"events": 2, "tournaments": 1})
        self.assertEqual([item["id"] for item in bundle["events"]], ["evt-1", "evt-2"])
        self.assertTrue(bundle["metadata"]["generator"].startswith("sports-data-scraper "))
        self.assertEqual(sorted(path.name for path in Path(root).iterdir()), ["events.csv", "export.json"])


if __name__ == "__main__":
    unittest.main()
