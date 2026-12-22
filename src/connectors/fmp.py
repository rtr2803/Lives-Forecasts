"""Financial Modeling Prep: economic calendar (UTC, 90-day cap) and market quotes."""
from __future__ import annotations

import datetime as dt

from ..models import Bundle, Health, Quote
from ..normalize import parse_number
from ..timeutil import UTC, parse_utc
from ..transport import FetchError, SchemaError
from .base import Context

LEVELS = {"dayLow": "Day low", "dayHigh": "Day high", "priceAvg50": "50-day average", "priceAvg200": "200-day average",
          "yearLow": "52-week low", "yearHigh": "52-week high"}


def fetch(ctx: Context) -> Bundle:
    out, cfg, key = Bundle(), ctx.section("fmp"), ctx.settings.secret("FMP_API_KEY")
    if not key:
        out.health.append(Health("FMP", "SKIPPED", "FMP_API_KEY not set (no market quote feed)"))
        return out
    notes, ok, at, bad = [], 0, None, 0
    try:
        response = ctx.transport.get(cfg["base_url"] + "/economic-calendar",
                                     {"from": ctx.start.isoformat(), "to": ctx.end.isoformat()}, secrets={"apikey": key})
        rows, at = response.json(), response.retrieved_at
        if not isinstance(rows, list):
            raise SchemaError("FMP calendar: expected a list")
        for row in rows:
            try:
                record = ctx.record(row["event"], row["country"], parse_utc(row["date"]), "FMP", "vendor",
                                    "https://site.financialmodelingprep.com/developer/docs/stable/economics-calendar", at,
                                    actual=row.get("actual"), forecast=row.get("estimate"), previous=row.get("previous"))
            except (KeyError, TypeError, ValueError, AttributeError):
                bad += 1
                continue
            if record:
                out.records.append(record)
        ok += 1
        notes.append(f"calendar {len(out.records)} events")
    except FetchError as exc:
        out.schema_issues += [str(exc)] if isinstance(exc, SchemaError) else []
        notes.append(f"calendar: {exc}")
    for instrument, symbol in cfg["quote_symbols"].items():
        try:
            response = ctx.transport.get(cfg["base_url"] + "/quote", {"symbol": symbol}, secrets={"apikey": key})
            rows = response.json()
            price = parse_number(rows[0].get("price")) if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
            if price is None:
                raise SchemaError(f"FMP quote {symbol}: no price")
            stamp = rows[0].get("timestamp")
            out.quotes[instrument] = Quote(
                instrument, symbol, price, f"FMP:{symbol}", response.retrieved_at,
                dt.datetime.fromtimestamp(stamp, UTC) if isinstance(stamp, (int, float)) else None,
                {label: rows[0][k] for k, label in LEVELS.items() if isinstance(rows[0].get(k), (int, float))})
            at = response.retrieved_at
        except FetchError as exc:
            out.schema_issues += [str(exc)] if isinstance(exc, SchemaError) else []
            notes.append(f"{symbol}: {exc}")
    if bad:
        out.schema_issues.append(f"FMP: {bad} calendar row(s) malformed and dropped")
    notes.append(f"quotes {len(out.quotes)}/{len(cfg['quote_symbols'])}")
    full = ok and len(out.quotes) == len(cfg["quote_symbols"])
    out.health.append(Health("FMP", "OK" if full else "PARTIAL" if ok or out.quotes else "FAILED", "; ".join(notes),
                             len(out.records) + len(out.quotes), at))
    return out
