# Sports Data Scraper

**Sports Data Scraper** is a small, configurable command-line tool that collects scheduled sports events, tournaments and optional match details (statistics, lineups, head-to-head) from a JSON API **you are authorized to use**, then exports them to JSON and CSV.

It ships with a bundled, entirely fictional demo dataset, so you can try the complete pipeline offline without contacting any third-party service. The upstream API is never hardcoded: nothing leaves your machine until you point the tool at an endpoint you control or are permitted to use.

> **Responsible use:** This project does not grant access to any data source. Before a live run, read [Responsible use](#responsible-use) and make sure your use of the upstream API is permitted.

---

## Contents

- [Why this tool](#why-this-tool)
- [Features](#features)
- [Project structure](#project-structure)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick start: offline demo](#quick-start-offline-demo)
- [Configuration](#configuration)
- [Live runs](#live-runs)
- [Upstream API contract](#upstream-api-contract)
- [Output format](#output-format)
- [CLI reference](#cli-reference)
- [Tests and linting](#tests-and-linting)
- [Responsible use](#responsible-use)
- [Deployment notes](#deployment-notes)
- [Limitations](#limitations)
- [License and attribution](#license-and-attribution)

---

## Why this tool

Following a season or a tournament usually means checking the same schedule pages day after day and copying numbers into spreadsheets. Sports Data Scraper automates that loop for any upstream that follows a small, documented JSON contract:

1. discover the sports the upstream offers;
2. list scheduled events for each sport and calendar day;
3. fetch each event and its tournament, plus optional detail records;
4. store everything locally with upsert semantics and export JSON/CSV.

Typical uses are archiving your own league's fixture data, building a dataset from an API you already pay for, or teaching yourself how a polite, bounded scraper is put together.

## Features

- **Offline by default** – `--demo` runs the real collection code against bundled fictional fixtures; no socket is opened (a test enforces this).
- **Configurable upstream** – base URL, bearer token, User-Agent and rate limits come from environment variables or `.env`; optional command-line overrides exist for quick experiments.
- **Polite by design** – exponential backoff with jitter-free `Retry-After` support, a cap on retries, a pagination cap, a cap on events per run, a cap on dates per run, and request timeouts. Redirects are not followed.
- **Bounded failure handling** – a failing event list or detail record is logged and skipped; the run finishes with a summary instead of retrying forever.
- **Clean data layout** – events, tournaments and event details are stored as JSON Lines keyed by ID, so repeated runs update instead of duplicating.
- **JSON and CSV export** – one `export.json` bundle, one flat `events.csv` table and a `run-summary.json` with counts and request statistics.
- **Safe exports** – CSV cells that begin with spreadsheet formula characters are neutralised.
- **Secret hygiene** – tokens are sent only in the `Authorization` header, never in URLs, logs, error messages or exports; configuration printing redacts them.
- **Modern Python** – Python 3.10+, only `requests` and `python-dotenv` at runtime, fully type-hinted, no legacy database or browser-bypass dependencies.

## Project structure

```text
sports-data-scraper/
├── main.py                        # convenience launcher (same as `python -m sports_data_scraper`)
├── pyproject.toml                 # packaging, console script, pytest and ruff settings
├── requirements.txt               # pinned runtime dependencies
├── requirements-dev.txt           # pinned test tooling
├── .env.example                   # documented environment variables (placeholders only)
├── .gitignore
├── LICENSE
├── MANIFEST.in
├── README.md
├── sports_data_scraper/
│   ├── __init__.py                # version
│   ├── __main__.py                # `python -m sports_data_scraper`
│   ├── cli.py                     # argparse CLI: demo, run, check
│   ├── config.py                  # Settings dataclass, env parsing, validation
│   ├── client.py                  # JSON API client: auth header, retries, pagination
│   ├── transport.py               # RequestsTransport (network) + FixtureTransport (offline)
│   ├── pipeline.py                # collection workflow shared by demo and live runs
│   ├── storage.py                 # JSONL document store with upsert + atomic rewrite
│   ├── export.py                  # JSON bundle and CSV writers
│   └── fixtures/
│       ├── __init__.py            # fixture loader, validator and route builder
│       └── demo_data.json         # 7 fictional events across 3 sports
└── tests/
    ├── _helpers.py                # scripted transports and settings builders
    ├── test_config.py
    ├── test_fixtures.py
    ├── test_client.py
    ├── test_storage_export.py
    ├── test_pipeline.py
    ├── test_cli.py
    └── test_security.py           # repository hygiene checks
```

## Requirements

- Python **3.10 or newer** (tested on Python 3.12)
- `pip`
- No database, browser or external service is required

## Installation

```powershell
# from the repository root
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Windows PowerShell
# source .venv/bin/activate           # macOS / Linux

python -m pip install -r requirements.txt
python -m pip install -e .            # optional: installs the `sports-data-scraper` command
```

For development and tests:

```powershell
python -m pip install -r requirements-dev.txt
```

Without installing the package you can run everything with `python main.py ...` or `python -m sports_data_scraper ...` from the repository root. After `pip install -e .` the `sports-data-scraper` command is available on your `PATH`.

## Quick start: offline demo

```powershell
python main.py --demo
# or, after `pip install -e .`
sports-data-scraper --demo
```

The demo uses the bundled fictional fixtures and opens no network connection. Without `--output`, files are written to a fresh directory under your system temporary folder.

Example run:

```text
INFO: Running offline demo against bundled fictional fixtures
WARNING: Detail evt-2001/statistics unavailable: GET /events/evt-2001/statistics failed with HTTP 503
Demo complete: 7 events, 4 tournaments, 8 detail records
Requests served from bundled fixtures: 38 (retries: 2)
Unavailable details after retries: evt-2001/statistics
Output: /tmp/sports-data-scraper/demo-20250101T120000Z
  - export.json
  - events.csv
  - run-summary.json
```

The simulated `503` shows how a permanently failing detail endpoint is retried, then reported and skipped without aborting the run.

Pick a directory, filter, or change the cap:

```powershell
python main.py demo --output .\out\demo --sports tennis --date 2025-03-08 --details h2h --format json
python main.py demo --output .\out\small --max-events 2 --format csv
```

### Example `events.csv`

```csv
id,sport,date,start_time,status,round,tournament_id,tournament_name,home_team,away_team,score_home,score_away,venue,city
evt-1001,football,2025-03-08,2025-03-08T15:00:00Z,finished,Matchday 12,trn-101,National Community Cup,Meadowbrook FC,Stonebridge United,2,1,Meadowbrook Park,Fairview
evt-2001,basketball,2025-03-08,2025-03-08T19:00:00Z,finished,,trn-201,Continental Basketball League,Harbor City Hawks,Prairie View Bears,98,104,Harbor Arena,Port Ellery
evt-3001,tennis,2025-03-08,2025-03-08T13:00:00Z,finished,Quarter-final,trn-301,Spring Open,Casey Rivera,Taylor Brooks,2,1,Spring Open Center Court,Fairview
```

All teams, players, venues, tournaments and results in the fixtures are invented and are not associated with any real league, club or person.

## Configuration

Settings are read from environment variables, and from a `.env` file in the current directory if `python-dotenv` is installed. `.env` is git-ignored. Copy `.env.example` to `.env` and fill it in.

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `SPORTS_API_BASE_URL` | for `run` / `check` | _(unset)_ | Base URL of the upstream JSON API. Must be `https://`; plain `http://` is accepted only for `localhost`, `127.0.0.1` or `::1`. Credentials, query strings and fragments are rejected. |
| `SPORTS_API_TOKEN` | no | _(unset)_ | Optional bearer token sent as `Authorization: Bearer <token>`. Leave empty for public or unauthenticated upstreams. |
| `SPORTS_USER_AGENT` | no | `SportsDataScraper/2.0.0 (responsible-use CLI; contact: alex@example.com)` | User-Agent header. Replace the example contact with a real address when you deploy this for yourself. |
| `SPORTS_REQUEST_TIMEOUT` | no | `15` | Per-request timeout in seconds (0.1–120). |
| `SPORTS_REQUEST_DELAY` | no | `1.0` | Base backoff in seconds for retries (0–60). |
| `SPORTS_MAX_RETRIES` | no | `3` | Retries for transient failures: network errors, HTTP 429, 502, 503, 504 (0–10). |
| `SPORTS_MAX_PAGES` | no | `50` | Maximum pagination pages followed per event list (1–1000). |
| `SPORTS_MAX_EVENTS` | no | `500` | Maximum events collected per run (1–100000). |
| `SPORTS_MAX_DAYS` | no | `31` | Maximum number of distinct dates per run (1–366). |

Example `.env` (placeholder values only):

```dotenv
SPORTS_API_BASE_URL=https://api.example.com/v1
SPORTS_API_TOKEN=
SPORTS_USER_AGENT=SportsDataScraper/2.0.0 (responsible-use CLI; contact: alex@example.com)
```

Notes:

- `run` and `check` refuse to start when `SPORTS_API_BASE_URL` is unset. `--base-url` and `--api-token` override the environment for a single command, but prefer the environment so secrets do not end up in shell history.
- Invalid values fail fast with a clear message and exit code `2`.
- The demo needs no configuration at all.

## Live runs

Only use this mode with an upstream you own or are explicitly authorized to access.

```powershell
# 1. Validate configuration and list the sports the upstream exposes (one request)
python main.py check

# 2. Collect one day for every sport the upstream lists
python main.py run --date 2025-03-08 --output .\out\day1

# 3. Collect a date range for selected sports with all detail kinds
python main.py run --sports football --sports tennis `
  --start-date 2025-03-08 --end-date 2025-03-09 `
  --details statistics,lineups,h2h --format both --output .\out\range

# 4. Same, using flags instead of environment variables
python main.py run --base-url https://api.example.com/v1 --date 2025-03-08 --output .\out\day1
```

Behaviour:

- If no `--date` / `--start-date` / `--end-date` is given, `run` uses **today's date in UTC**.
- `--details` is optional for `run`; without it only events and tournaments are collected. The `demo` command defaults to all detail kinds.
- `--format` accepts `json`, `csv` or `both` (default).
- Without `--output`, live runs write to `.\out\run-<UTC timestamp>\`.
- Exit codes: `0` success, `1` runtime/upstream failure, `2` configuration or usage error, `130` interrupted.

## Upstream API contract

Sports Data Scraper talks to a small, conventional JSON API. Point `SPORTS_API_BASE_URL` at any service that implements the following endpoints (all responses are JSON objects):

| Request | Expected response | Used for |
| --- | --- | --- |
| `GET /sports` | `{"sports": [{"id": "football", "name": "Football"}, ...]}` | Choosing which sports to collect (`check`, `run`). |
| `GET /sports/{sport}/events?date=YYYY-MM-DD[&cursor=...]` | `{"events": [{"id": "evt-1001", ...}, ...], "next": "<opaque cursor>" \| null}` | Listing scheduled events for one calendar day. Follow `next` until it is `null`. |
| `GET /events/{event_id}` | `{"event": {"id": "evt-1001", "tournament": {...}, ...}}` | Event details and its tournament. |
| `GET /events/{event_id}/{kind}` | any JSON object, where `kind` is `statistics`, `lineups` or `h2h` | Optional event detail records. `404` means "not available" and is ignored silently. |

Conventions the client relies on:

- `sport` and `event_id` values are URL-encoded when placed in a path. Event IDs must be 1–64 characters of `A-Z a-z 0-9 - _`; other IDs are skipped and counted.
- `event.id` is the stable key. A `date` or `sport` missing from the event payload is filled in from the event list that referenced it.
- `tournament.id` is the stable key for tournaments; the tournament is stored only when the event payload contains one with an `id`.
- Optional `Authorization: Bearer <token>`, `User-Agent` and `Accept: application/json` headers are sent as configured.
- Responses larger than 8 MiB are rejected; redirects are not followed; non-JSON bodies are reported without echoing their contents.

An interactive demo implementation of this contract lives in `FixtureTransport` (`sports_data_scraper/transport.py` and `sports_data_scraper/fixtures/__init__.py`), which is also a useful reference when building a test double.

## Output format

Every run writes to its output directory:

| File | When | Contents |
| --- | --- | --- |
| `export.json` | `--format json` or `both` | `metadata` (generator, UTC timestamp, mode, upstream origin or fixture note, dates, sports, detail kinds, counts) plus sorted `events`, `tournaments` and `event_details` arrays. |
| `events.csv` | `--format csv` or `both` | One row per event with columns `id, sport, date, start_time, status, round, tournament_id, tournament_name, home_team, away_team, score_home, score_away, venue, city`. String cells starting with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with `'` to block spreadsheet formula injection. |
| `run-summary.json` | always | Counts, request/retry/cache statistics, skipped events, unavailable details, `max_events_reached` and the list of written files. |

Alongside the exports, the store keeps `events.jsonl`, `tournaments.jsonl` and `event_details.jsonl`. Each line is one JSON document; events and tournaments are keyed by `id`, details by `event_id` + `kind`. Files are rewritten atomically at the end of a run. Documents are never merged with secrets, and `Authorization` headers are never exported.

## CLI reference

```text
Sports Data Scraper [-h] [--version] COMMAND ...

Commands:
  demo    Run against bundled fictional fixtures (no network).
  run     Collect from the configured upstream API.
  check   Validate configuration and list sports exposed by the upstream (one request).
```

Common options for `demo` and `run`:

| Option | Description |
| --- | --- |
| `-o`, `--output DIR` | Directory for exported files. |
| `--format {json,csv,both}` | Export format (default `both`). |
| `--sports ID` | Only collect this sport (repeatable). |
| `--date YYYY-MM-DD` | Calendar day to collect (repeatable, comma-separated values accepted). |
| `--details KINDS` | Comma-separated detail kinds: `statistics`, `lineups`, `h2h` (repeatable). |
| `--delay`, `--max-retries`, `--timeout`, `--max-pages`, `--max-events`, `--max-days` | Per-run overrides for the corresponding settings above. |
| `--quiet` | Only print warnings and the final summary. |

`run` additionally accepts `--start-date`/`--end-date` (inclusive range; both must be given together), `--base-url` and `--api-token`. `check` accepts `--base-url`, `--api-token`, `--json` and `--quiet`. Run `python main.py COMMAND --help` for the authoritative list.

## Tests and linting

The test-suite makes **no live network calls**: HTTP is exercised through scripted transports and the bundled fixtures, and one test asserts that the demo fails if a socket or `requests` send is attempted.

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest            # 75 tests
python -m ruff check .      # optional linter, configuration lives in pyproject.toml
```

`tests/test_security.py` guards the repository itself: it fails if legacy brand or personal markers, chat-bot API token patterns, committed `.env`/binary/cache files, unexpected third-party URLs or unpinned requirements appear. To keep the file free of the strings it looks for, the markers are assembled at runtime from reversed fragments.

## Responsible use

This software is a neutral collection client. It does not include, host, or provide access to any data source, and the maintainers do not endorse scraping any particular service.

- **Terms of service and contracts first.** Use an official API where one exists. Many sites prohibit automated collection or restrict it in their terms; an unofficial or private endpoint being reachable is not permission to use it. If you are unsure whether your use is allowed, ask the operator or do not run it.
- **Authorization.** Only configure an upstream you own, operate, or have written permission to access. Do not use this tool to bypass authentication, paywalls, rate limits, CAPTCHAs or other access controls, and do not remove or alter those protections.
- **Robots and policies.** Honour `robots.txt`, API usage policies and any stated crawl delays or window restrictions.
- **Be gentle.** Keep `SPORTS_MAX_RETRIES` low, leave `SPORTS_REQUEST_DELAY` at a sensible value, use narrow date ranges and small `--max-events` / `--max-pages` limits. The built-in caps and backoff exist to prevent runaway loops; do not raise them to hammer a service.
- **Personal data.** Do not use this project to collect personal information about individuals. Match statistics, lineups and names can be personal data in some jurisdictions; if you store them, follow applicable law (for example GDPR or CCPA) and delete data you no longer need.
- **No redistribution without rights.** Sports data, logos, names and statistics may be protected by copyright, database rights or contractual terms. Having scraped something does not give you the right to republish or resell it.
- **Demo data is fictional.** Bundled fixtures exist so the tool can be evaluated safely; they are not real results.

The software is provided "as is", without warranty of any kind. You are responsible for how you configure and run it.

## Deployment notes

This is a **local CLI tool**, not a web service. It is designed to run on your machine or inside a scheduled job you control, so it is not meant to be deployed to a frontend/serverless hosting platform. There is no `vercel.json`, no build step, and nothing to host. If you need scheduled collection, run `python main.py run ...` from Windows Task Scheduler, `cron`, or a CI job in an environment you control, with credentials supplied through environment variables or a secret store. The repository is intended to be published on GitHub only.

## Limitations

- The upstream contract is generic; real APIs will usually need a thin adapter that implements the four endpoints above (for example a small proxy or a custom `HttpTransport`).
- CSV export contains the events table only. Tournaments and nested details (statistics, lineups, head-to-head) are available in `export.json`, `event_details.jsonl` and `tournaments.jsonl`.
- Detail kinds are limited to `statistics`, `lineups` and `h2h`.
- Retries use exponential backoff based on `SPORTS_REQUEST_DELAY`; request pacing between successful calls is not implemented beyond one request per needed resource (responses are cached per run, so the same URL is never fetched twice in a run).
- The store is file-based (JSON Lines); it is not a database and is not designed for concurrent writers.
- `Retry-After` is honoured only when it is a number of seconds; HTTP-date values fall back to exponential backoff.
- Python 3.10+ is required; older interpreters are not supported.

## License and attribution

Released under the [MIT License](LICENSE). You may use, modify and redistribute the code commercially or privately, provided the copyright notice and permission notice are retained.

The LICENSE file was added during the 2.0 refactor; no license file was present in the repository this code base was derived from. If you are the original author and intended a different license, update `LICENSE` and this section before publishing. Third-party runtime dependencies (`requests`, `python-dotenv`) remain under their own licenses (Apache-2.0 and BSD-3-Clause respectively); test tooling (`pytest`, `ruff`) is used under its own license and is not redistributed with the package.
