"""Instrument bias scores, coverage scores and playbooks."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from ..models import Bundle, MacroEvent, PressLevel, Series
from ..roles import OF_INSTRUMENT, pick
from .factors import Factor, Regimes
from .scenarios import BEAR, BULL, FLAT, INSTRUMENTS, Tree


@dataclass
class Contribution:
    factor: Factor
    points: float


@dataclass
class Bias:
    instrument: str
    name: str
    score: int | None
    label: str
    vol_event: str               # name of the catalyst inside the event window, or ""
    contributions: list[Contribution]
    missing: list[str]
    coverage: int


@dataclass
class Level:
    label: str
    value: str
    source: str
    pending: bool = False


@dataclass
class Playbook:
    bias: Bias
    thesis: str
    levels: list[Level]
    press: list[PressLevel]
    invalidation: list[str]
    catalysts: list[Tree]
    history: Series | None = None
    history_label: str = ""
    fmt: str = "{:.2f}"


@dataclass
class Quality:
    score: int
    parts: list[tuple[str, int, int, str]] = field(default_factory=list)     # label, pct, weight, detail


def business_age(day: dt.date, now: dt.date) -> int:
    return sum(1 for i in range(1, (now - day).days + 1) if (day + dt.timedelta(days=i)).weekday() < 5)


def score_bias(factors: dict[str, Factor], events: list[MacroEvent], bundle: Bundle, cfg: dict, as_of: dt.datetime) -> dict[str, Bias]:
    rules, specs, out = cfg["bias"], cfg["events"], {}
    horizon = as_of + dt.timedelta(hours=rules["event_window_hours"])
    near = [e for e in events if as_of < e.time <= horizon and specs[e.key]["weight"] >= rules["event_min_weight"]]
    vol = specs[max(near, key=lambda e: specs[e.key]["weight"]).key]["name"] if near else ""
    for key, name in INSTRUMENTS.items():
        weights = rules["weights"][key]
        ready = {f: w for f, w in weights.items() if factors[f].value is not None}
        have = sum(map(abs, ready.values()))
        parts = sorted((Contribution(factors[f], 100 * w * factors[f].value / have) for f, w in ready.items()),
                       key=lambda c: -abs(c.points)) if have else []
        fresh = sum(abs(w) for f, w in ready.items() if factors[f].as_of and business_age(factors[f].as_of, as_of.date()) <= 3)
        coverage = round(50 * have + 20 * fresh + (30 if key in bundle.quotes else 0))
        if have < 0.5:                                # too little evidence to publish a direction
            out[key] = Bias(key, name, None, "Unavailable", vol, parts, [f for f in weights if f not in ready], coverage)
            continue
        score = round(sum(c.points for c in parts))
        label = BULL if score >= rules["threshold"] else BEAR if score <= -rules["threshold"] else FLAT
        out[key] = Bias(key, name, score, label, vol, parts, [f for f in weights if f not in ready], coverage)
    return out


def _band(series: Series | None, obs: int = 20) -> tuple[float, float, float] | None:
    """(low, high, average) of the last finished sessions."""
    done = series.points[:-1] if series and series.partial else series.points if series else []
    if len(done) < obs:
        return None
    values = [v for _, v in done[-obs:]]
    return min(values), max(values), sum(values) / obs


def _own_band(key: str, bundle: Bundle) -> tuple[str, str, tuple[float, float, float]] | None:
    """(price format, source, 20-day band) from the instrument's own price. None when only a proxy exists."""
    choice, data = pick(bundle.series, OF_INSTRUMENT[key])
    band = _band(data) if choice.traded else None
    return (choice.fmt, data.source, band) if band else None


def _levels(key: str, bundle: Bundle) -> list[Level]:
    quote = bundle.quotes.get(key)
    fmt = {"DXY": "{:.2f}", "EURUSD": "{:.4f}", "NDX": "{:,.0f}", "XAU": "{:,.1f}"}[key]
    if quote:
        rows = [Level(f"Last ({quote.as_of:%d %b %H:%M}Z)" if quote.as_of else "Last", fmt.format(quote.price), quote.source)]
        return rows + [Level(label, fmt.format(value), quote.source) for label, value in quote.levels.items()]
    if own := _own_band(key, bundle):
        data, low_high = pick(bundle.series, OF_INSTRUMENT[key])[1], own[2]
        return [Level("Live price", "Source Pending", "No market feed", True),
                Level(f"Last daily ({data.last[0]:%d %b})", fmt.format(data.last[1]), data.source),
                Level("20-day high", fmt.format(low_high[1]), data.source), Level("20-day low", fmt.format(low_high[0]), data.source),
                Level("20-day average", fmt.format(low_high[2]), data.source)]
    return [Level(label, "Source Pending", "No market feed", True)
            for label in ("Last price", "Prior-month high", "Prior-month low", "20-day average")]


def _thesis(bias: Bias, regimes: Regimes) -> str:
    if bias.score is None:
        return "Not enough sourced inputs to publish a direction."
    agree = [c for c in bias.contributions if c.points * bias.score > 0]
    top = (agree or bias.contributions)[:2]
    text = " and ".join(f"{c.factor.label} ({c.points:+.0f})" for c in top)
    against = next((c for c in bias.contributions if c.points * (bias.score or 1) < 0 and abs(c.points) >= 3), None)
    out = f"Score {bias.score:+d}, led by {text}."
    if against:
        out += f" Main offset: {against.factor.label} ({against.points:+.0f})."
    if bias.instrument == "XAU":
        out += " " + regimes.gold_text
    if bias.instrument == "NDX":
        out += " " + regimes.equity_text
        if regimes.equity == "good_is_good":
            out += " The model still charges yields against tech, so that drag may be overstated."
    return out


def _invalidation(bias: Bias, bundle: Bundle, trees: list[Tree], regimes: Regimes) -> list[str]:
    """Triggers use sourced yield and price ranges only. A Neutral bias has two exits, not an invalidation."""
    key, up = bias.instrument, (bias.score or 0) >= 0
    if bias.score is None:
        return ["No direction is published until market data is sourced, so there is nothing to invalidate."]
    if bias.label == FLAT:
        return _exits(bias, bundle, trees)
    (real_id, real), (two_id, two), (usd_id, usd) = ((s.source, _band(s)) if s else ("", None) for s in (pick(bundle.series, r)[1] for r in ("real", "y2", "usd")))
    usd_name = pick(bundle.series, "usd")[0].short
    usd_like = up if key == "DXY" else not up         # does the current lean want higher yields / firmer USD?
    side = "low" if usd_like else "high"
    verb = "below" if usd_like else "above"
    out = []
    if key == "XAU" and regimes.gold == "usd_only" and usd:      # do not lean on a yield link the data does not show
        out.append(f"{usd_name} closes {verb} its 20-day {side} of {usd[0] if usd_like else usd[1]:.2f} ({usd_id}).")
    elif real:
        out.append(f"10Y real yield closes {verb} its 20-day {side} of {real[0] if usd_like else real[1]:.2f}% ({real_id}).")
    if two:
        out.append(f"2Y yield closes {verb} its 20-day {side} of {two[0] if usd_like else two[1]:.2f}% ({two_id}).")
    if own := _own_band(key, bundle):
        fmt, source, band = own
        out.append(f"Daily close {'below' if up else 'above'} {fmt.format(band[0] if up else band[1])}, the 20-day {'low' if up else 'high'} close ({source}).")
    against = BEAR if up else BULL
    for tree in trees:
        branch = next((b for b in tree.branches if b.label != "In line" and b.effects[key] == against), None)
        if branch and tree.event.forecast is not None:
            out.append(f"{tree.name} prints {branch.trigger}.")
            break
    return out or ["No sourced trigger available."]


def _exits(bias: Bias, bundle: Bundle, trees: list[Tree]) -> list[str]:
    key, out = bias.instrument, []
    if own := _own_band(key, bundle):
        fmt, source, band = own
        out += [f"Turns bullish: daily close above {fmt.format(band[1])}, the 20-day high close ({source}).",
                f"Turns bearish: daily close below {fmt.format(band[0])}, the 20-day low close ({source})."]
    for tree in trees:
        if tree.event.forecast is not None:
            out += [f"Turns {b.effects[key].lower()}: {tree.name} prints {b.trigger}." for b in tree.branches if b.effects[key] in (BULL, BEAR)]
            break
    return out or ["No sourced trigger available."]


def build_playbooks(biases: dict[str, Bias], bundle: Bundle, trees: list[Tree], regimes: Regimes, weights: dict) -> dict[str, Playbook]:
    out = {}
    for key, bias in biases.items():
        relevant = [t for t in trees if t.branches[0].effects[key] != FLAT]
        per_release = {t.event.time: t for t in reversed(relevant)}.values()      # trees are sorted by weight within a release time
        headline = sorted(sorted(per_release, key=lambda t: -weights[t.event.key]["weight"])[:6], key=lambda t: t.event.time)
        choice, history = pick(bundle.series, OF_INSTRUMENT[key])
        out[key] = Playbook(bias, _thesis(bias, regimes), _levels(key, bundle), [p for p in bundle.press_levels if p.instrument == key],
                            _invalidation(bias, bundle, relevant, regimes), headline, history, choice.label, choice.fmt)
    return out


def score_quality(prior: list[MacroEvent], upcoming: list[MacroEvent], bundle: Bundle, cfg: dict, as_of: dt.datetime) -> Quality:
    """How much of the report is sourced and fresh. Says nothing about whether the bias is right."""
    specs = cfg["events"]
    slots = [getattr(e, f) is not None for e in prior for f in ("actual", "forecast", "previous")]
    numeric = [e for e in upcoming if specs[e.key].get("numeric", True)]
    market = list(cfg["fred_series"]["market"])
    fresh = [s for s in market if s in bundle.series and business_age(bundle.series[s].last[0], as_of.date()) <= 3]
    done = [e for e in prior if e.actual]
    checked = [e for e in done if e.verified_by]
    feeds = [h for h in bundle.health if h.status != "SKIPPED"]
    points = sum({"OK": 1.0, "PARTIAL": 0.5}.get(h.status, 0) for h in bundle.health)

    def pct(a, b):
        return round(100 * a / b) if b else 0
    rows = {
        "prior_prints": ("Prior prints sourced", pct(sum(slots), len(slots)), f"{sum(slots)}/{len(slots)} fields"),
        "upcoming_consensus": ("Upcoming consensus", pct(sum(e.forecast is not None for e in numeric), len(numeric)),
                               f"{sum(e.forecast is not None for e in numeric)}/{len(numeric)} events"),
        "market_series": ("Market series fresh", pct(len(fresh), len(market)), f"{len(fresh)}/{len(market)} within 3 business days"),
        "corroboration": ("Prints cross-checked", pct(len(checked), len(done)), f"{len(checked)}/{len(done)} by a second source"),
        "feed_health": ("Connectors healthy", pct(points, len(bundle.health)), f"{len(feeds)}/{len(bundle.health)} configured"),
        "live_quotes": ("Live quotes", pct(len(bundle.quotes), 4), f"{len(bundle.quotes)}/4 instruments"),
    }
    weights = cfg["quality_weights"]
    parts = [(rows[k][0], rows[k][1], w, rows[k][2]) for k, w in weights.items()]
    return Quality(round(sum(p * w for _, p, w, _ in parts) / sum(weights.values())), parts)
