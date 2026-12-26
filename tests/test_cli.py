import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from sports_data_scraper import cli
from sports_data_scraper.transport import FixtureTransport, HttpResponse

from ._helpers import temp_dir

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_BASE_URL = "https://api.example.com"
FIXTURE_ROUTES = {
    "/sports": {"sports": [{"id": "football", "name": "Football"}, {"id": "tennis", "name": "Tennis"}]},
    "/sports/tennis/events?date=2025-03-08": {"events": [{"id": "evt-3001"}], "next": None},
    "/events/evt-3001": {
        "event": {
            "id": "evt-3001",
            "status": "finished",
            "tournament": {"id": "trn-301", "name": "Spring Open"},
            "home_team": {"name": "=Casey Rivera"},
            "away_team": {"name": "Taylor Brooks"},
        }
    },
    "/events/evt-3001/h2h": {"played": 1},
}


def run_cli(argv, env=None):
    stdout, stderr = io.StringIO(), io.StringIO()
    previous = os.environ.copy()
    try:
        if env is not None:
            os.environ.clear()
            os.environ.update(env)
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = cli.main(list(argv))
            except SystemExit as exc:  # argparse --help / --version / usage errors
                code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 2)
    finally:
        os.environ.clear()
        os.environ.update(previous)
    return code, stdout.getvalue(), stderr.getvalue()


class CliHelpTests(unittest.TestCase):
    def test_help_and_version(self):
        code, out, _ = run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("Sports Data Scraper", out)
        self.assertIn("--demo", out)
        self.assertIn("demo", out)
        self.assertIn("run", out)
        self.assertIn("check", out)

        code, out, _ = run_cli(["--version"])
        self.assertEqual(code, 0)
        self.assertIn("Sports Data Scraper", out)

        code, out, _ = run_cli([])
        self.assertEqual(code, 0)
        self.assertIn("usage:", out.lower())

        for command in ("demo", "run", "check"):
            code, out, _ = run_cli([command, "--help"])
            self.assertEqual(code, 0)
            self.assertIn(command, out)

    def test_unknown_arguments_fail_as_usage_error(self):
        code, _, err = run_cli(["--definitely-not-a-flag"])
        self.assertEqual(code, 2)
        self.assertIn("usage:", err.lower())

    def test_main_script_runs_as_subprocess(self):
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "main.py"), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            cwd=str(REPO_ROOT),
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Sports Data Scraper", result.stdout)


class DemoTests(unittest.TestCase):
    def test_demo_end_to_end_writes_expected_files(self):
        output = temp_dir(self) / "demo-out"
        code, out, err = run_cli(["--demo", "--output", str(output), "--quiet"])
        self.assertEqual(code, 0, err)
        self.assertIn("Demo complete: 7 events, 4 tournaments, 8 detail records", out)
        self.assertIn("Unavailable details after retries: evt-2001/statistics", out)
        self.assertIn("WARNING: Detail evt-2001/statistics unavailable: GET /events/evt-2001/statistics failed with HTTP 503", err)
        self.assertNotIn("demo.invalid", err)
        self.assertEqual(
            sorted(path.name for path in output.iterdir()),
            ["events.csv", "export.json", "run-summary.json"],
        )

        bundle = json.loads((output / "export.json").read_text(encoding="utf-8"))
        self.assertEqual(bundle["metadata"]["mode"], "demo")
        self.assertEqual(bundle["metadata"]["counts"], {"event_details": 8, "events": 7, "tournaments": 4})
        self.assertIn("no network", bundle["metadata"]["data_source"])
        self.assertEqual(len(bundle["events"]), 7)
        self.assertTrue(all(event["id"].startswith("evt-") for event in bundle["events"]))

        summary = json.loads((output / "run-summary.json").read_text(encoding="utf-8"))
        self.assertGreater(summary["requests"], 0)
        self.assertGreater(summary["retries"], 0)
        self.assertEqual(summary["unavailable_details"], ["evt-2001/statistics"])
        self.assertTrue(summary["generator"].startswith("sports-data-scraper "))

        csv_text = (output / "events.csv").read_text(encoding="utf-8")
        self.assertIn("Meadowbrook FC,Stonebridge United,2,1", csv_text)
        self.assertEqual(csv_text.count("\n"), 8)

    def test_demo_defaults_to_a_fresh_temp_directory(self):
        code, out, err = run_cli(["demo", "--quiet", "--format", "json"])
        self.assertEqual(code, 0, err)
        location = next(line for line in out.splitlines() if line.startswith("Output: ")).split("Output: ", 1)[1]
        path = Path(location)
        self.addCleanup(lambda: _remove_tree(path))
        self.assertTrue((path / "export.json").exists())
        self.assertFalse((path / "events.csv").exists())

    def test_demo_subcommand_filters(self):
        output = temp_dir(self) / "tennis"
        code, out, err = run_cli(
            ["demo", "-o", str(output), "--sports", "tennis", "--date", "2025-03-08", "--details", "h2h", "--format", "both"]
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Demo complete: 2 events, 1 tournaments, 1 detail records", out)
        bundle = json.loads((output / "export.json").read_text(encoding="utf-8"))
        self.assertEqual([item["id"] for item in bundle["events"]], ["evt-3001", "evt-3003"])
        self.assertEqual(bundle["metadata"]["detail_kinds"], ["h2h"])

    def test_demo_max_events_and_csv_only(self):
        output = temp_dir(self) / "capped"
        code, out, err = run_cli(["demo", "-o", str(output), "--max-events", "2", "--format", "csv"])
        self.assertEqual(code, 0, err)
        self.assertIn("Demo complete: 2 events", out)
        self.assertIn("Stopped at the --max-events limit (2)", out)
        self.assertEqual(sorted(path.name for path in output.iterdir()), ["events.csv", "run-summary.json"])

    def test_demo_rejects_unknown_sport_and_bad_details(self):
        output = temp_dir(self) / "bad"
        code, _, err = run_cli(["demo", "-o", str(output), "--sports", "curling"])
        self.assertEqual(code, 1)
        self.assertIn("unknown sport", err)

        code, _, err = run_cli(["demo", "-o", str(output), "--details", "passwords"])
        self.assertEqual(code, 1)
        self.assertIn("unknown detail kind", err)

    def test_demo_never_opens_a_network_socket(self):
        import socket

        import requests

        output = temp_dir(self) / "offline"
        original_send = requests.Session.send
        original_socket = socket.socket

        def refuse(*args, **kwargs):
            raise AssertionError("network access attempted during demo")

        requests.Session.send = refuse  # type: ignore[assignment]
        socket.socket = refuse  # type: ignore[assignment]
        try:
            code, out, err = run_cli(["--demo", "-o", str(output), "--quiet"])
        finally:
            requests.Session.send = original_send  # type: ignore[assignment]
            socket.socket = original_socket  # type: ignore[assignment]
        self.assertEqual(code, 0, err)
        self.assertIn("Demo complete: 7 events", out)


class RunAndCheckTests(unittest.TestCase):
    def setUp(self):
        self.original_transport = cli.RequestsTransport

        class OfflineTransport(FixtureTransport):
            def __init__(self, timeout=15.0):
                super().__init__(FIXTURE_ROUTES)
                self.timeout = timeout

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return False

        cli.RequestsTransport = OfflineTransport  # type: ignore[assignment]
        self.addCleanup(setattr, cli, "RequestsTransport", self.original_transport)

    def env(self, **extra):
        base = {"SPORTS_API_BASE_URL": FIXTURE_BASE_URL, "SPORTS_API_TOKEN": "unit-test-token-value"}
        base.update(extra)
        return base

    def test_run_requires_configured_upstream(self):
        code, _, err = run_cli(["run", "-o", str(temp_dir(self) / "out")], env={})
        self.assertEqual(code, 2)
        self.assertIn("SPORTS_API_BASE_URL", err)

    def test_run_collects_from_configured_upstream(self):
        output = temp_dir(self) / "run-out"
        code, out, err = run_cli(
            [
                "run",
                "--output",
                str(output),
                "--sports",
                "tennis",
                "--date",
                "2025-03-08",
                "--details",
                "h2h",
                "--delay",
                "0",
            ],
            env=self.env(),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Collected 1 events, 1 tournaments, 1 detail records", out)
        summary = json.loads((output / "run-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["upstream"], "https://api.example.com")
        self.assertEqual(summary["mode"], "live")
        exported = (output / "export.json").read_text(encoding="utf-8")
        self.assertNotIn("unit-test-token-value", exported)
        self.assertNotIn("unit-test-token-value", (output / "run-summary.json").read_text(encoding="utf-8"))
        csv_text = (output / "events.csv").read_text(encoding="utf-8")
        self.assertIn("'=Casey Rivera", csv_text)

    def test_run_builds_inclusive_date_range_and_caps_it(self):
        output = temp_dir(self) / "range-out"
        code, _, err = run_cli(
            [
                "run",
                "-o",
                str(output),
                "--sports",
                "tennis",
                "--start-date",
                "2025-03-07",
                "--end-date",
                "2025-03-09",
                "--delay",
                "0",
            ],
            env=self.env(),
        )
        self.assertEqual(code, 0, err)
        summary = json.loads((output / "run-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["dates"], ["2025-03-07", "2025-03-08", "2025-03-09"])

        code, _, err = run_cli(
            ["run", "-o", str(output), "--start-date", "2025-03-01", "--end-date", "2025-03-10", "--max-days", "3"],
            env=self.env(),
        )
        self.assertEqual(code, 2)
        self.assertIn("exceeds the limit", err)

    def test_run_rejects_half_open_range_and_bad_dates(self):
        code, _, err = run_cli(["run", "-o", str(temp_dir(self) / "x"), "--start-date", "2025-03-07"], env=self.env())
        self.assertEqual(code, 2)
        self.assertIn("must be provided together", err)
        code, _, err = run_cli(["run", "-o", str(temp_dir(self) / "x"), "--date", "yesterday"], env=self.env())
        self.assertEqual(code, 2)

    def test_run_reports_upstream_failure_without_leaking_token(self):
        routes = {"/sports": {"sports": [{"id": "football", "name": "Football"}]}}

        class NotFoundTransport(FixtureTransport):
            def __init__(self, timeout=15.0):
                super().__init__(routes)
                self.timeout = timeout

            def get(self, url, headers):
                path = self.cache_key(url)
                if path.startswith("/sports"):
                    return HttpResponse(404, b'{"error": "nope"}', {})
                return super().get(url, headers)

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return False

        cli.RequestsTransport = NotFoundTransport  # type: ignore[assignment]
        code, _, err = run_cli(["run", "-o", str(temp_dir(self) / "x"), "--sports", "football"], env=self.env())
        self.assertEqual(code, 1)
        self.assertIn("HTTP 404", err)
        self.assertNotIn("unit-test-token-value", err)
        self.assertNotIn("Authorization", err)
        self.assertIn("GET /sports failed with HTTP 404", err)

    def test_run_rejects_unsafe_base_url_override(self):
        code, _, err = run_cli(["run", "--base-url", "http://api.example.com/v1"], env={})
        self.assertEqual(code, 2)
        self.assertIn("https://", err)
        code, _, err = run_cli(["run", "--base-url", "https://user:pw@api.example.com/v1"], env={})
        self.assertEqual(code, 2)

    def test_check_lists_sports(self):
        code, out, err = run_cli(["check"], env=self.env())
        self.assertEqual(code, 0, err)
        self.assertIn("Upstream reachable: https://api.example.com", out)
        self.assertIn("football: Football", out)

        code, out, _ = run_cli(["check", "--json"], env=self.env())
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual([item["id"] for item in payload["sports"]], ["football", "tennis"])
        self.assertNotIn("unit-test-token-value", out)

    def test_check_requires_upstream(self):
        code, _, _ = run_cli(["check"], env={})
        self.assertEqual(code, 2)


def _remove_tree(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
