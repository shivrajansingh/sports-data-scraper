"""Repository hygiene checks.

The forbidden markers are assembled from fragments at runtime so this file does not
itself contain the strings it guards against.
"""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {".py", ".md", ".txt", ".toml", ".json", ".jsonl", ".example", ".in", ".yml", ".yaml", ".cfg", ".ini"}
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "out", "build", "dist"}

FORBIDDEN_MARKERS = [
    "".join(reversed(part)) for part in (
        "erocsafos",  # legacy sports data brand
        "nohtypafos",
        "najarvihs",
        "moc.najarvihs",
        "moc.baltig",
        "//bdognom",
        "eparcsfc",
        "784053435",
        "072754906",
        "4wSmLjLyehEAA",
    )
]


def _iter_text_files():
    for path in sorted(REPO_ROOT.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in path.relative_to(REPO_ROOT).parts):
            continue
        if path.name == ".env" or path.suffix.lower() in TEXT_SUFFIXES or path.name in {"LICENSE", ".gitignore", ".env.example"}:
            yield path


class RepositoryHygieneTests(unittest.TestCase):
    def test_no_legacy_brand_personal_or_service_markers(self):
        offenders = []
        for path in _iter_text_files():
            text = path.read_text(encoding="utf-8", errors="replace").lower()
            for marker in FORBIDDEN_MARKERS:
                if marker.lower() in text:
                    offenders.append(f"{path.relative_to(REPO_ROOT)}: matched a forbidden marker")
        self.assertEqual(offenders, [])

    def test_no_committed_env_or_binary_or_cache_files(self):
        bad = []
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(REPO_ROOT)
            if any(part in {".git", ".venv", "venv", "__pycache__", ".pytest_cache"} for part in relative.parts):
                continue
            if path.name == ".env" or path.suffix.lower() in {".pyc", ".pyo", ".log", ".exe", ".dll"}:
                bad.append(str(relative))
        self.assertEqual(bad, [])

    def test_no_hardcoded_chat_bot_api_tokens(self):
        pattern = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b")
        for path in _iter_text_files():
            if path.parent.name == "tests":
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            self.assertIsNone(pattern.search(text), f"chat-bot-style token in {path.relative_to(REPO_ROOT)}")

    def test_no_hardcoded_upstream_urls_outside_placeholders_and_tests(self):
        allowed_hosts = ("example.com", "example.invalid", "demo.invalid", "localhost", "127.0.0.1")
        url_pattern = re.compile(r"https?://([A-Za-z0-9.-]+)")
        offenders = []
        for path in _iter_text_files():
            if path.parent.name == "tests":
                continue
            for host in url_pattern.findall(path.read_text(encoding="utf-8", errors="replace")):
                if not any(host == allowed or host.endswith("." + allowed) for allowed in allowed_hosts):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}: unexpected host")
        self.assertEqual(offenders, [])

    def test_package_declares_no_runtime_dependency_on_legacy_stack(self):
        text = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        excluded = [item[::-1] for item in ("ognomyp", "eparcsfc", "ypartS", "muineles", "etonimdagnam")]
        for name in excluded:
            self.assertNotIn(name.lower(), text)
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                self.assertRegex(line, r"^[a-z0-9_.-]+==[0-9][0-9A-Za-z_.-]*$")

    def test_example_env_contains_only_placeholders(self):
        example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
        for line in example.splitlines():
            if line.startswith("SPORTS_API_TOKEN="):
                self.assertEqual(line, "SPORTS_API_TOKEN=")
            if line.startswith("SPORTS_API_BASE_URL="):
                self.assertEqual(line, "SPORTS_API_BASE_URL=https://api.example.com/v1")


if __name__ == "__main__":
    unittest.main()
