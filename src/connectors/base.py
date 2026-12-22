from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings
from ..models import EventRecord
from ..normalize import EventMatcher, parse_number


@dataclass
class Context:
    settings: Settings
    transport: object
    as_of: dt.datetime
    curated_path: Path | None = None
    ws_factory: object = None
    matcher: EventMatcher = field(init=False)

    def __post_init__(self):
        self.matcher = EventMatcher(self.settings.cfg["events"])

    def section(self, name: str) -> dict:
        return self.settings.cfg["connectors"].get(name, {})

    @property
    def start(self) -> dt.date:
        return self.as_of.date() - dt.timedelta(days=self.settings.cfg["window"]["lookback_days"])

    @property
    def end(self) -> dt.date:
        return self.as_of.date() + dt.timedelta(days=self.settings.cfg["window"]["lookahead_days"])

    def redact(self, text: str) -> str:
        for name, value in self.settings.env.items():
            if "KEY" in name and value:
                text = text.replace(value, "***")
        return text

    def record(self, name, country, when, source, source_class, url, retrieved_at, **raw) -> EventRecord | None:
        """Build a canonical record, or None when the event is not in the taxonomy."""
        key = self.matcher.match(name, country)
        if not key:
            return None
        unit = self.settings.cfg["events"][key].get("unit", "")
        values = {k: parse_number(v, unit) for k, v in raw.items()}
        return EventRecord(key, when, source, source_class, url, retrieved_at,
                           {k: v for k, v in values.items() if v is not None})
