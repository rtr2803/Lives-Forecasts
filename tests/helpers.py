import datetime as dt
import json

from src.config import ROOT, load_settings
from src.connectors.base import Context
from src.timeutil import UTC
from src.transport import FetchError, Response, _check

AS_OF = dt.datetime(2026, 12, 22, 21, 42, tzinfo=UTC)
SNAPSHOT = ROOT / "snapshots" / "2026-12-22"
FIXTURE = ROOT / "fixtures" / "synthetic"


class FakeTransport:
    """Maps a URL fragment to (status, body). Bodies that are not text are sent as JSON."""
    kind = "live"

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, params=None, headers=None, secrets=None):
        self.calls.append((url, params, headers, secrets))
        target = url + "?" + "&".join(f"{k}={v}" for k, v in (params or {}).items())
        for fragment, (status, body) in self.routes.items():
            if fragment in target:
                text = body if isinstance(body, str) else json.dumps(body)
                _check(status, text)
                return Response(text, url, AS_OF)
        raise FetchError("network error (ConnectionError)")


def context(routes=None, env=None, **kwargs):
    return Context(load_settings(env=env or {}), FakeTransport(routes or {}), AS_OF, **kwargs)
