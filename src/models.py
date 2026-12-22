"""Plain data containers shared by every stage."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

NA = "N/A (Unverified)"
FIELDS = ("actual", "forecast", "previous", "previous_first")


@dataclass(frozen=True)
class DataPoint:
    """One number and where it came from. There is no DataPoint without a source."""
    value: float
    source: str
    url: str
    retrieved_at: dt.datetime
    source_class: str = "aggregator"
    derived: bool = False


@dataclass
class EventRecord:
    """What one source says about one event."""
    key: str
    time: dt.datetime
    source: str
    source_class: str
    url: str
    retrieved_at: dt.datetime
    fields: dict[str, float]
    note: str = ""


@dataclass
class Sourced:
    text: str
    source: str
    url: str
    retrieved_at: dt.datetime


@dataclass
class Estimate:
    key: str
    time: dt.datetime
    house: str
    value: float
    source: str


@dataclass
class MacroEvent:
    """Reconciled view of an event across all sources."""
    key: str
    time: dt.datetime
    time_source: str
    period: str
    actual: DataPoint | None = None
    forecast: DataPoint | None = None
    previous: DataPoint | None = None
    previous_first: DataPoint | None = None
    verified_by: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    estimates: list[Estimate] = field(default_factory=list)
    reaction: Sourced | None = None
    market_implied: Sourced | None = None
    listed_by: list[str] = field(default_factory=list)


@dataclass
class Series:
    id: str
    points: list[tuple[dt.date, float]]
    source: str
    url: str
    retrieved_at: dt.datetime
    partial: bool = False        # True when the last point is a session still trading

    @property
    def last(self) -> tuple[dt.date, float]:
        return self.points[-1]

    def until(self, day: dt.date) -> Series:
        return Series(self.id, [p for p in self.points if p[0] <= day], self.source, self.url, self.retrieved_at, self.partial and self.last[0] <= day)


@dataclass
class Quote:
    instrument: str
    symbol: str
    price: float
    source: str
    retrieved_at: dt.datetime
    as_of: dt.datetime | None = None
    levels: dict[str, float] = field(default_factory=dict)


@dataclass
class SpeakerItem:
    time: dt.datetime
    bank: str
    speaker: str
    text: str
    stance: str
    source: str
    retrieved_at: dt.datetime
    url: str = ""


@dataclass
class Headline:
    time: dt.datetime
    title: str
    source: str
    url: str
    retrieved_at: dt.datetime


@dataclass
class PressLevel:
    instrument: str
    label: str
    value: str
    source: str
    url: str
    retrieved_at: dt.datetime


@dataclass
class Reading:
    """Market context shown beside the model. It is not an input to the bias score."""
    group: str
    label: str
    value: str
    change: str
    meaning: str
    source: str
    url: str
    as_of: dt.date
    retrieved_at: dt.datetime


@dataclass
class Health:
    connector: str
    status: str            # OK | PARTIAL | SKIPPED | FAILED
    detail: str
    records: int = 0
    retrieved_at: dt.datetime | None = None


@dataclass
class Bundle:
    """Everything the connectors returned, before reconciliation."""
    records: list[EventRecord] = field(default_factory=list)
    series: dict[str, Series] = field(default_factory=dict)
    quotes: dict[str, Quote] = field(default_factory=dict)
    speakers: list[SpeakerItem] = field(default_factory=list)
    headlines: list[Headline] = field(default_factory=list)
    estimates: list[Estimate] = field(default_factory=list)
    reactions: list[tuple[str, dt.datetime, Sourced]] = field(default_factory=list)
    market_implied: list[tuple[str, dt.datetime, Sourced]] = field(default_factory=list)
    press_levels: list[PressLevel] = field(default_factory=list)
    market_notes: list[tuple[dt.datetime, Sourced]] = field(default_factory=list)
    readings: list[Reading] = field(default_factory=list)
    health: list[Health] = field(default_factory=list)
    schema_issues: list[str] = field(default_factory=list)

    def merge(self, other: Bundle) -> None:
        for name in ("records", "speakers", "headlines", "estimates", "reactions", "market_implied",
                     "press_levels", "market_notes", "readings", "health", "schema_issues"):
            getattr(self, name).extend(getattr(other, name))
        self.series.update(other.series)
        for key, quote in other.quotes.items():
            self.quotes.setdefault(key, quote)
