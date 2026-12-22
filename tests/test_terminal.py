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


def serve(desk, local=True):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(desk, local))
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
