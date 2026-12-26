import unittest

from sports_data_scraper.config import Settings, load_settings, normalize_base_url
from sports_data_scraper.errors import ConfigError, ScraperError
from sports_data_scraper.pipeline import (
    normalize_detail_kinds,
    parse_dates,
    select_sports,
)


class ConfigTests(unittest.TestCase):
    def test_defaults_do_not_include_an_upstream(self):
        settings = load_settings({}, load_dotenv_file=False)
        self.assertIsNone(settings.base_url)
        self.assertIsNone(settings.api_token)
        self.assertEqual(settings.delay, 1.0)
        self.assertEqual(settings.max_retries, 3)
        with self.assertRaises(ConfigError):
            settings.require_base_url()

    def test_env_values_are_read_and_token_is_redacted(self):
        settings = load_settings(
            {
                "SPORTS_API_BASE_URL": "https://api.example.com/v1/",
                "SPORTS_API_TOKEN": "  secret-token-value  ",
                "SPORTS_REQUEST_DELAY": "0.5",
                "SPORTS_MAX_RETRIES": "4",
            },
            load_dotenv_file=False,
        )
        self.assertEqual(settings.base_url, "https://api.example.com/v1")
        self.assertEqual(settings.api_token, "secret-token-value")
        self.assertEqual(settings.delay, 0.5)
        self.assertEqual(settings.max_retries, 4)
        self.assertNotIn("secret-token-value", repr(settings))
        self.assertEqual(settings.redacted["api_token"], "***")

    def test_invalid_numbers_are_rejected(self):
        for name, value in (
            ("SPORTS_REQUEST_DELAY", "abc"),
            ("SPORTS_REQUEST_DELAY", "-1"),
            ("SPORTS_MAX_RETRIES", "99"),
            ("SPORTS_REQUEST_TIMEOUT", "0"),
            ("SPORTS_MAX_PAGES", "1.5"),
            ("SPORTS_MAX_DAYS", "nan"),
        ):
            with self.subTest(name=name, value=value), self.assertRaises(ConfigError):
                load_settings({name: value}, load_dotenv_file=False)

    def test_base_url_validation(self):
        self.assertEqual(normalize_base_url(" https://api.example.com/v1/// "), "https://api.example.com/v1")
        self.assertEqual(normalize_base_url("http://localhost:8080"), "http://localhost:8080")
        for bad in (
            "ftp://api.example.com",
            "api.example.com",
            "https://",
            "https://user:pass@api.example.com",
            "https://api.example.com/v1?key=abc",
            "https://api.example.com/v1#frag",
            "http://api.example.com",
        ):
            with self.subTest(url=bad), self.assertRaises(ConfigError):
                normalize_base_url(bad)

    def test_blank_token_becomes_none(self):
        self.assertIsNone(Settings(api_token="   ").api_token)

    def test_settings_limits_are_enforced(self):
        with self.assertRaises(ConfigError):
            Settings(timeout=0)
        with self.assertRaises(ConfigError):
            Settings(max_retries=11)
        with self.assertRaises(ConfigError):
            Settings(user_agent="  ")


class ParsingTests(unittest.TestCase):
    def test_parse_dates_deduplicates_and_sorts(self):
        self.assertEqual(parse_dates(["2025-03-09, 2025-03-08", "2025-03-08"]), ["2025-03-08", "2025-03-09"])
        self.assertEqual(parse_dates([]), [])
        with self.assertRaises(ScraperError):
            parse_dates(["09/03/2025"])

    def test_detail_kinds_are_validated(self):
        self.assertEqual(normalize_detail_kinds(["h2h,statistics"]), ("statistics", "h2h"))
        self.assertEqual(normalize_detail_kinds(None), ())
        with self.assertRaises(ScraperError):
            normalize_detail_kinds(["statistics; DROP TABLE"])

    def test_select_sports_validates_ids(self):
        sports = [{"id": "football", "name": "Football"}, {"id": "tennis", "name": "Tennis"}]
        self.assertEqual(select_sports(sports, ["tennis"]), [sports[1]])
        self.assertEqual(select_sports(sports, None), sports)
        with self.assertRaises(ScraperError):
            select_sports(sports, ["curling"])


if __name__ == "__main__":
    unittest.main()
