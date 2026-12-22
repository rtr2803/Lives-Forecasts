"""Public RSS: Fed, ECB and FinancialJuice headlines.

FinancialJuice posts prints as 'NAME Actual X (Forecast Y, Previous Z)'. Those are parsed into
event records as well, so a keyless run can still pick up fresh actuals.
"""
from __future__ import annotations

import datetime as dt
import re
from email.utils import parsedate_to_datetime

from defusedxml import ElementTree

from ..models import Bundle, Headline, Health, SpeakerItem
from ..timeutil import UTC
from ..transport import FetchError, SchemaError
from .base import Context

PRINT = re.compile(r"^(?P<name>.+?) Actual (?P<actual>\S+) \(Forecast (?P<forecast>\S+?), Previous (?P<previous>\S+?)(?:, Revised (?P<revised>\S+?))?\)$")


def parse_feed(text: str) -> list[dict]:
    try:
        root = ElementTree.fromstring(text.strip().encode("utf-8"))
    except Exception as exc:
        raise SchemaError("RSS: not valid XML") from exc
    items = []
    for node in root.iter("item"):
        title = " ".join((node.findtext("title") or "").split())
        try:
            when = parsedate_to_datetime((node.findtext("pubDate") or "").strip())
        except (TypeError, ValueError):
            continue                                 # an undated headline cannot be placed on a timeline
        if title:
            when = when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)
            items.append({"title": title, "url": (node.findtext("link") or "").strip(), "time": when})
    return items


def fetch(ctx: Context) -> Bundle:
    out, cfg = Bundle(), ctx.section("rss")
    words = re.compile(r"\b(" + "|".join(map(re.escape, cfg["keywords"])) + r")s?\b", re.I)
    good, notes, latest = 0, [], None
    for feed in cfg["feeds"]:
        try:
            response = ctx.transport.get(feed["url"])
            items = parse_feed(response.text)
        except FetchError as exc:
            notes.append(f"{feed['name']}: {exc}")
            out.schema_issues += [f"{feed['name']} {exc}"] if isinstance(exc, SchemaError) else []
            continue
        good, latest = good + 1, response.retrieved_at
        for item in items:
            if not ctx.start <= item["time"].date() <= ctx.as_of.date():
                continue
            title = item["title"].removeprefix("FinancialJuice: ")
            found = PRINT.match(title)
            if found:
                country = "EU" if re.match(r"(euro|ez|eu)", title, re.I) else "US" if title.startswith("US ") else ""
                revised = found["revised"]
                raw = {"actual": found["actual"], "forecast": found["forecast"], "previous": revised or found["previous"]}
                if revised:
                    raw["previous_first"] = found["previous"]
                record = ctx.record(found["name"], country, item["time"].replace(second=0), feed["tag"], "wire", item["url"],
                                    response.retrieved_at, **raw)
                if record:
                    record.time -= dt.timedelta(minutes=record.time.minute % 5)   # posted seconds after the release
                    out.records.append(record)
            if feed.get("speeches"):
                name, _, topic = title.partition(", ")
                out.speakers.append(SpeakerItem(item["time"], feed["speeches"], name, topic or title, "Unscored", feed["tag"], response.retrieved_at,
                                                item["url"]))
            elif words.search(title):
                out.headlines.append(Headline(item["time"], title, feed["tag"], item["url"], response.retrieved_at))
    total = len(cfg["feeds"])
    status = "OK" if good == total else "PARTIAL" if good else "FAILED"
    out.health.append(Health("RSS feeds", status, f"{good}/{total} feeds" + ("; " + "; ".join(notes) if notes else ""),
                             len(out.headlines) + len(out.speakers), latest))
    return out
