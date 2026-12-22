"""Factor inputs and correlation regimes, computed only from sourced series."""
from __future__ import annotations

import datetime as dt
import math
import statistics
from dataclasses import dataclass

from ..models import MacroEvent, Series
from ..roles import pick


@dataclass
class Factor:
    key: str
    label: str
    value: float | None          # scaled to [-1, +1]; None when inputs are missing
    detail: str
    source: str = ""
    as_of: dt.date | None = None


def clip(value: float, limit: float = 1.0) -> float:
    return max(-limit, min(limit, value))


def changes(points: list[tuple[dt.date, float]], pct: bool) -> list[float]:
    return [(b / a - 1) * 100 if pct else b - a for (_, a), (_, b) in zip(points, points[1:])]


def trend(series: Series | None, pct: bool, lookback: int) -> tuple[float, float] | None:
    """(last value against its lookback average, the same in random-walk standard deviations).

    Comparing with an average keeps one extreme day at the start of the window from setting the trend.
    """
    if series is None or len(series.points) < lookback + 5:
        return None
    window = series.points[-60:]
    sd = statistics.pstdev(changes(window, pct))
    mean, last = statistics.fmean(v for _, v in series.points[-lookback:]), series.points[-1][1]
    move = (last / mean - 1) * 100 if pct else last - mean
    n = lookback
    return (move, move / (sd * math.sqrt((n - 1) * (2 * n - 1) / (6 * n)))) if sd else (move, 0.0)


MARKET = {"y2": ("{} yield", False), "real": ("{} yield", False), "usd": ("{} trend", True),          # role: (label, percent moves?)
          "eur": ("{} trend", True), "ndx": ("{} trend", True), "gold": ("{} trend", True)}


def surprise_units(event: MacroEvent, spec: dict) -> float | None:
    """Actual minus consensus in 'typical surprise' units. Positive is hawkish or strong."""
    if event.actual is None or event.forecast is None or not spec.get("numeric", True):
        return None
    gap = round(event.actual.value - event.forecast.value, spec.get("decimals", 1) + 1)
    return spec["hot"] * gap / spec["scale"] + 0.0


def estimate_gap(event: MacroEvent) -> float | None:
    if event.forecast is None or not event.estimates:
        return None
    return statistics.fmean(e.value for e in event.estimates) - event.forecast.value


def build_factors(events: list[MacroEvent], series: dict[str, Series], cfg: dict, as_of: dt.datetime) -> dict[str, Factor]:
    bias, specs, out = cfg["bias"], cfg["events"], {}
    n = bias["lookback_obs"]

    total = weight_sum = count = 0
    for event in events:
        spec = specs[event.key]
        units = surprise_units(event, spec) if event.time <= as_of and spec["ccy"] == "USD" else None
        if units is None:
            continue
        age = (as_of - event.time).total_seconds() / 86400
        weight = spec["weight"] * 0.5 ** (age / bias["surprise_half_life_days"])
        total, weight_sum, count = total + weight * clip(units, 2) / 2, weight_sum + weight, count + 1
    out["surprise"] = Factor("surprise", "US data surprise", total / weight_sum if weight_sum else None,
                             f"{count} prints, half-life {bias['surprise_half_life_days']}d", "Scorecard", as_of.date())

    skews = []
    for event in events:
        spec, gap = specs[event.key], estimate_gap(event)
        near = as_of < event.time <= as_of + dt.timedelta(days=7)
        if near and gap is not None and len(event.estimates) >= 2 and spec["ccy"] == "USD":
            skews.append((spec["weight"], clip(spec["hot"] * gap / spec["scale"])))
    out["skew"] = Factor("skew", "Estimate skew (next 7d)", sum(w * s for w, s in skews) / sum(w for w, _ in skews) if skews else None,
                         f"{len(skews)} event(s) with 2+ house estimates", "Desk ledger", as_of.date())

    for key, (label, pct) in MARKET.items():
        choice, data = pick(series, key)
        label, result = label.format(choice.short.removesuffix(" yield")), trend(data, pct, n)
        if result is None:
            out[key] = Factor(key, label, None, "Source unavailable", f"FRED:{choice.id}")
            continue
        move, z = result
        text = f"{move:+.1f}%" if pct else f"{move * 100:+.0f}bp"
        out[key] = Factor(key, label, clip(z / 2), f"{text} vs {n}-day average", data.source, data.last[0])

    inputs = ((-1, pick(series, "vix")[1], False), (1, pick(series, "ndx")[1], True), (-1, series.get("BAMLH0A0HYM2"), False))
    parts = [(sign, trend(data, pct, n), data) for sign, data, pct in inputs]
    ready = [(sign * result[1], data) for sign, result, data in parts if result]
    out["risk"] = Factor("risk", "Risk appetite", clip(sum(z for z, _ in ready) / len(ready) / 2) if ready else None,
                         "VIX, NDX, HY spread: " + (f"{len(ready)}/3 usable" if ready else "none"),
                         "+".join(sorted({d.source.split(":")[0] for _, d in ready})) or "FRED", min(d.last[0] for _, d in ready) if ready else None)
    return out


def correlation(a: Series | None, b: Series | None, a_pct: bool, b_pct: bool, obs: int) -> tuple[float, int] | None:
    """Pearson correlation of daily changes on shared dates."""
    if a is None or b is None:
        return None
    da, db = dict(a.points), dict(b.points)
    days = sorted(da.keys() & db.keys())[-(obs + 1):]
    if len(days) < 21:
        return None
    x = changes([(d, da[d]) for d in days], a_pct)
    y = changes([(d, db[d]) for d in days], b_pct)
    if statistics.pstdev(x) == 0 or statistics.pstdev(y) == 0:
        return None
    return statistics.correlation(x, y), len(x)


ROWS = ("usd", "eur", "ndx", "gold")
COLS = (("usd", True), ("y2", False), ("real", False), ("vix", False), ("ndx", True))      # role, percent moves?


@dataclass
class Regimes:
    matrix: list[tuple[str, list[float | None]]]
    proxies: list[str]           # rows that stand in for a traded price
    columns: list[str]
    obs: int
    gold: str                    # inverse | usd_only | yield_only | decoupled | unknown
    gold_text: str
    equity: str                  # good_is_bad | good_is_good | mixed | unknown
    equity_text: str


def build_regimes(series: dict[str, Series], obs: int) -> Regimes:
    matrix, used = [], 0
    chosen = {role: pick(series, role) for role in {*ROWS, *(c for c, _ in COLS)}}
    for a in ROWS:
        row = []
        for b, pct in COLS:
            result = None if a == b else correlation(chosen[a][1], chosen[b][1], True, pct, obs)
            used = max(used, result[1] if result else 0)
            row.append(result[0] if result else None)
        matrix.append((chosen[a][0].short, row))
    gold_usd, gold_real, ndx_2y = matrix[3][1][0], matrix[3][1][2], matrix[2][1][1]
    if gold_usd is None or gold_real is None:
        gold, gold_text = "unknown", "Gold correlation inputs unavailable; inverse USD/yield link assumed, not confirmed."
    else:
        usd, real = gold_usd <= -0.2, gold_real <= -0.2
        gold = "inverse" if usd and real else "usd_only" if usd else "yield_only" if real else "decoupled"
        word = {"inverse": "Inverse to both USD and real yields", "usd_only": "Inverse to USD only; the real-yield link is not showing",
                "yield_only": "Inverse to real yields only; the USD link is not showing", "decoupled": "Decoupled from USD and real yields"}[gold]
        gold_text = f"Gold is {word[0].lower()}{word[1:]} (USD {gold_usd:+.2f}, 10Y real {gold_real:+.2f})."
    if ndx_2y is None:
        equity, equity_text = "unknown", "Equity/rates correlation unavailable."
    else:
        equity = "good_is_bad" if ndx_2y <= -0.2 else "good_is_good" if ndx_2y >= 0.2 else "mixed"
        word = {"good_is_bad": "Strong data hurts tech through yields", "good_is_good": "Strong data helps tech through growth",
                "mixed": "No stable equity/rates link"}[equity]
        equity_text = f"{word} (Nasdaq 100 vs 2Y yield {ndx_2y:+.2f})."
    proxies = [chosen[a][0].label for a in ROWS if not chosen[a][0].traded]
    return Regimes(matrix, proxies, [chosen[c][0].short for c, _ in COLS], used, gold, gold_text, equity, equity_text)
