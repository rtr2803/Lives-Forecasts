"""Yahoo Finance chart API (keyless): daily candles, market quotes, and reference levels."""
from __future__ import annotations

import datetime as dt
from urllib.parse import quote as url_quote

from ..models import Bundle, Health, Quote, Series
from ..roles import open_day
from ..timeutil import UTC
from ..transport import FetchError, SchemaError
from .base import Context
from .lse import Bar, levels

NAME = "Yahoo Finance"
DOCS = "https://finance.yahoo.com/"
QUOTED = ("DXY", "EURUSD", "NDX", "XAU")


def _parse_bars(result: dict, symbol: str) -> list[Bar]:
    timestamps = result.get("timestamp") or []
    quotes = (result.get("indicators") or {}).get("quote") or []
    if not timestamps or not quotes or not isinstance(quotes[0], dict):
        raise SchemaError(f"Yahoo {symbol}: missing chart data")
    q = quotes[0]
    highs, lows, closes = q.get("high") or [], q.get("low") or [], q.get("close") or []
    bars: dict[dt.date, Bar] = {}
    for idx, ts in enumerate(timestamps):
        if ts is None or idx >= len(closes):
            continue
        c = closes[idx]
        h = highs[idx] if idx < len(highs) else None
        lo = lows[idx] if idx < len(lows) else None
        if c is None or h is None or lo is None or c <= 0:
            continue
        day = dt.datetime.fromtimestamp(ts, UTC).date()
        if day.weekday() < 5:
            bars[day] = Bar(day, float(h), float(lo), float(c))
    if not bars:
        raise SchemaError(f"Yahoo {symbol}: no valid daily bars")
    return [bars[d] for d in sorted(bars)]


def fetch(ctx: Context) -> Bundle:
    out, cfg = Bundle(), ctx.section("yahoo")
    base = cfg["base_url"].rstrip("/")
    symbols: dict[str, list[str]] = cfg["symbols"]
    fails, at, got_bars = [], None, 0
    for key, (market, symbol) in symbols.items():
        url = f"{base}/{url_quote(symbol, safe='')}"
        try:
            response = ctx.transport.get(url, {"range": "1y", "interval": "1d"})
            payload = response.json()
            result = ((payload.get("chart") or {}).get("result") or [None])[0]
            if not isinstance(result, dict):
                raise SchemaError(f"Yahoo {symbol}: unexpected chart shape")
            bars = _parse_bars(result, symbol)
        except (FetchError, TypeError, ValueError) as exc:
            if isinstance(exc, SchemaError):
                out.schema_issues.append(str(exc))
            fails.append(f"{symbol}: {exc}")
            continue
        at = response.retrieved_at
        got_bars += 1
        today = open_day(market, ctx.as_of)
        out.series[f"YAHOO_{key}"] = Series(
            f"YAHOO_{key}", [(b.day, b.close) for b in bars], f"Yahoo:{symbol}",
            DOCS + f"quote/{url_quote(symbol, safe='')}", at, bars[-1].day >= today,
        )
        meta = result.get("meta") or {}
        price = meta.get("regularMarketPrice")
        if key in QUOTED and isinstance(price, (int, float)) and price > 0:
            ts = meta.get("regularMarketTime")
            as_of = dt.datetime.fromtimestamp(ts, UTC) if isinstance(ts, (int, float)) else at
            out.quotes[key] = Quote(key, symbol, float(price), f"Yahoo:{symbol}", at, as_of, levels(bars, today))
    notes = [f"series {got_bars}/{len(symbols)}", f"quotes {len(out.quotes)}/{len(QUOTED)}"]
    if fails:
        notes.append(f"{len(fails)} failed, first {ctx.redact(fails[0])[:80]}")
    status = "OK" if not fails else "PARTIAL" if got_bars else "FAILED"
    out.health.append(Health(NAME, status, "; ".join(notes), len(out.series) + len(out.quotes), at))
    return out
