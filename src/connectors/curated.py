"""Desk ledger: hand-checked records with a link and retrieval time for every value."""
from __future__ import annotations

import json

from ..models import Bundle, Estimate, EventRecord, Health, PressLevel, Sourced, SpeakerItem
from ..timeutil import parse_utc
from .base import Context


def _sourced(row: dict) -> Sourced:
    return Sourced(row["text"], row["source"], row["url"], parse_utc(row["retrieved_at"]))


def fetch(ctx: Context) -> Bundle:
    out = Bundle()
    if not ctx.curated_path or not ctx.curated_path.exists():
        out.health.append(Health("Desk ledger", "SKIPPED", "No ledger file"))
        return out
    data = json.loads(ctx.curated_path.read_text(encoding="utf-8"))

    def inside(row, field="time_utc"):
        return ctx.start <= parse_utc(row[field]).date() <= ctx.end

    for row in filter(inside, data.get("records", [])):
        if row["key"] not in ctx.settings.cfg["events"]:
            out.schema_issues.append(f"Desk ledger: unknown event key {row['key']}")
            continue
        out.records.append(EventRecord(row["key"], parse_utc(row["time_utc"]), row["source"], row["source_class"], row["url"],
                                       parse_utc(row["retrieved_at"]), dict(row["fields"]), row.get("note", "")))
    out.estimates = [Estimate(r["key"], parse_utc(r["time_utc"]), r["house"], r["value"], r["source"])
                     for r in filter(inside, data.get("estimates", []))]
    out.reactions = [(r["key"], parse_utc(r["time_utc"]), _sourced(r)) for r in filter(inside, data.get("reactions", []))]
    out.market_implied = [(r["key"], parse_utc(r["time_utc"]), _sourced(r)) for r in filter(inside, data.get("market_implied", []))]
    out.speakers = [SpeakerItem(parse_utc(r["time_utc"]), r["bank"], r["speaker"], r["text"], r["stance"], r["source"],
                                parse_utc(r["retrieved_at"]), r["url"]) for r in filter(inside, data.get("speakers", []))]
    out.market_notes = [(parse_utc(r["time_utc"]), _sourced(r)) for r in filter(inside, data.get("market_notes", []))]
    # Price levels go stale quickly, so they are dropped after three days.
    out.press_levels = [PressLevel(r["instrument"], r["label"], r["value"], r["source"], r["url"], parse_utc(r["retrieved_at"]))
                        for r in data.get("press_levels", []) if abs((ctx.as_of - parse_utc(r["retrieved_at"])).days) <= 3]
    updated = parse_utc(data["updated_at"])
    age = (ctx.as_of - updated).days
    out.health.append(Health("Desk ledger", "OK" if out.records else "PARTIAL",
                             f"{len(out.records)} records in window" + (f"; last updated {age} days ago" if age > 0 else ""),
                             len(out.records), updated))
    return out
