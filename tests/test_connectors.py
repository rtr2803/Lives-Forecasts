import json

import pytest
import requests

from src.connectors import collect, curated, financialjuice, finnhub, fmp, forexfactory, fred, rss
from src.transport import AuthError, FetchError, LiveTransport, RateLimited

from .helpers import context

CSV = "observation_date,DGS2\n2026-12-18,4.80\n2026-12-21,\n2026-12-22,4.86\n"


def test_no_keys_and_no_network_never_raises():
    bundle = collect(context())
    status = {h.connector: h.status for h in bundle.health}
    assert status == {"London Strategic Edge": "SKIPPED", "FinancialJuice": "SKIPPED", "FRED": "FAILED", "Finnhub": "SKIPPED", "FMP": "SKIPPED",
                      "Yahoo Finance": "FAILED", "Forex Factory weekly": "FAILED",
                      "RSS feeds": "FAILED", "Desk ledger": "SKIPPED"}
    assert not bundle.records and not bundle.series


def test_a_crashing_connector_is_contained_and_redacted(monkeypatch):
    def boom(ctx):
        raise KeyError("token sekret")
    monkeypatch.setattr("src.connectors.REGISTRY", [("Broken", None, boom), ("FRED", "fred", fred.fetch)])
    bundle = collect(context({"id=DGS2": (200, CSV)}, {"FMP_API_KEY": "sekret"}))
    assert bundle.health[0].status == "FAILED" and "sekret" not in bundle.health[0].detail
    assert "DGS2" in bundle.series


# FRED
def test_fred_csv_skips_blank_days():
    out = fred.fetch(context({"id=DGS2": (200, CSV)}))
    assert [v for _, v in out.series["DGS2"].points] == [4.80, 4.86]
    assert out.health[0].status == "PARTIAL"


def test_fred_api_falls_back_to_csv_when_the_key_is_rejected():
    ctx = context({"api.stlouisfed.org": (403, "{}"), "id=DGS2": (200, CSV)}, {"FRED_API_KEY": "sekret"})
    out = fred.fetch(ctx)
    assert out.series["DGS2"].last[1] == 4.86 and "CSV fallback" in out.health[0].detail
    assert all("sekret" not in str(params) for _, params, _, _ in ctx.transport.calls)


def test_fred_api_shape():
    body = {"observations": [{"date": "2026-12-21", "value": "4.86"}, {"date": "2026-12-22", "value": "."}]}
    out = fred.fetch(context({"api.stlouisfed.org": (200, body)}, {"FRED_API_KEY": "k"}))
    assert out.series["DGS2"].last[1] == 4.86 and out.health[0].status == "OK"


def test_fred_wrong_header_is_reported():
    out = fred.fetch(context({"id=DGS2": (200, "date,other\n2026-12-22,1\n"), "id=DGS10": (200, CSV.replace("DGS2", "DGS10"))}))
    assert "DGS2" not in out.series and any("DGS2" in i for i in out.schema_issues)


# FinancialJuice
CAL = {"data": [{"id": 1, "title": "US Core CPI MoM", "country": "US", "timeUtc": "2026-12-10T13:30:00Z", "type": 1, "actual": "0.2%", "forecast": "0.2%",
                 "previous": "0.3%", "revision": "0.2%"},
                {"id": 2, "title": "Fed Chair Speech", "country": "US", "timeUtc": "2026-12-28T15:00:00Z", "type": 2, "actual": None},
                {"id": 3, "title": "No time"}], "next": None}
NEWS = {"data": [{"id": 9, "datePublished": "2026-12-22T20:00:00Z", "title": "Headline", "link": "https://x"}], "next": None}
FJ = {"FINANCIALJUICE_API_KEY": "sekret"}


def test_financialjuice_rest():
    ctx = context({"/calendar": (200, CAL), "/news": (200, NEWS)}, FJ)
    out = financialjuice.fetch(ctx)
    first = out.records[0]
    assert first.key == "US_CORE_CPI_MM" and first.source_class == "wire"
    assert first.fields == {"actual": .2, "forecast": .2, "previous": .2, "previous_first": .3}
    assert out.speakers[0].bank == "Fed" and out.headlines[0].title == "Headline"
    assert out.health[0].status == "OK" and any("without title/time" in i for i in out.schema_issues)
    assert ctx.transport.calls[0][2] == {"X-API-Key": "sekret"}


def test_financialjuice_channel_locked_key_still_gives_calendar():
    out = financialjuice.fetch(context({"/calendar": (200, CAL), "/news": (403, {"error": {"code": "channel_locked"}})}, FJ))
    assert out.records and out.health[0].status == "PARTIAL" and "channel_locked" in out.health[0].detail


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_financialjuice_failure_is_not_fatal(status):
    out = financialjuice.fetch(context({"stream.financialjuice.com": (status, "{}")}, FJ))
    assert out.health[0].status == "FAILED" and str(status) in out.health[0].detail


class Socket:
    def __init__(self, frames):
        self.frames, self.closed = list(frames), False

    def recv(self):
        if not self.frames:
            raise ConnectionError("done")
        return self.frames.pop(0)

    def close(self):
        self.closed = True


def test_financialjuice_websocket_updates_and_fatal_error():
    frames = [json.dumps({"type": "hello"}), "not json", json.dumps({"type": "calendar", "event": "changed", "data": CAL["data"][0]}),
              json.dumps({"type": "error", "code": "no_plan"})]
    socket = Socket(frames)
    ctx = context({"/calendar": (200, {"data": []}), "/news": (200, NEWS)}, {**FJ, "FINANCIALJUICE_WS_URL": "wss://x"}, ws_factory=lambda url, key: socket)
    out = financialjuice.fetch(ctx)
    assert out.records[0].key == "US_CORE_CPI_MM" and socket.closed
    assert "no_plan" in out.health[0].detail and any("non-JSON" in i for i in out.schema_issues)


def test_financialjuice_websocket_refusal_keeps_rest_data():
    def refuse(url, key):
        raise ConnectionRefusedError
    out = financialjuice.fetch(context({"/calendar": (200, CAL), "/news": (200, NEWS)}, {**FJ, "FINANCIALJUICE_WS_URL": "wss://x"}, ws_factory=refuse))
    assert out.records and out.health[0].status == "OK" and "unavailable" in out.health[0].detail


# Finnhub, FMP
def test_finnhub_free_plan_explains_itself():
    out = finnhub.fetch(context({"finnhub.io": (403, {"error": "You don't have access"})}, {"FINNHUB_API_KEY": "k"}))
    assert out.health[0].status == "FAILED" and "paid plan" in out.health[0].detail


def test_finnhub_rows_and_schema_drift():
    row = {"event": "Non Farm Payrolls", "country": "US", "time": "2026-12-04 13:30:00", "actual": -6, "estimate": 90, "prev": 144}
    out = finnhub.fetch(context({"finnhub.io": (200, {"economicCalendar": [row, {"country": "US"}]})}, {"FINNHUB_API_KEY": "k"}))
    assert out.records[0].fields == {"actual": -6, "forecast": 90, "previous": 144} and len(out.schema_issues) == 1
    out = finnhub.fetch(context({"finnhub.io": (200, {"calendar": []})}, {"FINNHUB_API_KEY": "k"}))
    assert out.health[0].status == "FAILED" and "economicCalendar" in out.schema_issues[0]


def test_fmp_calendar_and_quotes():
    row = {"date": "2026-12-04 13:30:00", "country": "US", "event": "Unemployment Rate (Nov)", "estimate": 4.2, "actual": 4.0, "previous": 4.1}
    quote = [{"price": 106.06, "dayHigh": 106.3, "dayLow": 105.8, "timestamp": 1787434740}]
    out = fmp.fetch(context({"economic-calendar": (200, [row]), "symbol=DXUSD": (200, quote), "symbol=GCUSD": (200, [])}, {"FMP_API_KEY": "sekret"}))
    assert out.records[0].key == "US_UNRATE" and out.quotes["DXY"].levels["Day high"] == 106.3
    assert "XAU" not in out.quotes and out.health[0].status == "PARTIAL" and "sekret" not in out.health[0].detail


# Keyless feeds
def test_forexfactory_drops_malformed_rows():
    rows = [{"title": "Core PCE Price Index m/m", "country": "USD", "date": "2026-12-23T08:30:00-05:00", "forecast": "0.2%", "previous": ""}, {"title": "bad"}]
    out = forexfactory.fetch(context({"faireconomy": (200, rows)}))
    assert out.records[0].fields == {"forecast": .2} and len(out.schema_issues) == 1
    assert forexfactory.fetch(context({"faireconomy": (200, "<html>")})).health[0].status == "FAILED"


def test_rss_prints_and_partial_health():
    item = ("<item><title>FinancialJuice: US CPI MoM Actual -0.1% (Forecast 0.1%, Previous 0.4%)</title><link>https://x</link>"
            "<pubDate>Thu, 10 Dec 2026 13:30:04 GMT</pubDate></item>")
    out = rss.fetch(context({"financialjuice.com/feed": (200, f"<rss><channel>{item}</channel></rss>"), "ecb.europa.eu": (200, "not xml")}))
    assert out.records[0].fields == {"actual": -.1, "forecast": .1, "previous": .4}
    assert out.records[0].time.strftime("%H:%M:%S") == "13:30:00"
    assert out.health[0].status == "PARTIAL" and any("not valid XML" in i for i in out.schema_issues)


def test_rss_refuses_entity_expansion():
    bomb = '<!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel><item><title>&a;</title></item></channel></rss>'
    assert rss.fetch(context({"ecb.europa.eu": (200, bomb)})).health[0].status == "FAILED"


def test_curated_unknown_key_is_reported(tmp_path):
    path = tmp_path / "ledger.json"
    row = {"key": "NOPE", "time_utc": "2026-12-20T00:00:00Z"}
    path.write_text(json.dumps({"updated_at": "2026-12-22T00:00:00Z", "records": [row]}))
    assert "NOPE" in curated.fetch(context(curated_path=path)).schema_issues[0]


# Transport
class Session:
    def __init__(self, *replies):
        self.replies, self.headers, self.count = list(replies), {}, 0

    def get(self, url, **kwargs):
        self.count += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        response = requests.Response()
        response.status_code, response._content = reply[0], b"{}"
        response.headers.update(reply[1])
        return response


def live(*replies, **kwargs):
    slept = []
    return LiveTransport(session=Session(*replies), sleep=slept.append, **kwargs), slept


def test_transport_honours_short_retry_after():
    transport, slept = live((429, {"Retry-After": "4"}), (200, {}))
    assert transport.get("https://x").text == "{}" and slept == [4.0]


def test_transport_gives_up_on_long_retry_after():
    transport, slept = live((429, {"Retry-After": "600"}))
    with pytest.raises(RateLimited):
        transport.get("https://x")
    assert slept == []


def test_transport_does_not_retry_auth_and_hides_secrets():
    transport, _ = live((401, {}))
    with pytest.raises(AuthError):
        transport.get("https://x", secrets={"apikey": "sekret"})
    assert transport.session.count == 1
    transport, slept = live(*[requests.ConnectionError("https://x?apikey=sekret")] * 3)
    with pytest.raises(FetchError) as error:
        transport.get("https://x", secrets={"apikey": "sekret"})
    assert "sekret" not in str(error.value) and len(slept) == 2
