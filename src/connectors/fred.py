"""FRED: official macro series and Treasury yields.

Uses the JSON API when FRED_API_KEY is set, otherwise the public CSV download. The CSV endpoint
honours `cosd` only for single-series requests, so series are always fetched one at a time.
"""
from __future__ import annotations

import csv
import datetime as dt
import io

from ..models import Bundle, Health, Series
from ..transport import FetchError, SchemaError
from .base import Context


def parse_csv(text: str, series_id: str) -> list[tuple[dt.date, float]]:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows[0]) != 2 or rows[0][1].strip() != series_id:
        raise SchemaError(f"{series_id}: unexpected CSV header")
    return _points((r for r in rows[1:] if len(r) == 2), series_id)


def parse_api(payload: dict, series_id: str) -> list[tuple[dt.date, float]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("observations"), list):
        raise SchemaError(f"{series_id}: 'observations' missing")
    return _points(((o.get("date", ""), o.get("value", ".")) for o in payload["observations"]), series_id)


def _points(rows, series_id):
    points = []
    for day, value in rows:
        if value.strip() in ("", "."):
            continue                                 # holiday or not yet published
        try:
            points.append((dt.date.fromisoformat(day), float(value)))
        except ValueError as exc:
            raise SchemaError(f"{series_id}: bad row {day!r}") from exc
    if not points:
        raise SchemaError(f"{series_id}: no observations")
    return sorted(points)


def fetch(ctx: Context) -> Bundle:
    out, cfg = Bundle(), ctx.section("fred")
    wanted = list(ctx.settings.cfg["fred_series"]["market"]) + ctx.settings.cfg["fred_series"]["macro"]
    key = ctx.settings.secret("FRED_API_KEY")
    start = ctx.as_of.date() - dt.timedelta(days=cfg.get("history_days", 150))
    failed, used_csv, dead = [], False, 0
    for sid in wanted:
        since = (start - dt.timedelta(days=300) if sid in ctx.settings.cfg["fred_series"]["macro"] else start).isoformat()
        points = response = None
        errors = []
        if key:
            try:
                response = ctx.transport.get(cfg["api_url"], {"series_id": sid, "observation_start": since, "file_type": "json"},
                                             secrets={"api_key": key})
                points = parse_api(response.json(), sid)
            except FetchError as exc:
                errors.append(exc)
        if points is None:
            try:
                response = ctx.transport.get(cfg["csv_url"], {"id": sid, "cosd": since})
                points, used_csv = parse_csv(response.text, sid), True
            except FetchError as exc:
                errors.append(exc)
        if points is None:
            failed.append(sid)
            out.schema_issues += [f"FRED {e}" for e in errors if isinstance(e, SchemaError)]
            dead += 1
            if dead >= 3 and not out.series:         # host unreachable: do not burn minutes on retries
                failed = wanted
                break
            continue
        out.series[sid] = Series(sid, [p for p in points if p[0] <= ctx.as_of.date()], f"FRED:{sid}",
                                 f"https://fred.stlouisfed.org/series/{sid}", response.retrieved_at)
    got = len(out.series)
    route = "public CSV, no key" if used_csv and not key else "CSV fallback" if used_csv else "JSON API"
    detail = f"{got}/{len(wanted)} series via {route}" if got else "No series reachable"
    if failed and got:
        detail += "; missing " + ", ".join(failed[:6])
    out.health.append(Health("FRED", "OK" if not failed else "PARTIAL" if got else "FAILED", detail, got,
                             max((s.retrieved_at for s in out.series.values()), default=None)))
    return out
