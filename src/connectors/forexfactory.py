"""Forex Factory's public weekly export (keyless). Current week only; it never carries actuals."""
from __future__ import annotations

from ..models import Bundle, Health, SpeakerItem
from ..timeutil import parse_utc
from ..transport import FetchError, SchemaError
from .base import Context

BANKS = {"USD": "Fed", "EUR": "ECB", "JPY": "BOJ", "GBP": "BOE"}


def fetch(ctx: Context) -> Bundle:
    out = Bundle()
    try:
        response = ctx.transport.get(ctx.section("forexfactory")["url"])
        rows = response.json()
        if not isinstance(rows, list):
            raise SchemaError("Forex Factory: expected a list")
    except FetchError as exc:
        out.schema_issues += [str(exc)] if isinstance(exc, SchemaError) else []
        out.health.append(Health("Forex Factory weekly", "FAILED", str(exc)))
        return out
    bad = 0
    for row in rows:
        try:
            title, ccy, when = row["title"], row["country"], parse_utc(row["date"])
        except (KeyError, TypeError, ValueError, AttributeError):
            bad += 1
            continue
        record = ctx.record(title, ccy, when, "Forex Factory", "aggregator", "https://www.forexfactory.com/calendar",
                            response.retrieved_at, forecast=row.get("forecast"), previous=row.get("previous"))
        if record:
            out.records.append(record)
        elif ccy in BANKS and "speak" in title.lower():
            out.speakers.append(SpeakerItem(when, BANKS[ccy], title.replace(" Speaks", ""), "Scheduled speech.", "Unknown",
                                            "Forex Factory", response.retrieved_at, "https://www.forexfactory.com/calendar"))
    if bad:
        out.schema_issues.append(f"Forex Factory: {bad} row(s) malformed and dropped")
    out.health.append(Health("Forex Factory weekly", "OK", f"{len(rows)} rows, {len(out.records)} in taxonomy (this week only)",
                             len(out.records), response.retrieved_at))
    return out
