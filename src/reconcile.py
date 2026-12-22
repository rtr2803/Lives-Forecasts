"""Merge records from every source into one event, log disagreements and track revisions."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .models import FIELDS, Bundle, DataPoint, EventRecord, MacroEvent, Series
from .normalize import format_value, period_label, reference_date, shift_month
from .timeutil import NEW_YORK

SAME_EVENT = dt.timedelta(days=4)


@dataclass
class Conflict:
    event: str
    field: str
    used: str
    used_source: str
    others: str


def _cluster(records: list[EventRecord]) -> list[list[EventRecord]]:
    groups: list[list[EventRecord]] = []
    for record in sorted(records, key=lambda r: (r.key, r.time)):
        if groups and groups[-1][0].key == record.key and record.time - groups[-1][0].time <= SAME_EVENT:
            groups[-1].append(record)
        else:
            groups.append([record])
    return groups


def fred_value(series: Series | None, transform: str, ref: dt.date, step: int = 0) -> float | None:
    """Value of a print recomputed from the current FRED vintage. step=-1 is the prior period."""
    if series is None:
        return None
    data = dict(series.points)
    if transform == "level_k":                        # weekly claims
        value = data.get(ref + dt.timedelta(days=7 * step))
        return None if value is None else value / 1000
    here = data.get(shift_month(ref, step))
    if here is None:
        return None
    if transform == "level":
        return here
    if transform == "level_m":
        return here / 1000
    base = data.get(shift_month(ref, step - (12 if transform == "yoy" else 1)))
    if base is None:
        return None
    return here - base if transform == "diff" else (here / base - 1) * 100


def reconcile(bundle: Bundle, cfg: dict, as_of: dt.datetime) -> tuple[list[MacroEvent], list[Conflict]]:
    rank, events, conflicts = cfg["source_priority"], [], []
    for group in _cluster(bundle.records):
        spec = cfg["events"][group[0].key]
        ordered = sorted(group, key=lambda r: rank[r.source_class])        # stable: keeps connector order
        lead = ordered[0]
        event = MacroEvent(lead.key, lead.time, lead.source, period_label(spec, lead.time))
        label = f"{spec['name']} {event.period}".strip()
        event.listed_by = list(dict.fromkeys(r.source for r in ordered))
        event.notes = list(dict.fromkeys(r.note for r in ordered if r.note))
        late = {f"{r.time:%d %b %H:%MZ} ({r.source})" for r in ordered if abs(r.time - lead.time) > dt.timedelta(minutes=30)}
        if late:
            conflicts.append(Conflict(label, "release time", f"{lead.time:%d %b %H:%MZ}", lead.source, "; ".join(sorted(late))))
        for name in FIELDS:
            found = [r for r in ordered if name in r.fields and not (name == "forecast" and r.source_class == "official")]
            if not found:
                continue
            top = found[0]
            setattr(event, name, DataPoint(top.fields[name], top.source, top.url, top.retrieved_at, top.source_class))
            tolerance = 0.5 * 10 ** -spec.get("decimals", 1)
            differs = [r for r in found[1:] if abs(r.fields[name] - top.fields[name]) >= tolerance]
            if name == "previous":                   # an older vintage of the prior print is a revision, not a conflict
                first = next((r.fields["previous_first"] for r in ordered if "previous_first" in r.fields), None)
                differs = [r for r in differs if first is None or abs(r.fields[name] - first) >= tolerance]
            if differs and name != "previous_first":
                conflicts.append(Conflict(label, {"forecast": "consensus"}.get(name, name), format_value(top.fields[name], spec), top.source,
                                          "; ".join(f"{format_value(r.fields[name], spec)} ({r.source})" for r in differs)))
            if name == "actual":
                event.verified_by = list(dict.fromkeys(r.source for r in found[1:] if r not in differs))
        if event.time > as_of:
            event.actual = None                      # a print cannot exist before its release
        _apply_fred(event, spec, bundle.series, as_of, label, conflicts)
        events.append(event)
    _attach(events, bundle)
    events.sort(key=lambda e: e.time)
    _carry_forward(events, cfg["events"])
    return sorted(events, key=lambda e: (e.time, -cfg["events"][e.key]["weight"])), conflicts


def _apply_fred(event, spec, series, as_of, label, conflicts):
    if "fred" not in spec:
        return
    sid, transform = spec["fred"]
    ref, data = reference_date(spec, event.time), series.get(sid)
    if ref is None or data is None:
        return
    decimals = spec.get("decimals", 1)

    def point(value):
        return DataPoint(round(value, decimals), data.source, data.url, data.retrieved_at, "derived", True)

    now, before = fred_value(data, transform, ref), fred_value(data, transform, ref, -1)
    if event.time <= as_of and now is not None:
        if event.actual is None:
            event.actual = point(now)
        elif round(now, decimals) == round(event.actual.value, decimals):
            event.verified_by.append(data.source)
        else:
            conflicts.append(Conflict(label, "actual", format_value(event.actual.value, spec), event.actual.source,
                                      f"{format_value(now, spec)} ({data.source}, current vintage)"))
    if before is None:
        return
    if event.previous is None:
        event.previous = point(before)
    elif round(before, decimals) != round(event.previous.value, decimals):
        event.previous_first = event.previous_first or event.previous
        event.previous = point(before)


def _carry_forward(events, specs):
    """Last month's sourced actual is this month's previous when no source restates it."""
    latest: dict[str, MacroEvent] = {}
    for event in events:
        before = latest.get(event.key)
        if event.previous is None and before and before.actual:
            here, there = reference_date(specs[event.key], event.time), reference_date(specs[event.key], before.time)
            if here and there and there == (here - dt.timedelta(days=7) if specs[event.key]["period"] == "week" else shift_month(here, -1)):
                event.previous = before.actual
        latest[event.key] = event


def _attach(events, bundle):
    def find(key, when):
        return next((e for e in events if e.key == key and abs(e.time - when) <= SAME_EVENT), None)
    for estimate in bundle.estimates:
        if event := find(estimate.key, estimate.time):
            event.estimates.append(estimate)
    for key, when, item in bundle.reactions:
        if event := find(key, when):
            event.reaction = item
    for key, when, item in bundle.market_implied:
        if event := find(key, when):
            event.market_implied = item


# Series sampled at noon New York cannot show the reaction to an afternoon release.
REACTION_COLUMNS = [("NDX", "NASDAQ100", "pct", False), ("2Y", "DGS2", "bp", False), ("EUR/USD", "DEXUSEU", "pct", True),
                    ("USD idx", "DTWEXBGS", "pct", True), ("Gold px", "NASDAQQGLDI", "pct", False)]


def session_moves(event: MacroEvent, series: dict[str, Series]) -> dict[str, float | None]:
    local = event.time.astimezone(NEW_YORK)
    moves: dict[str, float | None] = {}
    for label, sid, mode, noon in REACTION_COLUMNS:
        data = series.get(sid)
        index = next((i for i, p in enumerate(data.points) if p[0] == local.date()), 0) if data else 0
        if not index or (noon and local.hour >= 12):
            moves[label] = None
            continue
        now, before = data.points[index][1], data.points[index - 1][1]
        moves[label] = (now - before) * 100 if mode == "bp" else (now / before - 1) * 100
    return moves
