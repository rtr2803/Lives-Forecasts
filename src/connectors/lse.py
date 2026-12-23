"""London Strategic Edge (LSE Data 3.0): economic calendar, prices, yields, positioning and volatility.

Schema: https://londonstrategicedge.com/docs/ (read 22 Dec 2026). The key goes in the X-API-Key header.
The free plan allows 60 calls a minute and one download at a time, so calls run one after another; a
full pass makes about 30.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
from dataclasses import dataclass

from .. import config
from ..models import Bundle, Health, Quote, Reading, Series, SpeakerItem
from ..normalize import EventMatcher, parse_number
from ..roles import open_day
from ..timeutil import UTC, parse_utc
from ..transport import AuthError, FetchError, LiveTransport, Response, SchemaError
from .base import Context

NAME, DOCS = "London Strategic Edge", "https://londonstrategicedge.com/docs/"
PAGES = {"forex": "forex/", "commodities": "commodities/", "indices": "indices/", "futures": "futures/"}
# ICE US Dollar Index formula. LSE carries no DXY symbol, so it is computed and always labelled as computed.
DXY_BASE = 50.14348112
DXY_POWERS = {"EURUSD": -0.576, "USDJPY": 0.136, "GBPUSD": -0.119, "USDCAD": 0.091, "USDSEK": 0.042, "USDCHF": 0.036}
DXY_SOURCE = "LSE:DXY calc"


@dataclass(frozen=True)
class Bar:
    day: dt.date
    high: float
    low: float
    close: float


class Unreachable(Exception):
    """The host or the key is unusable, so further calls are pointless."""


def dxy(rates: dict[str, float]) -> float | None:
    if any(rates.get(k, 0) <= 0 for k in DXY_POWERS):
        return None
    return DXY_BASE * math.prod(rates[k] ** p for k, p in DXY_POWERS.items())


def read_csv(text: str, needed: tuple[str, ...], what: str) -> list[dict]:
    rows = csv.DictReader(io.StringIO(text))
    missing = [c for c in needed if c not in (rows.fieldnames or [])]
    if missing:
        raise SchemaError(f"LSE {what}: column(s) missing: {', '.join(missing)}")
    return [{k: None if v in ("", "\\N") else v for k, v in row.items() if k} for row in rows]


def read_bars(text: str, what: str) -> list[Bar]:
    bars = {}
    for row in read_csv(text, ("time", "high", "low", "close"), what):
        try:
            day = dt.date.fromisoformat((row.get("date") or row["time"])[:10])
            bar = Bar(day, float(row["high"]), float(row["low"]), float(row["close"]))
        except (TypeError, ValueError) as exc:
            raise SchemaError(f"LSE {what}: bad row") from exc
        if day.weekday() < 5 and bar.close > 0:
            bars[day] = bar
    if not bars:
        raise SchemaError(f"LSE {what}: no rows")
    return [bars[d] for d in sorted(bars)]


def levels(bars: list[Bar], today: dt.date) -> dict[str, float]:
    """Reference levels. Only finished sessions count, so an open day cannot be its own high."""
    done = [b for b in bars if b.day < today]
    if len(done) < 20:
        return {}
    closes, out = [b.close for b in done], {}
    out["Prior day high"], out["Prior day low"] = done[-1].high, done[-1].low
    out["20-day high"], out["20-day low"] = max(b.high for b in done[-20:]), min(b.low for b in done[-20:])
    for n in (50, 200):
        if len(done) >= n:
            out[f"{n}-day average"] = sum(closes[-n:]) / n
    if len(done) >= 245:
        out["52-week high"], out["52-week low"] = max(b.high for b in done[-252:]), min(b.low for b in done[-252:])
    return out


def close_levels(points: list[tuple[dt.date, float]], today: dt.date) -> dict[str, float]:
    """For the computed DXY: its true intraday range is unknown, so only closes are used."""
    done = [v for d, v in points if d < today]
    if len(done) < 20:
        return {}
    out = {"Prior close": done[-1], "20-day high close": max(done[-20:]), "20-day low close": min(done[-20:])}
    for n in (50, 200):
        if len(done) >= n:
            out[f"{n}-day average"] = sum(done[-n:]) / n
    return out


def _cache_ttl(path: str, params: dict) -> int:
    """Cache duration in seconds per LSE endpoint so refreshes do not burn the free-tier quota."""
    if path == "/reference/export":
        ds = params.get("dataset")
        if ds == "cot":
            return 43200       # weekly CFTC report
        if ds in ("bond_yields", "fx_derivatives"):
            return 14400       # daily series
        if ds == "economic_calendar":
            return 900         # 15 minutes
    if path == "/export":
        return 14400           # daily 1d candles
    return 300                 # 5 minutes for 1m preview quotes (WebSocket streams live ticks)


def _cache_file(path: str, params: dict) -> config.Path:
    key = json.dumps([path, sorted((k, str(v)) for k, v in params.items())], sort_keys=True)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return config.HOME / "cache" / "lse" / f"{digest}.json"


class Client:
    def __init__(self, ctx: Context, key: str):
        self.ctx, self.base = ctx, ctx.section("lse")["base_url"]
        self.headers = {"X-API-Key": key}
        self.ok, self.cached, self.fails, self.streak, self.at = 0, 0, [], 0, None
        self.use_cache = isinstance(ctx.transport, LiveTransport)

    def _read_cache(self, path: str, params: dict) -> Response | None:
        if not self.use_cache:
            return None
        file = _cache_file(path, params)
        if not file.exists():
            return None
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            at = parse_utc(data["retrieved_at"])
            if (dt.datetime.now(UTC) - at).total_seconds() >= _cache_ttl(path, params):
                return None
            return Response(data["text"], data["url"], at)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _write_cache(self, path: str, params: dict, response: Response) -> None:
        if not self.use_cache:
            return
        file = _cache_file(path, params)
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps({"url": response.url, "retrieved_at": response.retrieved_at.isoformat(), "text": response.text}),
                            encoding="utf-8")
        except OSError:
            pass

    def get(self, what: str, path: str, **params):
        """Response, or None after recording why not."""
        if hit := self._read_cache(path, params):
            self.ok, self.cached, self.streak, self.at = self.ok + 1, self.cached + 1, 0, hit.retrieved_at
            return hit
        try:
            response = self.ctx.transport.get(self.base + path, params, self.headers)
        except FetchError as exc:
            self.fail(what, exc)
            if isinstance(exc, AuthError) and "401" in str(exc):
                raise Unreachable(f"key refused ({exc})") from exc
            self.streak += "network error" in str(exc)
            if self.streak >= 2 and not self.ok:
                raise Unreachable("host unreachable") from exc
            return None
        self._write_cache(path, params, response)
        self.ok, self.streak, self.at = self.ok + 1, 0, response.retrieved_at
        return response

    def fail(self, what: str, exc: Exception):
        self.fails.append(f"{what}: {exc}")


def _calendar(ctx: Context, api: Client, out: Bundle) -> str:
    what = "calendar"
    got = api.get(what, "/reference/export", **{"dataset": "economic_calendar", "from": ctx.start.isoformat(),
                                               "to": ctx.end.isoformat(), "format": "csv"})
    if got is None:
        return "calendar unavailable"
    url, bad, seen = DOCS + "economic-calendar/", 0, 0
    for row in read_csv(got.text, ("datetime", "region_code", "event", "actual", "previous", "consensus"), what):
        ccy = EventMatcher.CCY.get((row["region_code"] or "").upper())
        if not ccy or not row["event"] or not row["datetime"]:
            continue                                 # another region, or no confirmed time
        seen += 1
        try:
            when = parse_utc(row["datetime"])
        except ValueError:
            bad += 1
            continue
        # The vendor's own `forecast` column is a model estimate, so only `consensus` is used.
        record = ctx.record(row["event"], ccy, when, NAME, "vendor", url, got.retrieved_at,
                            actual=row["actual"], forecast=row["consensus"], previous=row["previous"])
        if record:
            out.records.append(record)
        elif re.search(r"\b(speaks?|speech|testimony|testifies|press conference)\b", row["event"], re.I):
            out.speakers.append(SpeakerItem(when, "Fed" if ccy == "USD" else "ECB", row["event"], "Scheduled", "Unknown", NAME, got.retrieved_at, url))
    if bad:
        out.schema_issues.append(f"LSE calendar: {bad} row(s) had an unreadable time and were dropped")
    if seen and not out.records:
        out.schema_issues.append(f"LSE calendar: {seen} US and euro area rows, none matched the event list")
    return f"calendar {len(out.records)} tracked of {seen} US and euro rows"


def _candles(ctx: Context, api: Client, out: Bundle) -> dict[str, list[Bar]]:
    cfg, bars = ctx.section("lse"), {}
    since = (ctx.as_of.date() - dt.timedelta(days=cfg["history_days"])).isoformat()
    for key, (market, symbol) in cfg["candles"].items():
        got = api.get(symbol, "/export", market=market, symbol=symbol, timeframe="1d", **{"from": since, "to": ctx.as_of.date().isoformat(), "format": "csv"})
        if got is None:
            continue
        try:
            rows = read_bars(got.text, symbol)
        except SchemaError as exc:
            out.schema_issues.append(str(exc))
            continue
        bars[key] = rows
        out.series[f"LSE_{key}"] = Series(f"LSE_{key}", [(b.day, b.close) for b in rows], f"LSE:{symbol}", DOCS + PAGES[market], got.retrieved_at,
                                          rows[-1].day >= open_day(market, ctx.as_of))
    legs = [{b.day: b.close for b in bars[k]} for k in DXY_POWERS if k in bars]
    if len(legs) == len(DXY_POWERS):
        shared = sorted(set.intersection(*(set(leg) for leg in legs)))
        points = [(day, dxy({k: leg[day] for k, leg in zip(DXY_POWERS, legs)})) for day in shared]
        if points:
            out.series["LSE_DXY"] = Series("LSE_DXY", points, DXY_SOURCE, DOCS + "forex/", out.series["LSE_EURUSD"].retrieved_at,
                                           points[-1][0] >= open_day("forex", ctx.as_of))
    return bars


def _last(ctx: Context, api: Client, key: str, out: Bundle) -> tuple[float, dt.datetime, dt.datetime] | None:
    """Close of the newest one-minute candle: (price, its time, retrieval time)."""
    market, symbol = ctx.section("lse")["candles"][key]
    got = api.get(f"{symbol} quote", "/preview", market=market, symbol=symbol, timeframe="1m")
    if got is None:
        return None
    try:
        payload = got.json()
        row = max(payload["rows"], key=lambda r: r["time"])
        price, when = parse_number(row["close"]), parse_utc(row["time"])
    except (SchemaError, KeyError, TypeError, ValueError):
        out.schema_issues.append(f"LSE {symbol} quote: unexpected shape")
        return None
    if price is None or ctx.as_of - when > dt.timedelta(hours=ctx.section("lse")["max_quote_age_hours"]):
        api.fails.append(f"{symbol} quote: last price is from {when:%d %b %H:%M}Z, too old to show")
        return None
    return price, when, got.retrieved_at


def _quotes(ctx: Context, api: Client, bars: dict[str, list[Bar]], out: Bundle):
    last = {}
    for key in (*DXY_POWERS, "XAU", "NDX"):
        if key in bars and (got := _last(ctx, api, key, out)):
            last[key] = got
    for key in ("EURUSD", "XAU", "NDX"):
        if key in last:
            price, when, at = last[key]
            market, symbol = ctx.section("lse")["candles"][key]
            out.quotes[key] = Quote(key, symbol, price, f"LSE:{symbol}", at, when, levels(bars[key], open_day(market, ctx.as_of)))
    legs = {k: last[k] for k in DXY_POWERS if k in last}
    if len(legs) == len(DXY_POWERS):
        times = [when for _, when, _ in legs.values()]
        if max(times) - min(times) <= dt.timedelta(minutes=15):         # legs quoted at different times would mix prices
            points = out.series["LSE_DXY"].points if "LSE_DXY" in out.series else []
            out.quotes["DXY"] = Quote("DXY", "computed", dxy({k: v[0] for k, v in legs.items()}), DXY_SOURCE, max(at for _, _, at in legs.values()),
                                      min(times), close_levels(points, open_day("forex", ctx.as_of)))
        else:
            api.fails.append("DXY quote: the six FX prices are more than 15 minutes apart")


def _yields(ctx: Context, api: Client, out: Bundle):
    url, since = DOCS + "bond-yields/", (ctx.as_of.date() - dt.timedelta(days=150)).isoformat()
    for symbol in ctx.section("lse")["yields"]:
        got = api.get(symbol, "/reference/export", dataset="bond_yields", symbol=symbol, **{"from": since, "to": ctx.as_of.date().isoformat(), "format": "csv"})
        if got is None:
            continue
        try:
            rows = read_csv(got.text, ("date", "close"), symbol)
            points = sorted((dt.date.fromisoformat(r["date"][:10]), float(r["close"])) for r in rows if r["close"] is not None and r["date"])
        except SchemaError as exc:
            out.schema_issues.append(str(exc))
            continue
        except ValueError:
            out.schema_issues.append(f"LSE {symbol}: bad row")
            continue
        if points:
            out.series[f"LSE_{symbol}"] = Series(f"LSE_{symbol}", points, f"LSE:{symbol}", url, got.retrieved_at)

    def spread(label: str, a: str, b: str, meaning: str):
        x, y = out.series.get(f"LSE_{a}"), out.series.get(f"LSE_{b}")
        if not x or not y:
            return
        first, second = dict(x.points), dict(y.points)
        days = sorted(first.keys() & second.keys())
        if len(days) < 6:
            return
        gap = [(first[d] - second[d]) * 100 for d in days[-6:]]
        out.readings.append(Reading("Rates", label, f"{gap[-1]:+.0f}bp", f"{gap[-1] - gap[0]:+.0f}bp in 5 days", meaning, f"LSE:{a}-{b}", url, days[-1],
                                    max(x.retrieved_at, y.retrieved_at)))
    spread("US minus Germany, 2Y", "US2Y", "DE2Y", "A wider gap favours USD over EUR")
    spread("US minus Germany, 10Y", "US10Y", "DE10Y", "A wider gap favours USD over EUR")
    spread("US curve, 10Y minus 2Y", "US10Y", "US2Y", "Steeper means growth or term-premium pricing, flatter means tighter policy")


def _volatility(ctx: Context, api: Client, out: Bundle):
    """Annualised implied volatility over sqrt(252) is the one-day move options price, one time in three exceeded."""
    def add(label, vol, before, day, source, url, at, price, fmt):
        daily = vol / math.sqrt(252)
        text = f"Prices about {daily:.1f}% a day" + (f", or {fmt.format(price * daily / 100)}" if price else "")
        change = "" if before is None else f"{vol - before:+.1f} in 5 days"
        out.readings.append(Reading("Implied volatility", label, f"{vol:.1f}", change, text, source, url, day, at))
    for key, label, instrument, fmt in (("VXN", "Nasdaq 100 (VXN)", "NDX", "{:,.0f} points"), ("GVZ", "Gold (GVZ)", "XAU", "${:,.0f}")):
        data = out.series.get(f"LSE_{key}")
        if data and len(data.points) >= 6:
            quote = out.quotes.get(instrument)
            add(label, data.last[1], data.points[-6][1], data.last[0], data.source, data.url, data.retrieved_at, quote and quote.price, fmt)
    symbol = ctx.section("lse")["fx_vol"]
    since = (ctx.as_of.date() - dt.timedelta(days=21)).isoformat()
    got = api.get(symbol, "/reference/export", dataset="fx_derivatives", symbol=symbol, **{"from": since, "to": ctx.as_of.date().isoformat(), "format": "csv"})
    if got is None:
        return
    days: dict[str, dict[str, float]] = {}
    for row in read_csv(got.text, ("date", "field", "value"), symbol):
        if (value := parse_number(row["value"])) is not None:
            days.setdefault(row["date"][:10], {})[row["field"]] = value
    mids = [(dt.date.fromisoformat(d), (f["bid"] + f["ask"]) / 2) for d, f in sorted(days.items()) if "bid" in f and "ask" in f]
    if not mids:
        out.schema_issues += [f"LSE {symbol}: no day has both bid and ask"] if days else []
        return
    quote = out.quotes.get("EURUSD")
    day, vol = mids[-1]
    add("EUR/USD 1-month at the money", vol, mids[-6][1] if len(mids) >= 6 else None, day, f"LSE:{symbol}", DOCS + "fx-derivatives/", got.retrieved_at,
        quote and quote.price * 1e4, "{:.0f} pips")


def _positioning(ctx: Context, api: Client, out: Bundle):
    since = (ctx.as_of.date() - dt.timedelta(days=35)).isoformat()
    got = api.get("COT", "/reference/export", dataset="cot", **{"from": since, "to": ctx.as_of.date().isoformat(), "format": "csv"})
    if got is None:
        return
    rows = read_csv(got.text, ("symbol", "date", "name", "open_interest", "noncomm_long", "noncomm_short", "change_noncomm_long", "change_noncomm_short"), "COT")
    names = {"DXY": "US dollar index", "EURUSD": "Euro FX", "NDX": "Nasdaq 100", "XAU": "Gold"}
    for key, (code, pattern) in ctx.section("lse")["cot"].items():
        mine = [r for r in rows if r["symbol"] == code] or \
               [r for r in rows if re.search(pattern, r["name"] or "", re.I) and "micro" not in (r["name"] or "").lower()]
        if not mine:
            api.fails.append(f"COT {code}: contract not in the report")
            continue
        row = max(mine, key=lambda r: r["date"])
        try:
            net, total = int(row["noncomm_long"]) - int(row["noncomm_short"]), int(row["open_interest"])
            change = int(row["change_noncomm_long"]) - int(row["change_noncomm_short"])
            day = dt.date.fromisoformat(row["date"][:10])
        except (TypeError, ValueError):
            out.schema_issues.append(f"LSE COT {code}: bad row")
            continue
        share = f"{100 * net / total:+.0f}% of open interest" if total else ""
        out.readings.append(Reading("Futures positioning", f"{names[key]} ({row['symbol']})", f"{net:+,}", f"{change:+,} on the week",
                                    f"Speculators net {'long' if net > 0 else 'short' if net < 0 else 'flat'}, {share}", f"LSE:COT {row['symbol']}",
                                    DOCS + "commitments-of-traders/", day, got.retrieved_at))


def _cross_asset(out: Bundle):
    for key, label, fmt in (("WTI", "WTI crude", "${:.2f}"), ("XAG", "Silver", "${:.2f}"), ("ES", "S&P 500 futures", "{:,.0f}"), ("VIX", "VIX", "{:.1f}")):
        data = out.series.get(f"LSE_{key}")
        if data and len(data.points) >= 21:
            v = [p[1] for p in data.points]
            out.readings.append(Reading("Cross-asset", label, fmt.format(v[-1]), f"{(v[-1] / v[-2] - 1) * 100:+.1f}% on the day",
                                        f"{(v[-1] / v[-21] - 1) * 100:+.1f}% over 20 sessions", data.source, data.url, data.last[0], data.retrieved_at))


def fetch(ctx: Context) -> Bundle:
    out, key = Bundle(), ctx.settings.secret("LSE_API_KEY")
    if not key:
        out.health.append(Health(NAME, "SKIPPED", "LSE_API_KEY not set"))
        return out
    api, notes, bars, stopped = Client(ctx, key), [], {}, ""

    def step(name, work):
        """One bad dataset must not cost the others."""
        try:
            return work()
        except (SchemaError, KeyError, TypeError, ValueError) as exc:
            out.schema_issues.append(str(exc) if isinstance(exc, SchemaError) else f"LSE {name}: unexpected value ({type(exc).__name__})")
            api.fail(name, exc)
            return None
    try:
        notes.append(step("calendar", lambda: _calendar(ctx, api, out)) or "calendar unreadable")
        bars.update(step("candles", lambda: _candles(ctx, api, out)) or {})
        step("quotes", lambda: _quotes(ctx, api, bars, out))
        step("yields", lambda: _yields(ctx, api, out))
        step("volatility", lambda: _volatility(ctx, api, out))
        step("positioning", lambda: _positioning(ctx, api, out))
        _cross_asset(out)
    except Unreachable as exc:
        stopped = str(exc)
    cfg = ctx.section("lse")
    if stopped and not api.ok:
        out.health.append(Health(NAME, "FAILED", stopped[0].upper() + stopped[1:]))
        return out
    notes += [f"daily prices {len(bars)}/{len(cfg['candles'])}", f"quotes {len(out.quotes)}/4", f"context readings {len(out.readings)}"]
    if api.cached:
        notes.append(f"cached {api.cached}")
    if api.fails:
        notes.append(f"{len(api.fails)} request(s) failed, first {ctx.redact(api.fails[0])[:90]}")
    full = not api.fails and not stopped and not out.schema_issues and len(out.quotes) == 4
    out.health.append(Health(NAME, "OK" if full else "PARTIAL" if api.ok else "FAILED", "; ".join(notes),
                             len(out.records) + len(out.series) + len(out.quotes) + len(out.readings), api.at))
    return out
