"""Finnhub economic calendar. The endpoint needs a paid plan; free keys get HTTP 403."""
from __future__ import annotations

from ..models import Bundle, Health
from ..timeutil import parse_utc
from ..transport import AuthError, FetchError, SchemaError
from .base import Context


def fetch(ctx: Context) -> Bundle:
    out, key = Bundle(), ctx.settings.secret("FINNHUB_API_KEY")
    if not key:
        out.health.append(Health("Finnhub", "SKIPPED", "FINNHUB_API_KEY not set"))
        return out
    try:
        response = ctx.transport.get(ctx.section("finnhub")["base_url"] + "/calendar/economic",
                                     {"from": ctx.start.isoformat(), "to": ctx.end.isoformat()},
                                     headers={"X-Finnhub-Token": key})
        payload = response.json()
        rows = payload.get("economicCalendar") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise SchemaError("Finnhub: 'economicCalendar' list missing")
    except FetchError as exc:
        hint = " - economic calendar needs a paid plan" if isinstance(exc, AuthError) else ""
        out.schema_issues += [str(exc)] if isinstance(exc, SchemaError) else []
        out.health.append(Health("Finnhub", "FAILED", f"{exc}{hint}"))
        return out
    bad = 0
    for row in rows:
        try:
            record = ctx.record(row["event"], row["country"], parse_utc(row["time"]), "Finnhub", "vendor",
                                "https://finnhub.io/docs/api/economic-calendar", response.retrieved_at,
                                actual=row.get("actual"), forecast=row.get("estimate"), previous=row.get("prev"))
        except (KeyError, TypeError, ValueError, AttributeError):
            bad += 1
            continue
        if record:
            out.records.append(record)
    if bad:
        out.schema_issues.append(f"Finnhub: {bad} row(s) missing event/country/time were dropped")
    out.health.append(Health("Finnhub", "OK", f"{len(rows)} rows, {len(out.records)} in taxonomy", len(out.records), response.retrieved_at))
    return out
