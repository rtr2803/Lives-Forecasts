import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from src import config, terminal
from src.terminal import DEMO, Desk, Stream, handler, save_keys

from .helpers import FIXTURE

SYMBOLS = {"EURUSD": "EUR/USD", "USDJPY": "USD/JPY", "GBPUSD": "GBP/USD", "USDCAD": "USD/CAD", "USDSEK": "USD/SEK", "USDCHF": "USD/CHF", "XAU": "XAU/USD"}


@pytest.fixture(scope="module")
def desk(tmp_path_factory):
    desk = Desk(DEMO, tmp_path_factory.mktemp("out"))
    desk.build()
    return desk


def serve(desk, local=True, demo_desk=None):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(desk, local, demo_desk))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def call(server, path, body=None, **headers):
    request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", None if body is None else json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as reply:
            return reply.status, reply.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_serves_window_state_and_pdf(desk):
    server = serve(desk)
    assert b"OPHANIM TRADES" in call(server, "/")[1] and call(server, "/app.js")[0] == 200
    state = json.loads(call(server, "/api/state")[1])
    assert set(state["report"]["books"]) == {"DXY", "EURUSD", "NDX", "XAU"} and state["report"]["kind"] == "captured"
    assert all(p is None or (p["source"] and p["at"]) for e in state["report"]["prior"] for p in (e["actual"], e["forecast"], e["previous"]))
    assert state["report"]["books"]["XAU"]["quote"] is None            # no price feed: nothing is made up
    assert call(server, "/report.pdf")[1].startswith(b"%PDF-")
    assert call(server, "/../.env")[0] == 404 and call(server, "/fonts/../../.env")[0] == 404


def test_other_sites_cannot_reach_the_window(desk):
    server = serve(desk)
    assert call(server, "/api/state", Host="evil.example")[0] == 403
    live = Desk(None, desk.out)
    server = serve(live)
    assert call(server, "/api/refresh", {})[0] == 403                  # no custom header, so a cross-site form cannot do it
    assert call(server, "/api/refresh", {}, **{"X-Ophanim": "1"})[0] == 200 and live.wake.is_set()


def test_keys_are_saved_locally_and_never_sent_back(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.delenv("LSE_API_KEY", raising=False)
    server, head = serve(Desk(None, tmp_path)), {"X-Ophanim": "1"}
    assert call(server, "/api/keys", {"LSE_API_KEY": "sekret-1", "FRED_API_KEY": "", "PATH": "x"}, **head)[0] == 200
    assert (tmp_path / ".env").read_text() == "LSE_API_KEY=sekret-1\n"
    status, body = call(server, "/api/keys")
    assert json.loads(body)["keys"]["LSE_API_KEY"] is True and b"sekret" not in body
    assert call(server, "/api/keys", {"LSE_API_KEY": "two\nlines"}, **head)[0] == 400
    assert call(serve(Desk(None, tmp_path), local=False), "/api/keys")[0] == 404
    assert call(serve(Desk(None, tmp_path), local=False), "/api/keys", {"LSE_API_KEY": "abcdef"}, **head)[0] == 403


def test_saving_one_key_keeps_the_others(tmp_path):
    path = tmp_path / ".env"
    path.write_text("# note\nFRED_API_KEY=old1\nLSE_API_KEY=old2\n")
    save_keys({"LSE_API_KEY": "new2"}, path)
    assert path.read_text() == "# note\nFRED_API_KEY=old1\nLSE_API_KEY=new2\n"


def test_suspend_and_resume_key(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.delenv("LSE_API_KEY", raising=False)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    server, head = serve(Desk(None, tmp_path)), {"X-Ophanim": "1"}
    assert call(server, "/api/keys", {"keys": {"LSE_API_KEY": "lse-secret", "FRED_API_KEY": "fred-secret"},
                                      "enabled": {"LSE_API_KEY": False, "FRED_API_KEY": True}}, **head)[0] == 200
    saved = config.load_settings()
    assert saved.has_key("LSE_API_KEY") and saved.secret("LSE_API_KEY") is None and not saved.is_enabled("LSE_API_KEY")
    assert saved.secret("FRED_API_KEY") == "fred-secret" and saved.is_enabled("FRED_API_KEY")
    status, body = call(server, "/api/keys")
    payload = json.loads(body)
    assert status == 200 and payload["keys"]["LSE_API_KEY"] is True and payload["enabled"]["LSE_API_KEY"] is False
    # Re-enable without re-entering the key
    assert call(server, "/api/keys", {"keys": {"LSE_API_KEY": "", "FRED_API_KEY": ""},
                                      "enabled": {"LSE_API_KEY": True, "FRED_API_KEY": True}}, **head)[0] == 200
    resumed = config.load_settings()
    assert resumed.secret("LSE_API_KEY") == "lse-secret" and resumed.is_enabled("LSE_API_KEY")


def test_lse_live_cache_reuses_recent_response(tmp_path, monkeypatch):
    import datetime as dt
    from types import SimpleNamespace

    from src.connectors.base import Context
    from src.connectors.lse import Client
    from src.transport import LiveTransport

    monkeypatch.setattr(config, "HOME", tmp_path)
    calls = []

    class FakeSession:
        headers = {}

        def get(self, url, params=None, headers=None, timeout=None, allow_redirects=None):
            calls.append((url, params))
            return SimpleNamespace(status_code=200, text="ok", headers={}, encoding="utf-8")

    transport = LiveTransport(session=FakeSession())
    ctx = Context(config.load_settings(env={"LSE_API_KEY": "k"}), transport, dt.datetime.now(dt.UTC), dt.date(2026, 12, 22), dt.date(2026, 12, 29))
    first = Client(ctx, "k").get("COT", "/reference/export", dataset="cot")
    second = Client(ctx, "k").get("COT", "/reference/export", dataset="cot")
    assert first is not None and second is not None and second.text == "ok" and len(calls) == 1


def test_yahoo_parses_chart_series_and_quotes():
    import datetime as dt

    from src.connectors import yahoo
    from src.connectors.base import Context
    from tests.helpers import FakeTransport

    days = [dt.datetime(2026, 11, 2, 16, tzinfo=dt.UTC) + dt.timedelta(days=i) for i in range(35)]
    weekdays = [d for d in days if d.weekday() < 5][:25]
    payload = {"chart": {"result": [{"meta": {"regularMarketPrice": 106.5, "regularMarketTime": int(weekdays[-1].timestamp())},
                                     "timestamp": [int(d.timestamp()) for d in weekdays],
                                     "indicators": {"quote": [{"high": [107.0] * len(weekdays),
                                                               "low": [105.0] * len(weekdays),
                                                               "close": [106.0] * len(weekdays)}]}}]}}
    ctx = Context(config.load_settings(env={}), FakeTransport({"finance/chart": (200, payload)}), weekdays[-1] + dt.timedelta(days=1))
    out = yahoo.fetch(ctx)
    assert out.health[0].status == "OK" and "YAHOO_DXY" in out.series and out.quotes["DXY"].price == 106.5
    assert "Prior day high" in out.quotes["DXY"].levels


def test_discord_session_cookies_and_demo_gate(tmp_path, monkeypatch):
    from src import auth

    monkeypatch.setenv("DISCORD_CLIENT_ID", "cid")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "csec")
    monkeypatch.setenv("DISCORD_GUILD_ID", "gid")
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    assert auth.auth_enabled() is True
    token = auth.sign_token({"id": "123", "username": "Trader", "premium": True})
    assert auth.verify_token(token)["username"] == "Trader"
    assert auth.verify_token(token + "tamper") is None

    live_desk, demo_desk = Desk(None, tmp_path), Desk(None, tmp_path)
    demo_desk.state = {"run_id": "demo", "kind": "captured", "as_of": "2026-12-22T21:42:00+00:00",
                       "books": {}, "upcoming": [], "prior": [], "readings": [], "headlines": [],
                       "speakers": [], "health": [], "conflicts": [], "issues": [], "missing": [],
                       "instruments": {}, "disclaimer": "", "quality": {"score": 0, "parts": []},
                       "reference": {}, "daily": {}, "regimes": ["", ""], "label": "DEMO", "generated": "2026-12-22T21:42:00+00:00"}
    server = serve(live_desk, False, demo_desk)
    status, body = call(server, "/api/state")
    payload = json.loads(body)
    assert status == 200 and payload["auth"]["enabled"] is True and payload["editable"] is False and payload["report"]["run_id"] == "demo"
    assert call(server, "/api/refresh", {}, **{"X-Ophanim": "1"})[0] == 403


def test_ai_analyze_report(monkeypatch):
    from types import SimpleNamespace

    from src import ai

    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"], captured["headers"], captured["json"] = url, headers, json
        return SimpleNamespace(status_code=200, json=lambda: {"model": "arena-auto", "choices": [{"message": {"content": "• DXY neutral"}}]})

    monkeypatch.setattr(ai.requests, "post", fake_post)
    out = ai.analyze_report({"as_of": "2026-12-23T00:00:00Z", "books": {}}, "sk-arena-test", question="Summary?")
    assert out["summary"] == "• DXY neutral" and captured["headers"]["Authorization"] == "Bearer sk-arena-test"


def test_ai_fallback_switches_on_failure(monkeypatch):
    from types import SimpleNamespace

    from src import ai

    seen = []

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.append(json["model"])
        if json["model"] == ai.GEMINI_MODEL:
            return SimpleNamespace(status_code=503, text="unavailable")
        return SimpleNamespace(status_code=200, json=lambda: {"model": ai.GROQ_MODEL, "choices": [{"message": {"content": "• Groq ok"}}]})

    monkeypatch.setattr(ai.requests, "post", fake_post)
    out = ai.analyze_with_fallback(
        {"as_of": "2026-12-23T00:00:00Z", "books": {}},
        [(ai.GEMINI_BASE_URL, ai.GEMINI_MODEL, "g-key"), (ai.GROQ_BASE_URL, ai.GROQ_MODEL, "q-key")],
    )
    assert seen == [ai.GEMINI_MODEL, ai.GROQ_MODEL] and out["summary"] == "• Groq ok"


def tick(symbol, price, ts="2026-12-23T10:00:00.123456789Z"):
    return {"type": "tick", "symbol": symbol, "price": price, "ts": ts}


class Socket:
    def __init__(self, frames):
        self.frames, self.sent = iter(frames), []

    def send(self, text):
        self.sent.append(json.loads(text))

    def recv(self):
        frame = next(self.frames, "")
        return frame if isinstance(frame, str) else json.dumps(frame)

    def close(self):
        pass


def test_stream_authenticates_subscribes_and_computes_dxy():
    socket = Socket([{"type": "welcome"}, {"type": "authenticated"}, *[tick(s, 1.0) for s in SYMBOLS.values()], {"type": "error", "code": "KEY_REVOKED"}])
    stream = Stream("wss://x", SYMBOLS, "k", connect=lambda url: socket)
    stream.run()
    assert socket.sent[0] == {"action": "auth", "api_key": "k"} and [m["symbol"] for m in socket.sent[1:]] == list(SYMBOLS.values())
    assert stream.snapshot()["DXY"]["price"] == pytest.approx(50.14348112) and stream.status == "Stopped: KEY_REVOKED"


def test_stream_ignores_bad_ticks_and_skips_dxy_when_a_leg_is_missing_or_late():
    stream = Stream("x", SYMBOLS, "k")
    for message in ({"type": "tick", "symbol": "EUR/USD"}, tick("EUR/USD", "abc"), tick("EUR/USD", 1, "soon"), tick("OTHER", 1)):
        assert stream.handle(message, None)
    assert stream.snapshot() == {}
    for symbol in SYMBOLS.values():
        stream.handle(tick(symbol, 1.0), None)
    stream.handle(tick("USD/SEK", 1.0, "2026-12-23T09:00:00+00:00"), None)
    assert "DXY" not in stream.snapshot() and "XAU" in stream.snapshot()


def test_stream_reconnects_after_a_drop(monkeypatch):
    sockets = iter([Socket([]), Socket([{"type": "error", "code": "INVALID_KEY"}])])
    stream = Stream("x", SYMBOLS, "k", connect=lambda url: next(sockets))
    waits = []
    monkeypatch.setattr(stream.stopped, "wait", waits.append)
    stream.run()
    assert waits == [2] and stream.status == "Stopped: INVALID_KEY"


def test_live_prices_get_a_reference_close(tmp_path):
    desk = Desk(FIXTURE, tmp_path)
    desk.build()
    report = desk.state
    assert report["books"]["XAU"]["quote"]["source"] == "LSE:XAU/USD" and report["reference"]["NQ"] and report["reference"]["DXY"]
    assert "placeholder" not in json.dumps(report) and report["readings"]


def test_self_test_passes(tmp_path):
    assert terminal.main(["--self-test", "--out", str(tmp_path), "--port", "8890"]) == 0
