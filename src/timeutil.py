"""Time zone handling.

Morocco left GMT+1 for permanent GMT on 20 Sep 2026 (tzdata 2026c). Many base images and CI
runners still carry older rules and would print Casablanca an hour late. Python prefers the OS
database, so we point zoneinfo at the pinned `tzdata` package instead.
"""
from __future__ import annotations

import datetime as dt
import zoneinfo

zoneinfo.reset_tzpath(to=[])

UTC = dt.UTC
CASABLANCA = zoneinfo.ZoneInfo("Africa/Casablanca")
NEW_YORK = zoneinfo.ZoneInfo("America/New_York")


def parse_utc(text: str) -> dt.datetime:
    """Parse ISO-8601 into aware UTC. Naive input is taken as UTC."""
    value = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def tzdata_version() -> str:
    try:
        import tzdata
        return tzdata.IANA_VERSION
    except (ImportError, AttributeError):
        return "unknown"


def assert_current_tzdata() -> None:
    probe = dt.datetime(2026, 12, 1, 12, tzinfo=CASABLANCA)
    if probe.utcoffset() != dt.timedelta(0):
        raise RuntimeError("tzdata is older than 2026c: Africa/Casablanca would be an hour late. "
                           "Run: pip install -U tzdata")
