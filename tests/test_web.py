import base64
import datetime as dt
import json
from pathlib import Path

import pytest

from src import config, web
from src.terminal import DEMO
from src.timeutil import UTC
from src.web import HostedDesk, make_app

from .helpers import FakeTransport

PASSWORD = "correct horse é"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("TERMINAL_PASSWORD", PASSWORD)
    for name in ("LSE_API_KEY", "FRED_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "HOME", Path("nowhere"))              # ignore a developer's own .env


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    return HostedDesk(DEMO, tmp_path_factory.mktemp("out"))


def call(app, path, password=PASSWORD, method="GET"):
    environ, seen = {"REQUEST_METHOD": method, "PATH_INFO": path}, {}
    if password is not None:
        environ["HTTP_AUTHORIZATION"] = "Basic " + base64.b64encode(f"me:{password}".encode()).decode()
    body = b"".join(app(environ, lambda status, headers: seen.update(status=int(status[:3]), headers=dict(headers))))
    return seen["status"], body, seen["headers"]


def test_nothing_is_served_without_the_password(demo):
    app = make_app(demo)
    for path in ("/", "/app.js", "/fonts/IBMPlexMono-Regular.ttf", "/api/state", "/api/ticks", "/report.pdf", "/.env", "/x"):
        for wrong in (None, "", "wrong password", PASSWORD + "x"):
            status, body, headers = call(app, path, wrong)
            assert status == 401 and body == b"Password required.\n" and headers["WWW-Authenticate"].startswith("Basic")
    assert demo.version == 0                                          # and no vendor call was spent on it


@pytest.mark.parametrize("header", ["Basic", "Basic !!!", "Bearer x", "Basic " + base64.b64encode(b"no-colon").decode()])
def test_a_malformed_sign_in_is_refused(header):
    assert not web.allowed(header, PASSWORD)


@pytest.mark.parametrize("value", [None, "", "short"])
def test_it_stays_closed_until_a_password_is_set(demo, monkeypatch, value):
    monkeypatch.delenv("TERMINAL_PASSWORD")
    if value is not None:
        monkeypatch.setenv("TERMINAL_PASSWORD", value)
    for path in ("/", "/api/state"):
        status, body, _ = call(make_app(demo), path, value or "")
        assert status == 503 and b"TERMINAL_PASSWORD" in body


def test_serves_the_terminal(demo):
    app = make_app(demo)
    assert b"OPHANIM TRADES" in call(app, "/")[1] and call(app, "/app.css")[0] == 200
    pdf = call(app, "/report.pdf")                                    # works as the first request to a fresh instance
    assert pdf[0] == 200 and pdf[1].startswith(b"%PDF-")
    status, body, headers = call(app, "/api/state")
    assert status == 200 and json.loads(body)["report"]["books"] and headers["Cache-Control"] == "private, no-store"
    assert demo.version == 1                                          # one build served both
    assert call(app, "/app.js", method="HEAD")[1] == b"" and call(app, "/api/keys")[0] == 404
    assert call(app, "/api/keys", method="POST")[0] == 405 and call(app, "/fonts/../../.env")[0] == 404


def test_rebuilds_only_when_due_and_waits_after_a_failure(tmp_path, monkeypatch):
    desk, builds = HostedDesk(None, tmp_path), []

    def broken():
        builds.append(1)
        raise OSError("sekret")
    monkeypatch.setattr(desk, "build", broken)
    first = json.loads(call(make_app(desk), "/api/state")[1])
    desk.current()
    assert len(builds) == 1 and first["error"] == "Refresh failed: OSError." and first["next"] and first["hosted"]
    desk.next = dt.datetime.now(UTC) - dt.timedelta(seconds=1)
    desk.current()
    assert len(builds) == 2


def prices(monkeypatch, routes):
    transport = FakeTransport(routes)
    monkeypatch.setattr(web, "LiveTransport", lambda **_: transport)
    monkeypatch.setenv("LSE_API_KEY", "lse_sekret")
    return transport


def test_prices_are_polled_once_per_interval(tmp_path, monkeypatch):
    now = f"{dt.datetime.now(UTC):%Y-%m-%d %H:%M:%S}"
    transport = prices(monkeypatch, {"/preview": (200, {"rows": [{"time": now, "close": 1.0}]})})
    desk = HostedDesk(None, tmp_path)
    got = json.loads(call(make_app(desk), "/api/ticks")[1])
    assert got["status"] == "Polled" and got["ticks"]["DXY"]["price"] == pytest.approx(50.14348112) and "NQ" in got["ticks"]
    desk.ticks()
    assert len(transport.calls) == 8
    desk.priced -= web.POLL
    desk.ticks()
    assert len(transport.calls) == 16


def test_a_refused_key_shows_no_price_and_does_not_leak(tmp_path, monkeypatch, caplog):
    prices(monkeypatch, {"/preview": (401, {"code": "key-unknown", "message": "lse_sekret"})})
    got = HostedDesk(None, tmp_path).ticks()
    assert got["status"] == "Prices unavailable" and got["ticks"] == {} and "sekret" not in caplog.text


def test_no_key_means_no_price_calls(tmp_path):
    assert HostedDesk(None, tmp_path).ticks()["status"] == "No price key"
