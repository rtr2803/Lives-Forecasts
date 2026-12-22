"""Turn vendor strings and names into canonical values."""
from __future__ import annotations

import datetime as dt
import re

_NUM = re.compile(r"^([+-]?)\$?([+-]?)(\d[\d,]*\.?\d*|\.\d+)\s*(%|bp|bps|k|m|b|t|bcf)?$", re.I)
_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_MULT = {"k": 1e3, "m": 1e6, "b": 1e9, "t": 1e12}


def parse_number(raw, unit: str = "") -> float | None:
    """Parse '4.3%', '190K', '-0.9M', '1,234' or a bare number into the event's unit.

    Returns None for anything missing or unreadable. Never guesses.
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value, suffix = float(raw), ""
    else:
        text = str(raw).strip().replace("\u2212", "-").replace("\u2013", "-").replace("\u00a0", "")
        match = _NUM.match(text)
        if not match:
            return None
        value = float(match.group(3).replace(",", ""))
        if "-" in (match.group(1), match.group(2)):
            value = -value
        suffix = (match.group(4) or "").lower()
    if value != value or value in (float("inf"), float("-inf")):
        return None
    if unit in ("K", "M"):
        base = _MULT[unit.lower()]
        if suffix in _MULT:
            return value * _MULT[suffix] / base
        if suffix:
            return None                       # e.g. a percentage where a count was expected
        # Some vendors send whole persons with no suffix (175000 rather than 175K).
        return value / base if abs(value) >= 10_000 else value
    if unit == "%" and suffix not in ("", "%"):
        return None
    if unit == "" and suffix:
        return None
    return value


def clean_name(name: str) -> str:
    """'US Core CPI MoM (Nov)' -> 'core cpi mom'."""
    text = re.sub(r"\s+", " ", name.strip().lower())
    text = re.sub(r"\((mom|yoy|qoq|m/m|y/y|q/q)\)", r" \1 ", text)          # some vendors put the measure in brackets
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"^(us|u\.s\.|united states|eurozone|euro area|ez|eu)\s+", "", text)
    text = re.sub(rf"\s+(({_MONTHS})(/\d+)?|q[1-4])$", "", text.strip())
    text = re.sub(r"\bnon farm\b", "nonfarm", text)
    return re.sub(r"\s+", " ", text).strip()


class EventMatcher:
    CCY = {"US": "USD", "USD": "USD", "EU": "EUR", "EMU": "EUR", "EUR": "EUR", "EA": "EUR", "XM": "EUR"}

    def __init__(self, events: dict):
        self.events = events
        self._rules = [(k, e["ccy"], [re.compile(p) for p in e.get("match", [])]) for k, e in events.items()]

    def match(self, name: str, country: str) -> str | None:
        ccy = self.CCY.get(country.upper())
        text = clean_name(name)
        return next((k for k, c, pats in self._rules if c == ccy and any(p.match(text) for p in pats)), None)


def format_value(value: float | None, event: dict) -> str | None:
    if value is None:
        return None
    decimals = event.get("decimals", 1)
    rounded = round(value, decimals) + 0.0           # drops negative zero
    sign = "+" if event.get("signed") else ""
    return f"{rounded:{sign},.{decimals}f}{event.get('unit', '')}"


def shift_month(day: dt.date, months: int) -> dt.date:
    index = day.year * 12 + day.month - 1 + months
    return dt.date(index // 12, index % 12 + 1, 1)


def reference_date(event: dict, when: dt.datetime) -> dt.date | None:
    """First day of the reference month, or the week-ending Saturday for weekly data."""
    rule = event.get("period", "none")
    day = when.date()
    if rule.startswith("month-"):
        return shift_month(day, -int(rule[6:]))
    if rule == "week":
        return day - dt.timedelta(days=(day.weekday() - 5) % 7 or 7)
    if rule.startswith("quarter-"):
        start = dt.date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
        return shift_month(start, -3 * int(rule[8:]))
    return None


def period_label(event: dict, when: dt.datetime) -> str:
    ref = reference_date(event, when)
    if ref is None:
        return ""
    if event["period"] == "week":
        return f"wk {ref:%d %b}"
    if event["period"].startswith("quarter"):
        return f"Q{(ref.month - 1) // 3 + 1} {ref.year}"
    return f"{ref:%b %Y}"
