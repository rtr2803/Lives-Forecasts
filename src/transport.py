"""HTTP access for connectors: live, or replayed from files on disk."""
from __future__ import annotations

import datetime as dt
import json
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import requests

from .timeutil import UTC, parse_utc


class FetchError(Exception):
    """Base class. Messages never contain secrets."""


class AuthError(FetchError):
    """401/402/403: bad key, or the plan does not include the endpoint."""


class RateLimited(FetchError):
    """429 after honouring Retry-After within the configured cap."""


class SchemaError(FetchError):
    """The response arrived but is not in the documented shape."""


@dataclass
class Response:
    text: str
    url: str
    retrieved_at: dt.datetime

    def json(self):
        try:
            return json.loads(self.text)
        except json.JSONDecodeError as exc:
            raise SchemaError(f"expected JSON, got {self.text[:40]!r}") from exc


def _error_code(body: str) -> str:
    try:
        payload = json.loads(body)
        err = payload.get("error")
        code = err.get("code", "") if isinstance(err, dict) else err or payload.get("code") or ""
    except (ValueError, AttributeError):
        return ""
    return f" {str(code)[:80]}" if code else ""


def _check(status: int, body: str) -> None:
    if status in (401, 402, 403):
        raise AuthError(f"HTTP {status}{_error_code(body)}")
    if status == 429:
        raise RateLimited(f"HTTP 429 rate limited{_error_code(body)}")
    if status >= 300:
        raise FetchError(f"HTTP {status}{_error_code(body)}")


class LiveTransport:
    kind = "live"

    def __init__(self, timeout_s=20, retries=2, backoff_s=1.5, max_retry_after_s=15, session=None, sleep=time.sleep):
        self.timeout, self.retries, self.backoff, self.cap = timeout_s, retries, backoff_s, max_retry_after_s
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", "ophanim-trades/1.0 (macro research pipeline)")
        self.sleep = sleep

    def get(self, url: str, params: dict | None = None, headers: dict | None = None,
            secrets: dict | None = None) -> Response:
        """`secrets` are query parameters that must never reach logs, errors or the report."""
        public = f"{url}?{urlencode(params)}" if params else url
        error: FetchError = FetchError("not attempted")
        for attempt in range(self.retries + 1):
            wait = self.backoff * 2 ** attempt
            try:
                r = self.session.get(url, params={**(params or {}), **(secrets or {})}, headers=headers,
                                     timeout=self.timeout, allow_redirects=not headers)     # a redirect would forward a key sent in a header
                if r.status_code < 500:
                    _check(r.status_code, r.text)
                    r.encoding = r.encoding if "charset" in r.headers.get("Content-Type", "") else "utf-8"
                    return Response(r.text, public, dt.datetime.now(UTC))
                error = FetchError(f"HTTP {r.status_code}")
            except RateLimited as exc:
                error = exc
                try:
                    wait = max(wait, float(r.headers.get("Retry-After", 0)))
                except ValueError:
                    pass
                if wait > self.cap:
                    raise
            except requests.RequestException as exc:
                # The exception text can include the full URL with the key, so keep only the type.
                error = FetchError(f"network error ({type(exc).__name__})")
            if attempt < self.retries:
                self.sleep(wait)
        raise error


class ReplayTransport:
    """Serve responses from a directory with a manifest.json. Used for snapshots and CI fixtures."""

    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))
        self.kind = self.manifest["kind"]              # captured | synthetic
        self.as_of = parse_utc(self.manifest["as_of"])

    def get(self, url, params=None, headers=None, secrets=None) -> Response:
        public = f"{url}?{urlencode(params)}" if params else url
        for route in self.manifest["routes"]:
            if route["match"] in public:
                body = (self.dir / route["file"]).read_text(encoding="utf-8") if route.get("file") else route.get("body", "")
                _check(route.get("status", 200), body)
                return Response(body, public, parse_utc(route.get("retrieved_at", self.manifest["as_of"])))
        raise FetchError("not captured in this dataset")
