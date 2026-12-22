"""OPHANIM TRADES terminal: a local window with live prices, catalysts, bias and playbooks.

  python -m src.terminal                 live: streams prices, rebuilds the briefing every 15 minutes
  python -m src.terminal --demo          replay the bundled snapshot of 22 Dec 2026, no keys or network
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config
from .config import OPTIONAL_NAMES, ROOT, SECRET_NAMES, load_settings
from .connectors.lse import DXY_POWERS, dxy
from .forecast.factors import surprise_units
from .forecast.scenarios import INSTRUMENTS
from .models import DataPoint
from .normalize import format_value
from .pdf.render import DISCLAIMER, render
from .pipeline import LEDGER, Report, build_report
from .roles import OF_INSTRUMENT, open_day, pick
from .timeutil import CASABLANCA, UTC, assert_current_tzdata, parse_utc
from .transport import LiveTransport, ReplayTransport

log = logging.getLogger("ophanim")
UI = ROOT / "src" / "terminal_ui"
DEMO = ROOT / "snapshots" / "2026-12-22"
REFRESH = dt.timedelta(minutes=15)
MIN_GAP = 60                     # seconds between rebuilds, to stay inside the vendors' call limits
FATAL = {"INVALID_KEY", "MISSING_KEY", "KEY_REVOKED", "QUOTA_EXCEEDED"}
LOOPBACK = {"127.0.0.1", "localhost", "[::1]"}


class Stream(threading.Thread):
    """London Strategic Edge WebSocket. Keeps the last tick per instrument and reconnects with back-off."""

    def __init__(self, url: str, symbols: dict[str, str], key: str, connect=None):
        super().__init__(daemon=True, name="lse-stream")
        self.url, self.symbols, self.key, self.connect = url, symbols, key, connect
        self.names = {v: k for k, v in symbols.items()}
        self.ticks: dict[str, dict] = {}
        self.status, self.stopped = "Connecting", threading.Event()

    def _open(self):
        if self.connect:
            return self.connect(self.url)
        import certifi
        import websocket
        return websocket.create_connection(self.url, timeout=30, sslopt={"ca_certs": certifi.where()})     # packaged apps have no system bundle

    def handle(self, message: dict, socket) -> bool:
        """Process one frame. Returns False when retrying cannot help."""
        kind = message.get("type")
        if kind == "authenticated":
            for symbol in self.symbols.values():
                socket.send(json.dumps({"action": "subscribe", "symbol": symbol}))
            self.status = "Live"
        elif kind == "tick" and message.get("symbol") in self.names:
            try:
                price, when = float(message["price"]), parse_utc(str(message["ts"]))
            except (KeyError, TypeError, ValueError):
                return True
            self.ticks[self.names[message["symbol"]]] = {"price": price, "ts": when}
        elif kind == "error":
            code = str(message.get("code", "error"))
            log.warning("price stream: %s", code)
            if code in FATAL:
                self.status = f"Stopped: {code}"
                return False
        return True

    def run(self):
        wait = 2
        while not self.stopped.is_set():
            socket = None
            try:
                socket = self._open()
                socket.send(json.dumps({"action": "auth", "api_key": self.key}))
                pinged = time.monotonic()
                while not self.stopped.is_set():
                    try:
                        raw = socket.recv()
                    except Exception as exc:
                        if "Timeout" not in type(exc).__name__:
                            raise
                        raw = "{}"                    # a quiet market, not a fault
                    if raw == "":
                        raise ConnectionError("closed by server")
                    if not self.handle(json.loads(raw), socket):
                        return
                    wait = 2 if self.status == "Live" else wait
                    if time.monotonic() - pinged > 60:
                        socket.send(json.dumps({"action": "ping"}))
                        pinged = time.monotonic()
            except Exception as exc:
                self.status = f"Reconnecting ({type(exc).__name__})"
            finally:
                if socket:
                    try:
                        socket.close()
                    except Exception:
                        log.debug("stream close failed")
            self.stopped.wait(wait)
            wait = min(wait * 2, 60)

    def snapshot(self) -> dict[str, dict]:
        return with_dxy(dict(self.ticks))


def with_dxy(ticks: dict[str, dict]) -> dict[str, dict]:
    """Prices ready for JSON, plus DXY when all six legs were priced at about the same time."""
    out = {k: {"price": t["price"], "ts": t["ts"].isoformat()} for k, t in ticks.items()}
    legs = {k: ticks[k] for k in DXY_POWERS if k in ticks}
    if len(legs) == len(DXY_POWERS):
        times = [t["ts"] for t in legs.values()]
        if max(times) - min(times) <= dt.timedelta(minutes=15):
            out["DXY"] = {"price": dxy({k: t["price"] for k, t in legs.items()}), "ts": min(times).isoformat()}
    return out


def _point(value: DataPoint | None, spec: dict) -> dict | None:
    return value and {"text": format_value(value.value, spec), "source": value.source, "url": value.url, "at": value.retrieved_at.isoformat()}


def serialize(r: Report) -> dict:
    """The report as plain JSON. Settings are left out on purpose: they hold the keys."""
    specs = r.cfg["events"]

    def event(e):
        spec = specs[e.key]
        units = surprise_units(e, spec)
        return {"name": spec["name"], "group": spec["group"], "period": e.period, "time": e.time.isoformat(), "weight": spec["weight"],
                "numeric": spec.get("numeric", True), "actual": _point(e.actual, spec), "forecast": _point(e.forecast, spec),
                "previous": _point(e.previous, spec), "first": _point(e.previous_first, spec), "units": units, "notes": e.notes,
                "checked": e.verified_by, "reaction": e.reaction and {"text": e.reaction.text, "source": e.reaction.source, "url": e.reaction.url}}
    books = {}
    for key, b in r.playbooks.items():
        quote, bias = r.bundle.quotes.get(key), b.bias
        books[key] = {
            "name": bias.name, "score": bias.score, "label": bias.label, "vol": bias.vol_event, "coverage": bias.coverage, "thesis": b.thesis,
            "drivers": [{"label": c.factor.label, "points": round(c.points), "detail": c.factor.detail, "source": c.factor.source,
                         "date": c.factor.as_of and c.factor.as_of.isoformat()} for c in bias.contributions],
            "levels": [{"label": x.label, "value": x.value, "source": x.source, "pending": x.pending} for x in b.levels],
            "press": [{"label": p.label, "value": p.value, "source": p.source, "url": p.url} for p in b.press],
            "invalidation": b.invalidation,
            "chart": b.history and {"label": b.history_label, "source": b.history.source, "points": [[d.isoformat(), v] for d, v in b.history.points[-90:]]},
            "quote": quote and {"price": quote.price, "source": quote.source, "ts": (quote.as_of or quote.retrieved_at).isoformat()},
            "catalysts": [{"name": t.name, "time": t.event.time.isoformat(), "hot": t.branches[0].effects[key], "cool": t.branches[2].effects[key]}
                          for t in b.catalysts]}
    series = r.bundle.series
    reference = {}                                    # last finished close, for the change shown beside a live price
    for key in [*r.cfg["connectors"]["lse"]["candles"], "DXY"]:
        if data := series.get(f"LSE_{key}"):
            market = r.cfg["connectors"]["lse"]["candles"].get(key, ["forex"])[0]
            done = [v for d, v in data.points if d < open_day(market, r.as_of)]
            reference[key] = done[-1] if done else None
    daily = {}                                        # shown, dated, when there is no live price
    for key, role in OF_INSTRUMENT.items():
        choice, data = pick(series, role)
        if data:
            daily[key] = {"value": data.last[1], "date": data.last[0].isoformat(), "source": data.source, "label": choice.label, "traded": choice.traded}
    return {
        "run_id": r.run_id, "kind": r.kind, "label": r.label, "as_of": r.as_of.isoformat(), "generated": r.generated.isoformat(),
        "quality": {"score": r.quality.score, "parts": [{"label": a, "pct": b, "detail": d} for a, b, _, d in r.quality.parts]},
        "books": books, "reference": reference, "daily": daily, "regimes": [r.regimes.gold_text, r.regimes.equity_text],
        "upcoming": [event(t.event) | {"channel": t.channel, "lean": t.lean, "implied": t.event.market_implied and t.event.market_implied.text,
                                       "branches": [{"label": b.label, "trigger": b.trigger, "effects": b.effects} for b in t.branches]} for t in r.trees],
        "prior": [event(e) for e in reversed(r.prior)],
        "readings": [{"group": x.group, "label": x.label, "value": x.value, "change": x.change, "meaning": x.meaning, "source": x.source,
                      "date": x.as_of.isoformat()} for x in r.bundle.readings],
        "headlines": [{"time": h.time.isoformat(), "title": h.title, "source": h.source, "url": h.url if h.url.startswith("https://") else ""}
                      for h in sorted(r.bundle.headlines, key=lambda h: h.time, reverse=True)[:40]],
        "speakers": [{"time": s.time.isoformat(), "bank": s.bank, "speaker": s.speaker, "text": s.text, "stance": s.stance, "source": s.source}
                     for s in sorted(r.bundle.speakers, key=lambda s: s.time)],
        "health": [{"name": h.connector, "status": h.status, "detail": h.detail} for h in r.bundle.health],
        "conflicts": [vars(c) for c in r.conflicts], "issues": r.bundle.schema_issues, "missing": r.settings.missing_keys,
        "instruments": INSTRUMENTS, "disclaimer": DISCLAIMER}


class Desk:
    """Holds the current report and rebuilds it on a timer."""

    def __init__(self, demo: Path | None = None, out: Path | None = None):
        self.demo, self.out = demo, out or config.HOME / "reports"
        self.lock, self.wake = threading.Lock(), threading.Event()
        self.state, self.pdf, self.error, self.busy = None, None, "", False
        self.version, self.started, self.next, self.stream = 0, 0.0, None, None
        self.urgent = False          # new keys were saved, so do not wait out the call-limit gap

    def build(self):
        if self.demo:
            transport = ReplayTransport(self.demo)
            settings = load_settings(env=transport.manifest.get("placeholder_keys", {}))
            as_of, label = transport.as_of, transport.manifest["label"]
            ledger = (self.demo if transport.kind == "synthetic" else ROOT) / transport.manifest["curated"]
        else:
            settings = load_settings()
            transport, as_of, ledger, label = LiveTransport(**settings.cfg["http"]), dt.datetime.now(UTC), LEDGER, "LIVE RUN"
            self.follow(settings)
        report = build_report(settings, transport, as_of, ledger, label)
        report.dataset_note = transport.manifest.get("note", "") if self.demo else ""
        self.out.mkdir(parents=True, exist_ok=True)
        path = self.out / f"ophanim_trades_macro_{as_of.astimezone(CASABLANCA):%Y-%m-%d}.pdf"
        error = ""
        try:
            render(report, path)
        except (OSError, ValueError) as exc:          # e.g. the PDF is open in a viewer that locks it
            error, path = f"The PDF could not be written ({type(exc).__name__}). Close it if it is open.", None
        state = serialize(report)
        with self.lock:
            self.state, self.pdf, self.error = state, path, error
            self.version += 1
        for h in report.bundle.health:
            log.info("%-22s %-8s %s", h.connector, h.status, h.detail)
        log.info("%s  %s  data quality %d/100", dt.datetime.now().strftime("%H:%M:%S"), report.run_id, report.quality.score)
        return report

    def follow(self, settings):
        """Start the price stream, or restart it when the key changed."""
        key, cfg = settings.secret("LSE_API_KEY"), settings.cfg["connectors"]["lse"]
        if self.stream and (self.stream.key != key or not self.stream.is_alive()):
            self.stream.stopped.set()
            self.stream = None
        if key and not self.stream:
            self.stream = Stream(cfg["stream_url"], cfg["stream"], key)
            self.stream.start()

    def refresh(self):
        """Rebuild once and set when the next rebuild is due."""
        self.busy, upcoming = True, []
        try:
            upcoming = [e.time for e in self.build().upcoming]
        except Exception as exc:                     # keep the window alive and say what happened
            log.exception("refresh failed")
            self.error = f"Refresh failed: {type(exc).__name__}." + (" The last good data is still shown." if self.state else "")
        self.busy = False
        now = dt.datetime.now(UTC)
        self.next = None if self.demo else min([now + REFRESH, *(t + dt.timedelta(seconds=90) for t in upcoming if t > now)])

    def loop(self):
        while True:
            self.started = time.monotonic()
            self.wake.clear()
            self.refresh()
            if self.demo:
                return
            self.wake.wait((self.next - dt.datetime.now(UTC)).total_seconds())
            if not self.urgent:
                time.sleep(max(0, MIN_GAP - (time.monotonic() - self.started)))
            self.urgent = False

    def payload(self) -> dict:
        with self.lock:
            return {"version": self.version, "busy": self.busy, "error": self.error, "pdf": bool(self.pdf), "demo": bool(self.demo),
                    "next": self.next and self.next.isoformat(), "report": self.state}

    def ticks(self) -> dict:
        stream = self.stream
        status = "Snapshot" if self.demo else stream.status if stream else "No price key"
        return {"version": self.version, "busy": self.busy, "status": status, "ticks": stream.snapshot() if stream else {}}


def save_keys(values: dict[str, str], path: Path) -> list[str]:
    """Write keys to the .env file, keeping lines that were not changed. Returns the names saved."""
    names = SECRET_NAMES + OPTIONAL_NAMES
    clean = {k: v.strip() for k, v in values.items() if k in names and isinstance(v, str) and v.strip()}
    if any(not re.fullmatch(r"[\x21-\x7e]{4,300}", v) for v in clean.values()):
        raise ValueError("a key contains spaces or unusual characters")
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [line for line in lines if line.split("=", 1)[0].strip() not in clean]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    path.write_text("\n".join([*lines, *(f"{k}={v}" for k, v in clean.items())]) + "\n", encoding="utf-8")
    return sorted(clean)


STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8")}
FONTS = {p.name: p for p in (ROOT / "assets" / "fonts").glob("*.ttf")}


def handler(desk: Desk, local: bool):
    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "Ophanim", ""

        def log_message(self, *args):
            pass

        def reply(self, status: int, body: bytes, kind: str, **headers):
            self.send_response(status)
            for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'", **headers}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def json(self, value, status=200):
            self.reply(status, json.dumps(value, default=str).encode(), "application/json")

        def trusted(self) -> bool:
            """On a private window, refuse other host names so a web page cannot reach this server through DNS tricks."""
            return not local or re.sub(r":\d+$", "", self.headers.get("Host", "")) in LOOPBACK

        def do_GET(self):
            path = self.path.split("?")[0]
            if not self.trusted():
                return self.json({"error": "host not allowed"}, 403)
            if path in STATIC:
                name, kind = STATIC[path]
                return self.reply(200, (UI / name).read_bytes(), kind)
            if path == "/api/state":
                return self.json({**desk.payload(), "editable": local and not desk.demo})
            if path == "/api/ticks":
                return self.json(desk.ticks())
            if path == "/api/keys" and local:
                saved = load_settings()
                return self.json({"path": str(config.HOME / ".env"), "keys": {n: bool(saved.secret(n)) for n in SECRET_NAMES}})
            if path == "/report.pdf" and desk.pdf and desk.pdf.exists():
                return self.reply(200, desk.pdf.read_bytes(), "application/pdf", **{"Content-Disposition": f'inline; filename="{desk.pdf.name}"'})
            if path.startswith("/fonts/") and path[7:] in FONTS:
                return self.reply(200, FONTS[path[7:]].read_bytes(), "font/ttf", **{"Cache-Control": "max-age=86400"})
            return self.json({"error": "not found"}, 404)

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(min(size, 20000))
            # The custom header cannot be sent cross-site without a preflight, which this server never grants.
            if not self.trusted() or self.headers.get("X-Ophanim") != "1" or not local or desk.demo:
                return self.json({"error": "not allowed"}, 403)
            if self.path == "/api/refresh":
                desk.wake.set()
                return self.json({"ok": True})
            if self.path == "/api/keys":
                try:
                    saved = save_keys(json.loads(body), config.HOME / ".env")
                except (ValueError, AttributeError, OSError) as exc:
                    return self.json({"error": f"Keys were not saved: {exc}"}, 400)
                desk.urgent = True
                desk.wake.set()
                return self.json({"saved": saved})
            return self.json({"error": "not found"}, 404)
    return Handler


def open_window(url: str) -> None:
    """Use Edge or Chrome in app mode for a clean window, or fall back to the default browser."""
    names = ["msedge", "chrome", "google-chrome", "chromium", "microsoft-edge"]
    roots = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData")]
    paths = [shutil.which(n) for n in names]
    paths += [str(Path(r) / p) for r in roots if r for p in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")]
    paths += [f"/Applications/{n}.app/Contents/MacOS/{n}" for n in ("Google Chrome", "Microsoft Edge")]
    for path in paths:
        if path and Path(path).exists():
            try:
                subprocess.Popen([path, f"--app={url}", "--window-size=1500,950"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except OSError:
                continue
    webbrowser.open(url)


def self_test(url: str) -> int:
    """Used on the build machines: the packaged app must serve the window, the data and the PDF."""
    def get(path):
        with urllib.request.urlopen(url + path, timeout=20) as reply:
            return reply.read()
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        state = json.loads(get("/api/state"))
        if state["report"] or state["error"]:
            break
        time.sleep(.5)
    checks = {"window": b"OPHANIM" in get("/"), "script": len(get("/app.js")) > 1000, "report": bool(state["report"]) and len(state["report"]["upcoming"]) > 5,
              "pdf": state["pdf"] and get("/report.pdf")[:5] == b"%PDF-", "fonts": bool(FONTS)}
    for name, passed in checks.items():
        print(f"{name}: {'ok' if passed else 'FAILED'}")
    return 0 if all(checks.values()) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ophanim-terminal", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", action="store_true", help="replay the bundled snapshot instead of going online")
    parser.add_argument("--data", type=Path, help="replay another captured or synthetic dataset")
    parser.add_argument("--host", default="127.0.0.1", help="anything but the default makes the window read-only")
    parser.add_argument("--port", type=int, default=8787, help="the next free port is used if this one is taken")
    parser.add_argument("--out", type=Path, help="folder for the PDF")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    assert_current_tzdata()
    desk = Desk(args.data or (DEMO if args.demo or args.self_test else None), args.out)
    local, server = args.host in LOOPBACK, None
    for port in range(args.port, args.port + 20):
        try:
            server = ThreadingHTTPServer((args.host, port), handler(desk, local))
            break
        except OSError:
            continue
    if server is None:
        log.error("No free port between %d and %d.", args.port, args.port + 19)
        return 1
    server.daemon_threads = True
    url = f"http://127.0.0.1:{port}"
    threading.Thread(target=desk.loop, daemon=True, name="refresh").start()
    if args.self_test:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return self_test(url)
    log.info("OPHANIM TRADES terminal: %s\nReports: %s\nClose this window or press Ctrl+C to stop.\n", url, desk.out)
    if not args.no_browser:
        open_window(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
