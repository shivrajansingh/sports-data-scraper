#!/usr/bin/env python3
"""Convenience launcher for Sports Data Scraper.

Equivalent to `python -m sports_data_scraper ...` once requirements are installed.
"""

from sports_data_scraper.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
