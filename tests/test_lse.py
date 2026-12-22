import datetime as dt
import json

import pytest

from src.connectors import lse
from src.forecast.bias import _levels, build_playbooks
from src.models import Bundle, Series, SpeakerItem
from src.reconcile import merge_speakers
from src.roles import open_day, pick
from src.timeutil import UTC
from src.transport import LiveTransport, ReplayTransport

from .helpers import AS_OF, FIXTURE, context

KEY = {"LSE_API_KEY": "lse_sekret"}
CANDLES = '"time","open","high","low","close","volume","trades","date"\n'


def candles(close=2.0, n=60, last=dt.date(2026, 12, 22)):
    days, day = [], last
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day)
        day -= dt.timedelta(days=1)
    return CANDLES + "".join(f'"{d} 00:00:00",{close},{close + 1},{close - 1},{close},0,5,"{d}"\n' for d in reversed(days))


def quote(close, when="2026-12-22 21:40:00"):
    return {"rows": [{"time": "2026-11-02 20:00:00", "close": 1}, {"time": when, "close": close}]}


CALENDAR = ('"datetime","region_code","event","actual","previous","consensus","forecast"\n'
            '"2026-12-10 13:30:00","US","Core CPI (MoM) (Nov)","0.2%","0.3%","0.2%","0.4%"\n'
            '"2026-12-23 13:30:00","US","Core PCE Price Index MoM",\\N,"0.3%",\\N,"0.25%"\n'
            '"2026-12-23 13:30:00","GB","Core CPI (MoM)",\\N,"0.3%","0.1%",\\N\n'
            '"2027-01-05 18:00:00","US","Fed Waller Speech",\\N,\\N,\\N,\\N\n'
            '\\N,"US","CPI (MoM)",\\N,\\N,"9.9%",\\N\n')


def test_no_key_is_skipped():
    out = lse.fetch(context())
    assert out.health[0].status == "SKIPPED" and not out.series


def test_calendar_uses_consensus_never_the_model_forecast():
    out = lse.fetch(context({"economic_calendar": (200, CALENDAR)}, KEY))
    cpi, pce = out.records
    assert cpi.key == "US_CORE_CPI_MM" and cpi.fields == {"actual": 0.2, "forecast": 0.2, "previous": 0.3}
    assert pce.fields == {"previous": 0.3}             # the vendor's own 0.25% estimate is not consensus
    assert [s.bank for s in out.speakers] == ["Fed"] and out.health[0].status == "PARTIAL"


def test_dxy_matches_the_ice_formula():
    # All legs at 1.0 leave the published constant.
    assert lse.dxy(dict.fromkeys(lse.DXY_POWERS, 1.0)) == pytest.approx(50.14348112)
    rates = {"EURUSD": 1.1, "USDJPY": 150, "GBPUSD": 1.3, "USDCAD": 1.4, "USDSEK": 10, "USDCHF": .85}
    assert lse.dxy({**rates, "EURUSD": 1.111}) == pytest.approx(lse.dxy(rates) * 1.01 ** -.576)
    assert lse.dxy({k: v for k, v in rates.items() if k != "USDSEK"}) is None


RATES = {"EUR_USD": 1.07, "USD_JPY": 160, "GBP_USD": 1.25, "USD_CAD": 1.4, "USD_SEK": 11, "USD_CHF": .9}
FX = {f"symbol={s}&timeframe=1m": (200, quote(p)) for s, p in RATES.items()}


def test_dxy_quote_needs_every_leg_at_about_the_same_time():
    routes = {**FX, "timeframe=1d": (200, candles())}
    assert lse.fetch(context(routes, KEY)).quotes["DXY"].source == "LSE:DXY calc"
    late = {**routes, "symbol=USD_SEK&timeframe=1m": (200, quote(11, "2026-12-22 18:00:00"))}
    assert "DXY" not in lse.fetch(context(late, KEY)).quotes
    missing = {**routes, "symbol=USD_SEK&timeframe=1m": (404, {"code": "data-unavailable"})}
    assert "DXY" not in lse.fetch(context(missing, KEY)).quotes


def test_an_old_price_is_not_shown_as_a_quote():
    routes = {"symbol=XAU/USD&timeframe=1m": (200, quote(3600, "2026-12-02 22:00:00")), "timeframe=1d": (200, candles())}
    out = lse.fetch(context(routes, KEY))
    assert "XAU" not in out.quotes and "LSE_XAU" in out.series


def test_spot_gold_is_not_the_miners_index():
    cfg = context().section("lse")
    assert cfg["candles"]["XAU"] == ["commodities", "XAU/USD"]
    assert len(cfg["stream"]) <= 16                    # free plan limit


def test_an_unfinished_session_is_not_its_own_level():
    text = candles(n=40).splitlines()
    text[-1] = '"2026-12-22 00:00:00",2,99,2,50,0,5,"2026-12-22"'
    bars = lse.read_bars("\n".join(text), "x")
    assert lse.levels(bars, dt.date(2026, 12, 22))["20-day high"] == 3
    assert lse.levels(bars, dt.date(2026, 12, 23))["20-day high"] == 99
    out = lse.fetch(context({"timeframe=1d": (200, "\n".join(text))}, KEY))
    assert out.series["LSE_XAU"].partial               # 16:42 New York: metals still trade
    assert not out.series["LSE_NDX"].partial           # the cash index closed at 16:00


def test_session_days():
    assert open_day("forex", AS_OF) == dt.date(2026, 12, 22) and open_day("indices", AS_OF) == dt.date(2026, 12, 23)
    assert open_day("forex", dt.datetime(2026, 12, 22, 22, 5, tzinfo=UTC)) == dt.date(2026, 12, 23)


def test_a_refused_key_stops_at_once_and_never_leaks():
    ctx = context({"londonstrategicedge": (401, {"code": "key-unknown", "message": "lse_sekret"})}, KEY)
    out = lse.fetch(ctx)
    assert len(ctx.transport.calls) == 1 and out.health[0].status == "FAILED" and "key-unknown" in out.health[0].detail
    assert "sekret" not in out.health[0].detail
    assert all(headers == {"X-API-Key": "lse_sekret"} and "sekret" not in f"{url}{params}" for url, params, headers, _ in ctx.transport.calls)


def test_an_unreachable_host_stops_after_two_calls():
    ctx = context({}, KEY)
    assert lse.fetch(ctx).health[0].status == "FAILED" and len(ctx.transport.calls) == 2


def test_a_changed_schema_is_reported_and_the_rest_continues():
    out = lse.fetch(context({"economic_calendar": (200, "a,b\n1,2\n"), "timeframe=1d": (200, candles())}, KEY))
    assert any("calendar" in i and "missing" in i for i in out.schema_issues) and "LSE_XAU" in out.series


def test_the_full_pass_fits_the_free_plan():
    transport = ReplayTransport(FIXTURE)
    calls, original = [], transport.get
    transport.get = lambda *a, **k: calls.append(a) or original(*a, **k)
    ctx = context({}, KEY)
    ctx.transport, ctx.as_of = transport, transport.as_of
    out = lse.fetch(ctx)
    assert out.health[0].status == "OK" and len(out.quotes) == 4 and len(calls) <= 45
    assert {r.group for r in out.readings} == {"Rates", "Implied volatility", "Futures positioning", "Cross-asset"}


def test_a_key_in_a_header_is_never_sent_through_a_redirect():
    class Session:
        headers = {}

        def get(self, url, **kwargs):
            self.kwargs = kwargs
            raise SystemExit
    session = Session()
    with pytest.raises(SystemExit):
        LiveTransport(session=session).get("https://x", headers={"X-API-Key": "k"})
    assert session.kwargs["allow_redirects"] is False


def series(sid, last, n=30):
    return Series(sid, [(last - dt.timedelta(days=n - 1 - i), 100.0 + i) for i in range(n)], sid, "", AS_OF)


def test_traded_prices_replace_proxies_unless_they_are_stale():
    day = dt.date(2026, 12, 21)
    both = {"DTWEXBGS": series("DTWEXBGS", day), "LSE_DXY": series("LSE_DXY", day)}
    assert pick(both, "usd")[0].id == "LSE_DXY"
    assert pick({**both, "LSE_DXY": series("LSE_DXY", day - dt.timedelta(days=20))}, "usd")[0].id == "DTWEXBGS"
    assert pick({**both, "LSE_DXY": series("LSE_DXY", day, n=5)}, "usd")[0].id == "DTWEXBGS"
    assert pick({}, "usd")[1] is None


def test_a_proxy_never_supplies_a_level():
    day = dt.date(2026, 12, 21)
    assert all(x.pending for x in _levels("XAU", Bundle(series={"NASDAQQGLDI": series("NASDAQQGLDI", day)})))
    assert any(not x.pending for x in _levels("XAU", Bundle(series={"LSE_XAU": series("LSE_XAU", day)})))
    assert build_playbooks({}, Bundle(), [], None, {}) == {}


def test_the_same_speech_from_two_calendars_is_listed_once():
    def item(name, minute, text="Scheduled", bank="Fed"):
        return SpeakerItem(dt.datetime(2026, 12, 24, 14, minute, tzinfo=UTC), bank, name, text, "Unknown", "s", AS_OF)
    kept = merge_speakers([item("Fed Cook Speech", 30),
                           item("Cook (Governor)", 30, "Speech on Christmas Eve"), item("Fed Waller Speech", 30), item("Cook", 30, bank="ECB")])
    assert sorted(s.speaker for s in kept) == ["Cook", "Cook (Governor)", "Fed Waller Speech"]


def test_fixture_covers_every_lse_route():
    routes = json.loads((FIXTURE / "manifest.json").read_text())["routes"]
    assert sum(r.get("file", "").startswith("lse_") for r in routes) == 15 + 8 + 4 + 3
