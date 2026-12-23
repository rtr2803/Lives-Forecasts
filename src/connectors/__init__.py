"""Connector registry. Each connector is independent: one failing never stops the others."""
from __future__ import annotations

import logging

from ..models import Bundle, Health
from . import curated, financialjuice, finnhub, fmp, forexfactory, fred, lse, rss, yahoo
from .base import Context

log = logging.getLogger("ophanim")

REGISTRY = [
    ("FinancialJuice", "financialjuice", financialjuice.fetch),
    ("London Strategic Edge", "lse", lse.fetch),
    ("FRED", "fred", fred.fetch),
    ("Finnhub", "finnhub", finnhub.fetch),
    ("FMP", "fmp", fmp.fetch),
    ("Yahoo Finance", "yahoo", yahoo.fetch),
    ("Forex Factory weekly", "forexfactory", forexfactory.fetch),
    ("RSS feeds", "rss", rss.fetch),
    ("Desk ledger", None, curated.fetch),
]


def collect(ctx: Context) -> Bundle:
    bundle = Bundle()
    for name, section, fetch in REGISTRY:
        if section and not ctx.section(section).get("enabled", True):
            bundle.health.append(Health(name, "SKIPPED", "Disabled in config"))
            continue
        try:
            bundle.merge(fetch(ctx))
        except Exception as exc:                     # fail-safe boundary: record it and carry on
            log.warning("%s failed: %s", name, type(exc).__name__)
            bundle.health.append(Health(name, "FAILED", f"{type(exc).__name__}: {ctx.redact(str(exc))[:140]}"))
    return bundle
