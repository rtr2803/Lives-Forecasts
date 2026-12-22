"""OPHANIM TRADES terminal as a hosted web app (Vercel). `app` is a plain WSGI application.

A serverless host stops the process between requests, so nothing runs in the background here: the report is rebuilt
when a request finds it out of date, and prices are polled. Everything sits behind TERMINAL_PASSWORD, because the
London Strategic Edge licence does not allow its data to be shown to anyone but the key holder.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import hmac
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path

from .config import load_settings
from .connectors import lse
from .connectors.base import Context
from .terminal import FONTS, STATIC, UI, Desk, with_dxy
from .timeutil import UTC, assert_current_tzdata
from .transport import LiveTransport

log = logging.getLogger("ophanim")
POLL = 45                    # seconds between price polls: 8 calls each, next to about 30 for a rebuild, on a 60-a-minute plan
MIN_PASSWORD = 12
REASONS = {200: "OK", 401: "Unauthorized", 404: "Not Found", 405: "Method Not Allowed", 503: "Service Unavailable"}
SETUP = (f"OPHANIM TRADES is not set up yet.\n\nAdd an environment variable named TERMINAL_PASSWORD, at least {MIN_PASSWORD} characters long, "
         "in Vercel under Settings > Environment Variables. Then redeploy.\n")


class HostedDesk(Desk):
    def __init__(self, demo: Path | None = None, out: Path | None = None):
        super().__init__(demo, out or Path(tempfile.gettempdir()) / "ophanim")       # the only writable folder on Vercel
        self.gate, self.price_gate = threading.Lock(), threading.Lock()
        self.prices, self.price_status, self.priced = {}, "", None

    def follow(self, settings):
        """No stream: it would be cut off whenever the host pauses the process."""

    def current(self) -> Desk:
        """Rebuild if the report is out of date. Requests that arrive meanwhile wait for the same rebuild."""
        with self.gate:
            if dt.datetime.now(UTC) >= self.next if self.next else not self.state:
                self.refresh()
        return self

    def ticks(self) -> dict:
        with self.price_gate:
            if not self.demo and (self.priced is None or time.monotonic() - self.priced >= POLL - 1):
                self.poll_prices()
                self.priced = time.monotonic()
        return {"version": self.version, "busy": False, "status": "Snapshot" if self.demo else self.price_status, "ticks": with_dxy(self.prices)}

    def poll_prices(self):
        settings = load_settings()
        if not settings.secret("LSE_API_KEY"):
            self.prices, self.price_status = {}, "No price key"
            return
        prices, problem = lse.poll(Context(settings, LiveTransport(**settings.cfg["http"] | {"retries": 0}), dt.datetime.now(UTC)))
        if problem:
            log.warning("prices: %s", problem)
        self.prices, self.price_status = prices, "Polled" if prices else "Prices unavailable"


def allowed(header: str, password: str) -> bool:
    """HTTP Basic sign-in. Any user name is accepted; only the password counts."""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        given = base64.b64decode(token, validate=True).partition(b":")[2]
    except (binascii.Error, ValueError):
        return False
    return hmac.compare_digest(given, password.encode())


def make_app(desk: HostedDesk):
    def respond(environ) -> tuple[int, bytes, str, dict]:
        def data(value, status=200):
            return status, json.dumps(value, default=str).encode(), "application/json", {}

        password = os.environ.get("TERMINAL_PASSWORD", "")
        if len(password) < MIN_PASSWORD:
            return 503, SETUP.encode(), "text/plain; charset=utf-8", {}
        if not allowed(environ.get("HTTP_AUTHORIZATION", ""), password):
            return 401, b"Password required.\n", "text/plain; charset=utf-8", {"WWW-Authenticate": 'Basic realm="OPHANIM TRADES", charset="UTF-8"'}
        if environ["REQUEST_METHOD"] not in ("GET", "HEAD"):
            return data({"error": "read-only"}, 405)
        path = environ.get("PATH_INFO", "/")
        if path in STATIC:
            name, kind = STATIC[path]
            return 200, (UI / name).read_bytes(), kind, {}
        if path.startswith("/fonts/") and path[7:] in FONTS:
            return 200, FONTS[path[7:]].read_bytes(), "font/ttf", {"Cache-Control": "private, max-age=86400"}
        if path == "/api/state":
            return data({**desk.current().payload(), "editable": False, "hosted": not desk.demo, "poll": POLL})
        if path == "/api/ticks":
            return data(desk.ticks())
        if path == "/report.pdf" and (pdf := desk.current().pdf) and pdf.exists():
            return 200, pdf.read_bytes(), "application/pdf", {"Content-Disposition": f'inline; filename="{pdf.name}"'}
        return data({"error": "not found"}, 404)

    def app(environ, start_response):
        status, body, kind, extra = respond(environ)
        headers = {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                   "X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer",
                   "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'", **extra}
        start_response(f"{status} {REASONS[status]}", list(headers.items()))
        return [] if environ["REQUEST_METHOD"] == "HEAD" else [body]
    return app


logging.basicConfig(level=logging.INFO, format="%(message)s")
assert_current_tzdata()
app = make_app(HostedDesk())
