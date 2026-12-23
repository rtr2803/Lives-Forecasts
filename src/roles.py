"""Choose which daily series stands for each market, so the model never depends on one vendor.

Traded prices come first. The FRED series are the fallback, and some of those are only proxies.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .models import Series
from .timeutil import NEW_YORK

MIN_POINTS = 25
MAX_LAG_DAYS = 5


@dataclass(frozen=True)
class Choice:
    id: str
    label: str                   # chart and audit label
    short: str                   # column label
    fmt: str = "{:.2f}"
    traded: bool = True          # False for a proxy: no price level may be taken from it
    noon: bool = False           # sampled at noon New York, so it misses afternoon releases


ROLES: dict[str, tuple[Choice, ...]] = {
    "usd": (Choice("LSE_DXY", "DXY computed from six FX rates", "DXY"),
            Choice("YAHOO_DXY", "US Dollar Index (Yahoo Finance)", "DXY"),
            Choice("DTWEXBGS", "Broad USD index (proxy)", "Broad USD", traded=False, noon=True)),
    "eur": (Choice("LSE_EURUSD", "EUR/USD daily close", "EUR/USD", "{:.4f}"),
            Choice("YAHOO_EURUSD", "EUR/USD (Yahoo Finance)", "EUR/USD", "{:.4f}"),
            Choice("DEXUSEU", "EUR/USD noon fix", "EUR/USD", "{:.4f}", noon=True)),
    "ndx": (Choice("LSE_NDX", "Nasdaq 100 close", "Nasdaq 100", "{:,.0f}"),
            Choice("YAHOO_NDX", "Nasdaq 100 (Yahoo Finance)", "Nasdaq 100", "{:,.0f}"),
            Choice("NASDAQ100", "Nasdaq 100 close", "Nasdaq 100", "{:,.0f}")),
    "gold": (Choice("LSE_XAU", "XAU/USD spot daily close", "XAU/USD", "{:,.1f}"),
             Choice("YAHOO_XAU", "Gold futures (Yahoo Finance)", "Gold", "{:,.1f}"),
             Choice("NASDAQQGLDI", "Gold proxy index", "Gold proxy", "{:,.1f}", traded=False)),
    "vix": (Choice("LSE_VIX", "VIX", "VIX"), Choice("YAHOO_VIX", "VIX (Yahoo Finance)", "VIX"), Choice("VIXCLS", "VIX", "VIX")),
    "y2": (Choice("DGS2", "2Y Treasury yield", "2Y yield"), Choice("LSE_US2Y", "2Y Treasury yield", "2Y yield")),
    "real": (Choice("DFII10", "10Y real yield", "10Y real"),),
}
OF_INSTRUMENT = {"DXY": "usd", "EURUSD": "eur", "NDX": "ndx", "XAU": "gold"}


def pick(series: dict[str, Series], role: str) -> tuple[Choice, Series | None]:
    """First choice with enough history that is not clearly older than an alternative."""
    options = [(c, series[c.id]) for c in ROLES[role] if c.id in series and series[c.id].points]
    if not options:
        return ROLES[role][-1], None
    newest = max(s.last[0] for _, s in options)
    usable = [(c, s) for c, s in options if len(s.points) >= MIN_POINTS and (newest - s.last[0]).days <= MAX_LAG_DAYS]
    return (usable or options)[0]


def covering(series: dict[str, Series], role: str, day: dt.date) -> tuple[Choice, Series, int] | None:
    """First choice holding both `day` and the observation before it, with that day's position."""
    for choice in ROLES[role]:
        data = series.get(choice.id)
        index = next((i for i, p in enumerate(data.points) if p[0] == day), 0) if data else 0
        if index:
            return choice, data, index
    return None


def trade_day(when: dt.datetime) -> dt.date:
    """FX and metals roll at 17:00 New York."""
    local = when.astimezone(NEW_YORK)
    return local.date() + dt.timedelta(days=local.hour >= 17)


def open_day(market: str, when: dt.datetime) -> dt.date:
    """First date whose session is not finished. Cash indices stop at 16:15 New York."""
    local = when.astimezone(NEW_YORK)
    return local.date() + dt.timedelta(days=local.time() >= dt.time(16, 15)) if market == "indices" else trade_day(when)
