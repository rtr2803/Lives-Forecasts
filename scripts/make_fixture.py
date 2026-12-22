"""Write fixtures/synthetic: invented, deterministic data so the PDF can be built offline.

Run `python -m scripts.make_fixture` after changing it. Nothing here is market data.
"""
from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic"
AS_OF = "2026-05-12T16:00:00Z"            # a date when Casablanca (UTC+1) and UTC differ
AT = "2026-05-12T15:58:00Z"
DAY = dt.date(2026, 5, 12)
URL = "https://example.com/synthetic"

#        start, daily drift, daily noise, beta to a shared USD factor, percent moves?
DAILY = {"DGS2": (3.0, 0, .03, .02, False), "DGS10": (3.5, 0, .03, .02, False), "DFII10": (1.5, 0, .02, .02, False),
         "DTWEXBGS": (100, .01, .1, .25, True), "DEXUSEU": (1.2, -.01, .1, -.3, True), "NASDAQ100": (10000, .05, .9, -.2, True),
         "VIXCLS": (15, 0, 3, .5, True), "NASDAQQGLDI": (1000, .02, .5, -.4, True), "BAMLH0A0HYM2": (3.0, 0, .02, .01, False)}
MONTHLY = {"PAYEMS": (150000, 100, False), "UNRATE": (4.5, 0, False), "CES0500000003": (30, .3, True), "CPIAUCSL": (300, .2, True), "CPILFESL": (300, .2, True),
           "PCEPI": (120, .2, True), "PCEPILFE": (120, .2, True), "PPIFIS": (140, .2, True), "PPIFES": (140, .2, True), "RSAFS": (700000, .3, True),
           "JTSJOL": (7000, 10, False)}

# London Strategic Edge symbols: (query fragment, start, daily noise in percent, beta to the USD factor, decimals)
LSE = {"EUR_USD": ("market=forex&symbol=EUR_USD", 1.2, .25, -.35, 5), "USD_JPY": ("market=forex&symbol=USD_JPY", 120, .3, .35, 3),
       "GBP_USD": ("market=forex&symbol=GBP_USD", 1.4, .25, -.3, 5), "USD_CAD": ("market=forex&symbol=USD_CAD", 1.3, .2, .25, 5),
       "USD_SEK": ("market=forex&symbol=USD_SEK", 9, .3, .4, 5), "USD_CHF": ("market=forex&symbol=USD_CHF", .9, .25, .3, 5),
       "XAU": ("market=commodities&symbol=XAU%2FUSD", 1000, .7, -.5, 2), "XAG": ("market=commodities&symbol=XAG%2FUSD", 10, 1.2, -.6, 3),
       "WTI": ("market=commodities&symbol=WTICO%2FUSD", 50, 1.5, -.1, 2), "NDX": ("market=indices&symbol=NDX", 10000, .9, -.2, 2),
       "VIX": ("market=indices&symbol=VIX", 15, 3, .5, 2), "VXN": ("market=indices&symbol=VXN", 20, 3, .5, 2),
       "GVZ": ("market=indices&symbol=GVZ", 16, 2, .3, 2), "NQ": ("market=futures&symbol=NASDAQ100", 10050, .9, -.2, 2),
       "ES": ("market=futures&symbol=SP500", 3000, .7, -.2, 2)}


def lse(save, rng) -> None:
    """Same shapes as the vendor's documentation, invented numbers."""
    days = [DAY - dt.timedelta(days=n) for n in range(390, -1, -1) if (DAY - dt.timedelta(days=n)).weekday() < 5]
    shared = [rng.gauss(0, 1) for _ in days]
    for name, (query, value, noise, beta, places) in LSE.items():
        rows = ['"time","open","high","low","close","volume","trades","date"']
        for day, usd in zip(days, shared):
            start, value = value, value * (1 + (beta * usd + rng.gauss(0, noise)) / 100)
            high, low = max(start, value) * (1 + abs(rng.gauss(0, noise)) / 200), min(start, value) * (1 - abs(rng.gauss(0, noise)) / 200)
            cells = ",".join(f"{v:.{places}f}" for v in (start, high, low, value))
            rows.append(f'"{day} 00:00:00",{cells},0,100,"{day}"')
        save(f"lse_{name}.csv", "\n".join(rows) + "\n", f"{query}&timeframe=1d")
        if name in ("XAU", "NDX") or "_" in name:
            candles = [{"time": f"2026-05-12 15:{m}:00", "open": value, "high": value, "low": value, "close": round(value, places), "volume": 0, "trades": 5}
                       for m in (56, 57)]
            save(f"lse_{name}_1m.json", json.dumps({"data": "candles", "rows": candles}), f"{query}&timeframe=1m")
    for symbol, value in (("US2Y", 3.0), ("US10Y", 3.5), ("DE2Y", 1.5), ("DE10Y", 2.0)):
        rows = ['"id","symbol","date","open","high","low","close"']
        for i, day in enumerate(days[-40:]):
            value = round(value + rng.gauss(0, .03), 3)
            rows.append(f'{i},"{symbol}","{day}",{value},{value},{value},{value}')
        save(f"lse_{symbol}.csv", "\n".join(rows) + "\n", f"dataset=bond_yields&symbol={symbol}&")
    rows = ['"symbol","bucket","date","field","value"']
    for day in days[-10:]:
        mid = 7 + rng.gauss(0, .2)
        rows += [f'"EURUSD_1M_ATM","implied_vol","{day}","{f}",{v:.3f}' for f, v in (("ask", mid + .1), ("bid", mid - .1))]
    save("lse_fxvol.csv", "\n".join(rows) + "\n", "dataset=fx_derivatives")
    rows = ['"symbol","date","name","open_interest","noncomm_long","noncomm_short","change_noncomm_long","change_noncomm_short"',
            '"DX","2026-05-05","US Dollar Index (DX)",40000,20000,15000,1000,-500', '"6E","2026-05-05","Euro FX (6E)",700000,200000,230000,-4000,3000',
            '"NQ","2026-05-05","Nasdaq 100 (NQ)",250000,70000,60000,2000,1000', '"GC","2026-05-05","Gold (GC)",500000,250000,60000,-8000,1500']
    save("lse_cot.csv", "\n".join(rows) + "\n", "dataset=cot")
    rows = ['"id","date","time","datetime","region_code","event","period_hint","actual","previous","consensus","forecast"']
    for i, (when, region, event, *values) in enumerate((
            ("2026-05-08 12:30:00", "US", "Non Farm Payrolls", "100K", "100K", "125K", "110K"),
            ("2026-05-12 12:30:00", "US", "Core Inflation Rate MoM", "0.2%", "0.2%", "0.3%", "0.3%"),
            ("2026-05-12 12:30:00", "US", "CPI (YoY)", "2.5%", "2.6%", "2.6%", "2.5%"),
            ("2026-05-14 12:30:00", "US", "Retail Sales Control Group MoM", None, "0.2%", "0.3%", "0.4%"),
            ("2026-05-15 14:00:00", "US", "Michigan Consumer Sentiment", None, "70", "71", "70.5"),
            ("2026-05-20 18:00:00", "US", "FOMC Minutes", None, None, None, None),
            ("2026-05-14 17:00:00", "US", "Fed Example Speech", None, None, None, None),
            ("2026-06-02 09:00:00", "EA", "Core Inflation Rate YoY Flash", None, "2.0%", "2.1%", "2.1%"),
            ("2026-05-13 06:00:00", "GB", "GDP MoM", "0.1%", "0.1%", "0.1%", "0.1%"))):
        cells = ",".join("\\N" if v is None else f'"{v}"' for v in values)
        rows.append(f'{i},"{when[:10]}","","{when}","{region}","{event}",\\N,{cells}')
    save("lse_calendar.csv", "\n".join(rows) + "\n", "dataset=economic_calendar")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rng, routes = random.Random(7), []

    def save(name: str, text: str, match: str, **extra):
        (OUT / name).write_text(text, encoding="utf-8")
        routes.append({"match": match, "file": name, "retrieved_at": AT, **extra})

    def series(sid, rows):
        save(f"fred_{sid}.csv", f"observation_date,{sid}\n" + "".join(f"{d},{v}\n" for d, v in rows), f"id={sid}&")

    days = [DAY - dt.timedelta(days=n) for n in range(130, 0, -1) if (DAY - dt.timedelta(days=n)).weekday() < 5]
    shared = [rng.gauss(0, 1) for _ in days]
    for sid, (value, drift, noise, beta, pct) in DAILY.items():
        rows = []
        for day, usd in zip(days, shared):
            move = drift + beta * usd + rng.gauss(0, noise)
            value = value * (1 + move / 100) if pct else value + move
            rows.append((day, round(value, 4)))
        series(sid, rows)
    for sid, level in (("DFEDTARU", 3.0), ("ECBDFR", 2.0)):
        series(sid, [(d, level) for d in days])
    months = [dt.date(2025 + (m // 12), m % 12 + 1, 1) for m in range(16)]
    for sid, (value, step, pct) in MONTHLY.items():
        rows = []
        for month in months:
            rows.append((month, round(value, 3)))
            value = value * (1 + step / 100) if pct else value + step
        series(sid, rows)
    saturdays = [dt.date(2026, 5, 2) - dt.timedelta(days=7 * n) for n in range(20, -1, -1)]
    series("ICSA", [(d, 200000 + 1000 * rng.randint(-9, 9)) for d in saturdays])

    lse(save, random.Random(11))

    def ff(title, ccy, when, forecast="", previous=""):
        return {"title": title, "country": ccy, "date": when, "impact": "High", "forecast": forecast, "previous": previous}
    save("ff_calendar.json", json.dumps([
        ff("Core PPI m/m", "USD", "2026-05-13T08:30:00-04:00", "0.2%", "0.2%"), ff("PPI m/m", "USD", "2026-05-13T08:30:00-04:00", "0.2%", "0.2%"),
        ff("Unemployment Claims", "USD", "2026-05-14T08:30:00-04:00", "201K", ""), ff("Retail Sales m/m", "USD", "2026-05-14T08:30:00-04:00", "0.3%", "0.3%"),
        ff("FOMC Member Example Speaks", "USD", "2026-05-14T13:00:00-04:00"), {"title": "Malformed row without a date"}], indent=1), "ff_calendar_thisweek")

    def feed(*items):
        body = "".join(f"<item><title>{t}</title><link>{URL}</link><pubDate>{p}</pubDate></item>" for t, p in items)
        return f'<?xml version="1.0"?><rss version="2.0"><channel><title>Synthetic</title>{body}</channel></rss>'
    save("rss_fed.xml", feed(("SYNTHETIC: Federal Reserve issues monetary policy statement", "Wed, 29 Apr 2026 18:00:00 GMT")), "press_monetary")
    save("rss_speeches.xml", feed(("Example, Outlook for a synthetic economy", "Thu, 07 May 2026 17:00:00 GMT")), "speeches.xml")
    save("rss_fj.xml", feed(("FinancialJuice: US CPI MoM Actual 0.2% (Forecast 0.3%, Previous 0.2%)", "Tue, 12 May 2026 12:30:03 GMT"),
                            ("FinancialJuice: SYNTHETIC headline about bond yields", "Tue, 12 May 2026 13:00:00 GMT")), "financialjuice.com/feed")
    routes.append({"match": "ecb.europa.eu/rss", "status": 503, "retrieved_at": AT})          # one feed is down on purpose

    def rec(key, time, cls, source, note="", **fields):
        row = {"key": key, "time_utc": time, "source_class": cls, "source": source, "url": URL, "retrieved_at": AT, "fields": fields}
        return {**row, "note": note} if note else row
    nfp, cpi, fomc = "2026-05-08T12:30:00Z", "2026-05-12T12:30:00Z", "2026-04-29T18:00:00Z"
    ledger = {"description": "SYNTHETIC", "updated_at": AT, "records": [
        rec("US_FOMC", fomc, "official", "Synthetic agency", actual=3.0, previous=3.0), rec("US_FOMC", fomc, "press", "Synthetic press", forecast=3.0),
        rec("US_NFP", nfp, "official", "Synthetic agency", "Synthetic revision used to test the layout.", actual=100, previous=100, previous_first=130),
        rec("US_NFP", nfp, "press", "Synthetic press", actual=100, forecast=140), rec("US_NFP", nfp, "aggregator", "Synthetic aggregator", forecast=120),
        rec("US_UNRATE", nfp, "official", "Synthetic agency", actual=4.5, previous=4.5), rec("US_UNRATE", nfp, "press", "Synthetic press", forecast=4.4),
        rec("US_CORE_CPI_MM", cpi, "official", "Synthetic agency", actual=0.2, previous=0.2),
        rec("US_CORE_CPI_MM", cpi, "press", "Synthetic press", forecast=0.3),
        rec("US_RETAIL_CG", "2026-05-14T12:30:00Z", "press", "Synthetic press", previous=0.2),
        rec("US_CORE_PCE_MM", "2026-05-28T12:30:00Z", "official", "Synthetic agency"),
        rec("EZ_CORE_HICP_YY", "2026-06-02T09:00:00Z", "official", "Synthetic agency"),
        rec("US_NFP", "2026-06-05T12:30:00Z", "official", "Synthetic agency"), rec("US_FOMC", "2026-06-17T18:00:00Z", "official", "Synthetic agency", previous=3.0)],
        "estimates": [{"key": "US_CORE_PPI_MM", "time_utc": "2026-05-13T12:30:00Z", "house": h, "value": v, "source": "Synthetic press", "url": URL,
                       "retrieved_at": AT} for h, v in (("House A", .25), ("House B", .28))],
        "reactions": [{"key": "US_NFP", "time_utc": nfp, "text": "Synthetic reaction text.", "source": "Synthetic press", "url": URL, "retrieved_at": AT}],
        "market_implied": [], "market_notes": [], "press_levels": [],
        "speakers": [{"time_utc": "2026-05-20T10:00:00Z", "bank": "ECB", "speaker": "Example (President)", "text": "Synthetic scheduled speech.",
                      "stance": "Unknown", "source": "Synthetic press", "url": URL, "retrieved_at": AT}]}
    (OUT / "ledger.json").write_text(json.dumps(ledger, indent=1), encoding="utf-8")
    (OUT / "manifest.json").write_text(json.dumps({
        "kind": "synthetic", "as_of": AS_OF, "label": "SYNTHETIC FIXTURE - not market data", "curated": "ledger.json",
        "placeholder_keys": {"LSE_API_KEY": "synthetic"},
        "note": "All values were generated by scripts/make_fixture.py. One feed fails and one calendar row is malformed on purpose.", "routes": routes}, indent=1),
        encoding="utf-8")


if __name__ == "__main__":
    main()
